"""v0.4 shared features: Shared PC Box (persistence + locking), Shared Pokedex union, Proximity Aura,
emotes and Sinnoh map coordinates. Pure logic here; relay_server.py drives the network side."""
import base64, json, math, os, struct, time

BOX_SLOTS = 30
PKM_SIZE = 344
DEX_N = 493
DEX_SEE, DEX_GET = 2, 3
DXF_MALE, DXF_FEMALE, DXF_MALE_COLOR, DXF_FEMALE_COLOR = 4, 8, 16, 32
AURA_RANGE = 7.0
PF_PRESENT, PF_SHINY, PF_EGG, PF_FAINTED = 1, 2, 4, 8
ST_OK, ST_NOT_READY, ST_INVALID, ST_FULL, ST_MISMATCH, ST_OTHER_ZONE, ST_LAST_MON, ST_FOLLOWER = range(8)
SF_AURA = 2

EMOTES = {  # key: (code, icon, label)
    "wave": (1, "\U0001F44B", "Wave"), "heart": (2, "\u2764\ufe0f", "Heart"), "shiny": (3, "\u2728", "Shiny!"),
    "wait": (4, "\u270B", "Wait!"), "heal": (5, "\U0001F48A", "Heal!"), "trade": (6, "\U0001F504", "Trade?"), "gg": (7, "\U0001F389", "GG"),
    # v0.5.0 (native in-game balloons; codes 8-16)
    "exclaim": (8, "\u2757", "!"), "question": (9, "\u2753", "?"), "music": (10, "\U0001F3B5", "Music"), "sweat": (11, "\U0001F4A6", "Sweat"),
    "sleep": (12, "\U0001F4A4", "Sleep"), "sad": (13, "\U0001F622", "Sad"), "angry": (14, "\U0001F4A2", "Angry"),
    "follow": (15, "\U0001F449", "Follow me!"), "battle": (16, "\u2694\ufe0f", "Battle?"),
}
EMOTE_ORDER = ["wave", "heart", "shiny", "wait", "heal", "trade", "gg"]
CALLOUT_ORDER = ["follow", "wait", "shiny", "heal", "battle", "exclaim", "question", "music", "sweat", "sleep", "sad", "angry"]
# Mirror of plugin/src/balloon.rs balloon_type(): emote code -> verified BDSP Balloon type (IconName index 0..13)
BALLOON_NAMES = ["exclamation", "exclamation x2", "heart", "note", "note x2", "notice", "panic", "question", "sad", "silent", "sleepy", "sparkle", "stress", "battle"]
BALLOON_OF_CODE = {1: 5, 2: 2, 3: 11, 4: 9, 5: 3, 6: 7, 7: 4, 8: 0, 9: 7, 10: 3, 11: 6, 12: 10, 13: 8, 14: 12, 15: 1, 16: 13}
SF_NO_FOLLOWER = 4


def balloon_for(key):
    """Emote key -> (balloon type, balloon name) shown in-game above the sender's avatar, or None."""
    code = EMOTES[key][0]
    t = BALLOON_OF_CODE.get(code)
    return None if t is None else (t, BALLOON_NAMES[t])


def dedupe_name(name, taken):
    """v0.5.0 duplicate-name safeguard: 'Connor' -> 'Connor (2)' if another player already uses that name (case-insensitive).
    Names stay <= 16 bytes (protocol field)."""
    low = {t.lower() for t in taken}
    if name.lower() not in low:
        return name
    for n in range(2, 100):
        suf = f" ({n})"
        cand = name.encode()[:16 - len(suf)].decode(errors="ignore") + suf
        if cand.lower() not in low:
            return cand
    return name


def follower_of(party, status=None):
    """Walking partner shown behind a player: species/form/shiny of party[follow] (PlayerWork.get_TureWalkMemberIndex)."""
    if not party or (status and status.get("flags", 0) & SF_NO_FOLLOWER):
        return None
    f = party.get("follow", 0xFF)
    if not isinstance(f, int) or not 0 <= f < 6:
        return None
    m = party["mons"][f]
    if not m or m.get("egg"):
        return None
    return {"idx": f, "species": m["species"], "form": m.get("form", 0), "shiny": bool(m.get("shiny")), "level": m.get("level", 0)}


def default_dir():
    return os.path.join(os.path.expanduser("~"), "BDSPCoop")


# ---------------- party guards (mirror plugin/src/coop.rs) ----------------
def _usable(m):
    if not m:
        return False
    if "flags" in m:
        return bool(m["flags"] & PF_PRESENT) and not m["flags"] & (PF_EGG | PF_FAINTED)
    return not m.get("egg") and not m.get("fainted")


def deposit_allowed(mons, count, idx, follow):
    """mons: 6 parsed party entries (relay parse_party dicts or {'flags'}), None = empty. Mirrors coop::deposit_allowed."""
    if count < 2:
        return ST_LAST_MON
    if not 0 <= idx < count:
        return ST_INVALID
    if not any(_usable(mons[i]) for i in range(count) if i != idx):
        return ST_LAST_MON
    if 0 <= follow < 6 and idx <= follow:
        return ST_FOLLOWER
    return ST_OK


