"""Companion-side logic (pure Python, no Tk): live party tracking, activity-feed event detection,
Soul-Link pairing and the UDP companion client. Used by BDSPCoop.exe and the pytest suite."""
import json, os, socket, struct, threading, time
import relay_server as R
from coop_data import SPECIES, ZONE_CODES
import coop_shared as CS

CITY = {"C01": "Jubilife City", "C02": "Canalave City", "C03": "Oreburgh City", "C04": "Eterna City", "C05": "Hearthome City",
        "C06": "Pastoria City", "C07": "Veilstone City", "C08": "Sunyshore City", "C09": "Snowpoint City", "C10": "Pokemon League",
        "C11": "Fight Area", "T01": "Twinleaf Town", "T02": "Sandgem Town", "T03": "Floaroma Town", "T04": "Solaceon Town",
        "T05": "Celestic Town", "T06": "Survival Area", "T07": "Resort Area"}
GIFT_ITEMS = [("Poke Ball", 4), ("Great Ball", 3), ("Ultra Ball", 2), ("Master Ball", 1), ("Potion", 17), ("Super Potion", 26),
              ("Hyper Potion", 25), ("Max Potion", 24), ("Full Restore", 23), ("Revive", 28), ("Max Revive", 29), ("Rare Candy", 50),
              ("Escape Rope", 78), ("Repel", 79), ("Max Repel", 77)]


def species_name(n):
    return SPECIES[n] if 0 < n < len(SPECIES) else f"#{n}"


def zone_name(z):
    code = ZONE_CODES.get(z, f"zone {z}")
    base = code[:3]
    if code.startswith("R") and code[1:4].isdigit():
        return f"Route {code[1:4]}" + (" (inside)" if len(code) > 4 else "")
    if base in CITY:
        return CITY[base] + (" (inside)" if len(code) > 3 else "")
    return code


def mon_label(m):
    if not m:
        return "-"
    if m.get("egg"):
        return "Egg"
    return f"{'* ' if m.get('shiny') else ''}{species_name(m['species'])} Lv{m['level']}"


class LiveState:
    """Tracks every player's latest party/status and turns diffs into activity-feed events."""
    def __init__(self):
        self.names = {}; self.party = {}; self.status = {}; self.state = {}; self.players = {}; self.dup_names = False
        self.seen = {}  # slot -> {pid: dict}

    def name(self, slot):
        return self.names.get(slot, f"Player {slot + 1}")

    def on_party(self, slot, party):
        events = []; old = self.party.get(slot)
        zone = (self.status.get(slot) or {}).get("zone")
        seen = self.seen.setdefault(slot, {})
        cur = {m["pid"]: m for m in party["mons"] if m}
        if old is not None:
            oldp = {m["pid"]: m for m in old["mons"] if m}
            for pid, m in cur.items():
                o = oldp.get(pid)
                if o is None and pid not in seen and not m["egg"]:
                    events.append({"type": "catch", "slot": slot, "pid": pid, "species": m["species"], "shiny": m["shiny"], "zone": zone,
                                   "text": f"{self.name(slot)} got {'a SHINY ' if m['shiny'] else ''}{species_name(m['species'])} (Lv{m['level']})"
                                           + (f" on {zone_name(zone)}" if zone is not None else "")})
                elif o is not None and m["fainted"] and not o["fainted"]:
                    events.append({"type": "faint", "slot": slot, "pid": pid, "species": m["species"],
                                   "text": f"{self.name(slot)}'s {species_name(m['species'])} fainted!"})
                elif o is not None and o["egg"] and not m["egg"]:
                    events.append({"type": "hatch", "slot": slot, "pid": pid, "species": m["species"], "shiny": m["shiny"],
                                   "text": f"{self.name(slot)}'s egg hatched into {'a SHINY ' if m['shiny'] else ''}{species_name(m['species'])}!"})
                elif o is not None and o["species"] != m["species"] and not m["egg"]:
                    events.append({"type": "evolve", "slot": slot, "pid": pid, "text": f"{self.name(slot)}'s {species_name(o['species'])} evolved into {species_name(m['species'])}!"})
        else:
            for pid, m in cur.items():
                if m["shiny"]:
                    events.append({"type": "shiny", "slot": slot, "pid": pid, "species": m["species"], "text": f"{self.name(slot)} has a shiny {species_name(m['species'])} in the party"})
        for pid, m in cur.items():
            seen[pid] = m
        self.party[slot] = party
        return events

    def on_status(self, slot, st):
        events = []; old = self.status.get(slot)
        if old:
            if st["badges"] > old["badges"]:
                events.append({"type": "badge", "slot": slot, "text": f"{self.name(slot)} earned badge #{st['badges']}!"})
            if st["zone"] != old["zone"]:
                events.append({"type": "zone", "slot": slot, "zone": st["zone"], "text": f"{self.name(slot)} entered {zone_name(st['zone'])}"})
        self.status[slot] = st
        return events


class SoulLink:
    """Pairs P1/P2 Pokemon caught on the same route; persisted to JSON."""
    def __init__(self, path):
        self.path = path; self.enabled = True; self.pairs = []  # [{"a":[slot,pid,species],"b":[...],"zone":z}]
        self.pending = {}  # zone -> {slot: [slot,pid,species]}
        if os.path.exists(path):
            try:
                d = json.load(open(path))
                self.enabled = d.get("enabled", True); self.pairs = d.get("pairs", [])
                self.pending = {int(k): {int(s): v for s, v in vv.items()} for k, vv in d.get("pending", {}).items()}
            except (ValueError, OSError):
                pass

    def save(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "w") as f:
            json.dump({"enabled": self.enabled, "pairs": self.pairs, "pending": {str(k): {str(s): v for s, v in vv.items()} for k, vv in self.pending.items()}}, f, indent=1)

    def linked(self, slot, pid):
        for p in self.pairs:
            if tuple(p["a"][:2]) == (slot, pid): return p["b"]
            if tuple(p["b"][:2]) == (slot, pid): return p["a"]
        return None

    def pair(self, a, b, zone=None):
        self.unpair(a[0], a[1]); self.unpair(b[0], b[1])
        self.pairs.append({"a": list(a), "b": list(b), "zone": zone}); self.save()

    def unpair(self, slot, pid):
        n = len(self.pairs)
        self.pairs = [p for p in self.pairs if tuple(p["a"][:2]) != (slot, pid) and tuple(p["b"][:2]) != (slot, pid)]
        if len(self.pairs) != n: self.save()

    def on_event(self, ev):
        """Feed LiveState events in; returns extra feed events (pairing / linked faint alerts)."""
        if not self.enabled:
            return []
        out = []
        if ev["type"] == "catch" and ev.get("zone") is not None:
            z = ev["zone"]; slots = self.pending.setdefault(z, {})
            if ev["slot"] in slots:
                return out  # first encounter per route only
            slots[ev["slot"]] = [ev["slot"], ev["pid"], ev["species"]]
            others = [v for s, v in slots.items() if s != ev["slot"]]
            if others and not self.linked(*others[0][:2]):
                self.pair(others[0], slots[ev["slot"]], z)
                out.append({"type": "soul_pair", "text": f"SOUL-LINK: {species_name(others[0][2])} <-> {species_name(ev['species'])} ({zone_name(z)})"})
            self.save()
        elif ev["type"] == "faint":
            partner = self.linked(ev["slot"], ev["pid"])
            if partner:
                out.append({"type": "soul_faint", "slot": ev["slot"], "partner": partner,
                            "text": f"!!! SOUL-LINK BROKEN: {species_name(ev['species'])} fainted - its partner {species_name(partner[2])} (player {partner[0] + 1}) must be boxed/released !!!"})
        return out