def withdraw_allowed(count, battling=False):
    if battling:
        return ST_NOT_READY
    return ST_FULL if count >= 6 else ST_OK


def aura_heal(hp, maxhp, egg=False):
    """Mirror of coop::aura_heal: +1 HP, never revives a fainted (0 HP) mon, never above max."""
    if egg or hp <= 0 or hp >= maxhp:
        return None
    return min(hp + 1, maxhp)


def distance(a, b):
    return math.sqrt(sum((a[i] - b[i]) ** 2 for i in range(3)))


def aura_info(sa, sb, rng=AURA_RANGE):
    """sa/sb: parsed STATE dicts {'zone','pos'}. Returns (active, distance or None)."""
    if not sa or not sb or sa["zone"] != sb["zone"]:
        return False, None
    d = distance(sa["pos"], sb["pos"])
    return d <= rng, d


# ---------------- Pokedex ----------------
def dex_union(dexes):
    out = bytearray(DEX_N)
    for d in dexes:
        for i in range(min(DEX_N, len(d))):
            out[i] = max(out[i] & 3, d[i] & 3) | ((out[i] | d[i]) & 0x3C)
    return bytes(out)


def dex_counts(d):
    seen = sum(1 for b in d if (b & 3) >= DEX_SEE)
    caught = sum(1 for b in d if (b & 3) == DEX_GET)
    return seen, caught


def dex_needs(local, union):
    """Species (1-based) where the local dex is behind the union (seen/caught or a gender/shiny flag)."""
    out = []
    for i in range(DEX_N):
        u, l = union[i], local[i] if i < len(local) else 0
        if (u & 3) < DEX_SEE:
            continue
        if (u & 3) > (l & 3) or (u & 0x3C) & ~l:
            out.append(i + 1)
    return out


def dex_calls(local, union):
    """Mirror of coop::dex_calls -> list of (sex, color) SetPoke calls for one species."""
    v = []
    ls, us = local & 3, union & 3
    if us < DEX_SEE:
        return v
    for bit, call in ((DXF_MALE, (0, False)), (DXF_FEMALE, (1, False)), (DXF_MALE_COLOR, (0, True)), (DXF_FEMALE_COLOR, (1, True))):
        if union & bit and not local & bit:
            v.append(call)
    if not v and us > ls:
        if (local & DXF_FEMALE and not local & DXF_MALE) or (union & DXF_FEMALE and not union & DXF_MALE):
            v.append((1, False))
        else:
            v.append((0, False))
    return v


def dex_diff(old, new):
    """[(species, status)] entries that got better from old -> new."""
    out = []
    for i in range(DEX_N):
        o = old[i] if old else 0
        if (new[i] & 3) > (o & 3) and (new[i] & 3) >= DEX_SEE:
            out.append((i + 1, new[i] & 3))
    return out


# ---------------- Shared PC Box ----------------
def pkm_summary(data):
    """Cheap facts from a 344-byte party blob: pid (u32 @0, unencrypted). Species/level come from the party snapshot."""
    return {"pid": struct.unpack_from("<I", data)[0]} if len(data) >= 4 else {}