class CompanionClient:
    """UDP companion client: joins the room as role=1 and collects packets for the GUI thread."""
    def __init__(self, server, port, room, name, on_packet=None):
        self.addr = (server, int(port)); self.room = room.upper()[:8]; self.name = name[:16]
        self.slot = None; self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.sock.settimeout(0.2)
        self.on_packet = on_packet; self._stop = threading.Event(); self.inbox = []; self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self.thread.start(); return self

    def hello(self):
        self.sock.sendto(R.pack(R.HELLO, 0xFF, self.room, R.HELLO_B.pack(self.name.encode(), 0, 0) + b"\x01"), self.addr)

    def send(self, obj):
        if self.slot is None: return False
        self.sock.sendto(R.pack_json(self.slot, self.room, obj), self.addr); return True

    def _loop(self):
        last_hello = 0; last_ping = time.monotonic()
        while not self._stop.is_set():
            now = time.monotonic()
            if self.slot is None and now - last_hello > 1: self.hello(); last_hello = now
            if self.slot is not None and now - last_ping > 3:
                self.sock.sendto(R.pack(R.PING, self.slot, self.room), self.addr); last_ping = now
            try:
                data, _ = self.sock.recvfrom(4096)
            except (socket.timeout, OSError):
                continue
            p = R.unpack(data)
            if not p: continue
            t, slot, room, body = p
            if t == R.WELCOME: self.slot = body[0]
            with self.lock: self.inbox.append((t, slot, body))
            if self.on_packet: self.on_packet(t, slot, body)

    def drain(self):
        with self.lock:
            items, self.inbox = self.inbox, []
        return items

    def stop(self):
        self._stop.set()
        try:
            if self.slot is not None: self.sock.sendto(R.pack(R.BYE, self.slot, self.room), self.addr)
        except OSError: pass
        self.thread.join(1); self.sock.close()


class Dashboard:
    """Headless model behind the Live Co-op / Soul-Link / Gift / Trade tabs."""
    def __init__(self, soul_path):
        self.live = LiveState(); self.soul = SoulLink(soul_path); self.feed = []; self.trade = {"phase": "idle", "offers": {}, "confirm": []}
        # v0.4
        self.box = {"slots": [None] * CS.BOX_SLOTS, "locked": [], "note": ""}
        self.dex = {"enabled": True, "seen": 0, "caught": 0, "recent": []}
        self.emotes = []  # [{"t", "from", "from_name", "emote", "icon", "label"}]
        self.banner = None  # latest emote banner {"text", "until"}

    def aura(self, a, b):
        """(active, distance) between two player slots from their live STATE packets."""
        return CS.aura_info(self.live.state.get(a), self.live.state.get(b))

    def map_marker(self, slot):
        st = self.live.state.get(slot)
        if not st:
            return None
        pt = CS.zone_map_point(st["zone"], ZONE_CODES)
        if not pt:
            return None
        recent = [e for e in self.emotes if e["from"] == slot and time.time() - e["t"] < 4.0]
        return {"slot": slot, "name": self.live.name(slot), "x": pt[0], "y": pt[1], "area": pt[2], "zone": st["zone"],
                "pos": st["pos"], "emote": recent[-1]["icon"] if recent else None}

    def add(self, evs):
        for e in evs:
            self.feed.append(time.strftime("%H:%M:%S ") + e["text"])
        del self.feed[:-300]

    def process(self, t, slot, body):
        evs = []
        if t == R.PARTY:
            p = R.parse_party(body)
            if p: evs = self.live.on_party(slot, p)
        elif t == R.STATUS:
            s = R.parse_status(body)
            if s: evs = self.live.on_status(slot, s)
        elif t == R.STATE:
            self.live.state[slot] = R.parse_state(body)
        elif t == R.PEER_LEFT and body:
            evs = [{"type": "left", "text": f"{self.live.name(body[0])} disconnected"}]
        elif t == R.JSON:
            try: msg = json.loads(body.decode())
            except (ValueError, UnicodeDecodeError): return []
            op = msg.get("op")
            if op == "roster":
                self.live.names = {p["slot"]: p["name"] for p in msg["players"]}
                self.live.players = {p["slot"]: p for p in msg["players"]}
                self.live.dup_names = bool(msg.get("duplicate_names"))
            elif op == "error":
                evs = [{"type": "error", "text": msg.get("text", "Server refused the connection")}]
            elif op == "warning":
                evs = [{"type": "error", "text": "WARNING: " + msg["text"]}]
            elif op == "pvp_status":
                evs = [{"type": "pvp", "text": "Battle: " + msg["text"]}]
            elif op == "pvp_team":
                self.pvp_team = msg
                mons = ", ".join(species_name(m["species"]) for m in msg.get("mons", []))
                evs = [{"type": "pvp", "text": ("Battle: " + msg["text"] + (f" Team: {mons}" if mons else "")) if msg["ok"] else "Battle FAILED: " + msg["text"]}]
            elif op == "trade_state":
                self.trade = msg
                if msg.get("note"): evs = [{"type": "trade", "text": "Trade: " + msg["note"]}]
            elif op == "trade_done":
                evs = [{"type": "trade", "text": "TRADE DONE: " + ", ".join(f"{s['name']} got {species_name(s['got'])}" for s in msg["swapped"])}]
            elif op == "gift_sent":
                what = f"{msg['amount']} Pokedollars" if msg["kind"] == "money" else f"{msg['amount']}x item {msg['item']}"
                evs = [{"type": "gift", "text": f"{msg['from_name']} sent {what} to {msg['to_name']}"}]
            elif op == "gift_ack":
                evs = [{"type": "gift", "text": f"Gift #{msg['id']} to {msg['to_name']}: {'received!' if msg['status'] == 0 else 'FAILED - ' + msg['status_text']}"}]
            elif op == "warp_ack":
                evs = [{"type": "warp", "text": "Warp: " + ("done!" if msg["status"] == 0 else msg["status_text"])}]
            elif op == "box_state":
                self.box = msg
            elif op == "box_done":
                verb = "deposited" if msg["kind"] == "deposit" else "withdrew"
                evs = [{"type": "box", "text": (f"Shared Box: {self.live.name(msg['player'])} {verb} {species_name(msg.get('species', 0))}" if msg["ok"] else "Shared Box: " + msg["note"])}]
            elif op == "dex_state":
                old = {(r["species"], r["status"]) for r in self.dex.get("recent", [])}
                self.dex = msg
                evs = [{"type": "dex", "text": f"Pokedex: {r['by']} {'caught' if r['status'] == 3 else 'saw'} {species_name(r['species'])} - synced"}
                       for r in msg.get("recent", []) if (r["species"], r["status"]) not in old][-5:]
            elif op == "emote":
                e = dict(msg, t=time.time()); self.emotes.append(e); del self.emotes[:-50]
                if msg.get("balloon"): msg = dict(msg, label=f"{msg['label']} (in-game {msg['balloon']} balloon)")
                self.banner = {"text": f"{msg['from_name']}: {msg['icon']} {msg['label']}", "until": time.time() + 3.0}
                evs = [{"type": "emote", "text": f"{msg['from_name']} {msg['icon']} {msg['label']}"}]
            elif op == "error":
                evs = [{"type": "error", "text": f"Error ({msg.get('for')}): {msg['text']}"}]
        extra = []
        for e in evs: extra += self.soul.on_event(e)
        self.add(evs + extra)
        return evs + extra


def resolve_me_brother(names, my_name, pick=None):
    """v0.5.0 duplicate-name safeguard for the companion app.
    names: {slot: name} from the relay roster; my_name: Setup-tab name; pick: slot the user chose as brother (or None).
    Returns (me, brother, warning). brother is NEVER me; when names collide or don't match, we refuse to guess and warn."""
    mine = [s for s, n in names.items() if n.lower() == (my_name or "").strip().lower()]
    me = mine[0] if len(mine) == 1 else None
    warn = None
    base = {}
    for s, n in names.items():
        b = n.rsplit(" (", 1)[0].lower() if n.endswith(")") and " (" in n else n.lower()
        base.setdefault(b, []).append(s)
    if any(len(v) > 1 for v in base.values()):
        warn = "Both players picked the same name - give yourselves different names in Setup and click Install to Ryujinx again (pick your brother below meanwhile)."
    if me is None and names:
        warn = warn or f"Your Setup name '{my_name}' doesn't match any connected player ({', '.join(names.values())}). Fix the name or pick your brother below."
    others = [s for s in sorted(names) if s != me]
    if pick is not None and pick in names and pick != me:
        return me, pick, warn
    if me is None:
        return None, (others[0] if len(others) == 1 and len(names) == 1 else None), warn
    return me, (others[0] if len(others) == 1 else None), warn