class SharedBox:
    def __init__(self, root=None):
        self.root = root or default_dir()
        self.path = os.path.join(self.root, "shared_box.json")
        self.backup_dir = os.path.join(self.root, "shared_box_backups")
        self.slots = [None] * BOX_SLOTS
        self.locks = {}  # box_slot -> op id
        self.load()

    def load(self):
        try:
            with open(self.path) as f:
                raw = json.load(f)
            slots = raw.get("slots", [])
            self.slots = [(s if isinstance(s, dict) and "data" in s else None) for s in slots[:BOX_SLOTS]] + [None] * max(0, BOX_SLOTS - len(slots))
            for s in self.slots:
                if s:
                    s.pop("pending", None) if s.get("pending") is False else None
        except (OSError, ValueError):
            self.slots = [None] * BOX_SLOTS

    def save(self):
        os.makedirs(self.root, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"version": 1, "slots": self.slots}, f, indent=1)
        os.replace(tmp, self.path)  # atomic

    def backup(self, data, tag):
        os.makedirs(self.backup_dir, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        safe = "".join(ch for ch in tag if ch.isalnum() or ch in "-_")
        path = os.path.join(self.backup_dir, f"{stamp}_{safe}.pb8")
        n = 1
        while os.path.exists(path):
            path = os.path.join(self.backup_dir, f"{stamp}_{safe}_{n}.pb8"); n += 1
        with open(path, "wb") as f:
            f.write(data)
        return path

    def free_slot(self, want=None):
        if want is not None:
            return want if 0 <= want < BOX_SLOTS and self.slots[want] is None and want not in self.locks else None
        return next((i for i in range(BOX_SLOTS) if self.slots[i] is None and i not in self.locks), None)

    def data(self, i):
        s = self.slots[i]
        return base64.b64decode(s["data"]) if s else None

    def put(self, i, data, info, pending=False):
        self.slots[i] = dict(info, data=base64.b64encode(bytes(data)).decode(), pending=pending)
        self.save()

    def clear(self, i):
        self.slots[i] = None
        self.save()

    def finalize(self, i):
        if self.slots[i]:
            self.slots[i]["pending"] = False
            self.save()

    def public(self):
        return [None if s is None else {k: v for k, v in s.items() if k != "data"} for s in self.slots]


# ---------------- Sinnoh map ----------------
# Normalised (0..1000 x 0..700) positions of each area on a stylised Sinnoh map.
MAP_POINTS = {
    "T01": (330, 600, "Twinleaf Town"), "T02": (390, 520, "Sandgem Town"), "T03": (420, 380, "Floaroma Town"), "T04": (720, 250, "Solaceon Town"),
    "T05": (640, 220, "Celestic Town"), "T06": (840, 110, "Survival Area"), "T07": (880, 590, "Resort Area"),
    "C01": (390, 440, "Jubilife City"), "C02": (220, 420, "Canalave City"), "C03": (510, 420, "Oreburgh City"), "C04": (530, 270, "Eterna City"),
    "C05": (650, 360, "Hearthome City"), "C06": (690, 470, "Pastoria City"), "C07": (790, 260, "Veilstone City"), "C08": (860, 330, "Sunyshore City"),
    "C09": (420, 100, "Snowpoint City"), "C10": (900, 230, "Pokemon League"), "C11": (690, 560, "Fight Area"),
    "L01": (550, 560, "Lake Verity"), "L02": (790, 410, "Lake Valor"), "L03": (430, 80, "Lake Acuity"), "L04": (590, 230, "Spear Pillar"),
    "R201": (360, 560, "Route 201"), "R202": (390, 480, "Route 202"), "R203": (450, 430, "Route 203"), "R204": (400, 360, "Route 204"),
    "R205": (470, 320, "Route 205"), "R206": (540, 330, "Route 206"), "R207": (560, 400, "Route 207"), "R208": (600, 380, "Route 208"),
    "R209": (680, 290, "Route 209"), "R210": (700, 230, "Route 210"), "R211": (620, 270, "Route 211"), "R212": (650, 420, "Route 212"),
    "R213": (760, 520, "Route 213"), "R214": (790, 360, "Route 214"), "R215": (740, 260, "Route 215"), "R216": (500, 180, "Route 216"),
    "R217": (470, 140, "Route 217"), "R218": (300, 430, "Route 218"), "R219": (390, 580, "Route 219"), "R221": (420, 640, "Route 221"),
    "R222": (790, 440, "Route 222"), "R224": (930, 280, "Route 224"), "R225": (800, 140, "Route 225"), "R227": (720, 100, "Route 227"),
    "R228": (690, 60, "Route 228"), "R229": (800, 620, "Route 229"), "W220": (430, 600, "Route 220"), "W223": (900, 280, "Route 223"),
    "W226": (750, 140, "Route 226"), "W230": (850, 600, "Route 230"), "W231": (400, 660, "Sea"), "SEA01": (300, 660, "Sea"),
    "D01": (500, 400, "Oreburgh Gate"), "D02": (520, 360, "Oreburgh Mine"), "D03": (470, 300, "Valley Windworks"), "D04": (520, 290, "Eterna Forest"),
    "D05": (590, 300, "Mt. Coronet"), "D06": (620, 310, "Mt. Coronet"), "D07": (520, 220, "Wayward Cave"), "D09": (680, 200, "Lost Tower"),
    "D10": (700, 470, "Great Marsh"), "D11": (600, 450, "Trophy Garden"), "D12": (820, 230, "Victory Road"), "D13": (900, 210, "Pokemon League"),
    "D14": (200, 380, "Iron Island"), "D15": (230, 470, "Old Chateau"), "D16": (690, 250, "Solaceon Ruins"), "D17": (860, 380, "Sunyshore area"),
    "D18": (850, 500, "Fullmoon Island"), "D20": (600, 600, "Fuego Ironworks"), "D21": (350, 300, "Fuego Ironworks"), "D22": (470, 130, "Snowpoint Temple"),
    "D23": (780, 100, "Stark Mountain"), "D24": (560, 560, "Verity Cavern"), "D25": (790, 410, "Valor Cavern"), "D26": (430, 80, "Acuity Cavern"),
    "D27": (900, 590, "Battle Park"), "D28": (590, 150, "Ramanas Park"), "D29": (520, 230, "Spring Path"), "D30": (530, 210, "Turnback Cave"),
    "D31": (660, 580, "Battle Tower"), "UG": (500, 350, "Grand Underground"), "UNION": (390, 440, "Union Room"),
}
UG_PREFIX = "UG"


def zone_map_point(zone, codes):
    """zone id -> (x, y, area_name) using ZONE_CODES; interiors map to their area. None if unknown."""
    code = codes.get(zone)
    if not code:
        return None
    if code.startswith(UG_PREFIX):
        return MAP_POINTS["UG"]
    if code.startswith("UNION"):
        return MAP_POINTS["UNION"]
    for n in (5, 4, 3, 2):
        if code[:n] in MAP_POINTS:
            return MAP_POINTS[code[:n]]
    return None
