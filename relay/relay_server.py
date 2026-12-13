#!/usr/bin/env python3
"""BDSP Co-op relay server (UDP), protocol v2. Room-code based, up to 4 game players per room
plus any number of companion (BDSPCoop.exe Live Co-op) clients.

Packet header (little-endian, 16 bytes):
  magic  4s  b"BDCO"
  ver    u8  2   (v1 packets are still accepted)
  type   u8  see below
  slot   u8  sender slot (server-assigned; 0xFF before WELCOME; 0xFE = relay-originated command;
             0x80+ = companion clients)
  _pad   u8
  room   8s  ASCII room code, NUL padded (e.g. b"CONN-01\0")
Types / bodies:
  1  HELLO      name 16s, avatar u8, sex u8, [role u8: 0 game (default), 1 companion]
  2  WELCOME    slot u8, max u8
  3  STATE      seq u32, zone u16, anim u8, flags u8, x f32, y f32, z f32, yaw f32   (24)
  4  BYE  5 PEER_LEFT(slot u8)  6 PING  7 FULL
  8  PARTY      count u8, follow_idx u8 (0xFF none), 6 x {species u16, form u16, level u8,
                flags u8 (1 present, 2 shiny, 4 egg, 8 fainted), item u16, hp u16, maxhp u16, pid u32}  (98)
  9  STATUS     money u32, badges u8, sex u8, fashion u8, flags u8, zone u16, pad u16, x f32, y f32, z f32 (24)
  10 GIFT       gift_id u32, kind u8 (0 money, 1 item), target u8, item u16, amount u32           (12)
  11 GIFT_ACK   gift_id u32, status u8, kind u8, item u16, amount u32                            (12)
  12 TRADE_REQ  trade_id u32, idx u8, pad 3, expect_pid u32                                      (12)
  13 TRADE_DATA trade_id u32, idx u8, status u8, species u16, pid u32, data 344s                 (356)
  14 TRADE_COMMIT trade_id u32, idx u8, pad 3, expect_pid u32, data 344s                         (356)
  15 TRADE_ACK  trade_id u32, idx u8, status u8, pad 2, new_pid u32                              (12)
  16 WARP       req_id u32, zone u16, pad 2, x f32, y f32, z f32                                 (20)
  17 WARP_ACK   req_id u32, status u8, pad 3                                                     (8)
  20 JSON       UTF-8 JSON object (companion <-> relay only)
 v0.4 (games ignore unknown types, so v0.3 clients keep working):
  18 BOX_REQ    op_id u32, idx u8, pad 3, expect_pid u32                                         (12)
  19 BOX_DATA   op_id u32, idx u8, status u8, species u16, pid u32, data 344s                    (356)
  21 BOX_REMOVE op_id u32, idx u8, pad 3, pid u32  (PokeParty::RemoveMember)                     (12)
  22 BOX_ADD    op_id u32, pad 4, pid u32, data 344s (deserialize into m_member[count], count+1)  (356)
  23 BOX_ACK    op_id u32, op u8 (1 remove, 2 add), status u8, pad 2, pid u32                    (12)
  24 DEX        493 bytes, one per species: bits0-1 GET_STATUS, 4 male, 8 female, 16/32 shiny m/f (493)
  25 DEX_SYNC   493 bytes union (relay -> game, applied with ZukanWork::SetPoke)                 (493)
  26 EMOTE      from_slot u8, emote u8, pad 2 (v0.5: native BDSP balloon above the clone + 250 ms hop) (4)
 v0.5.0:
  27 TEAM_REQ   req_id u32  (relay -> game: send your live party for a PvP challenge)            (4)
  28 TEAM_DATA  req_id u32, idx u8, status u8, count u8, pad u8, species u16, pad u16, pid u32, data 344s (360)
 Duplicate names: a second game player whose name matches an existing one (case-insensitive) is renamed "Name (2)"
 and companions get {"op":"warning"}; companions are matched to their game by name, then by same host IP.
Status codes: 0 ok, 1 not ready (battle/no field), 2 invalid, 3 bag full, 4 mismatch, 5 other zone,
  6 last usable Pokemon, 7 walking partner.
Run:  python relay_server.py --port 27015
"""
import argparse, json, os, socket, struct, time, select
import coop_shared as CS

MAGIC = b"BDCO"; VER = 2
HELLO, WELCOME, STATE, BYE, PEER_LEFT, PING, FULL = 1, 2, 3, 4, 5, 6, 7
PARTY, STATUS, GIFT, GIFT_ACK, TRADE_REQ, TRADE_DATA, TRADE_COMMIT, TRADE_ACK, WARP, WARP_ACK = range(8, 18)
JSON = 20
RELAY_SLOT = 0xFE; COMPANION_BASE = 0x80
WRONG_ROOM = "Wrong room code or password - ask the host for the Room Code + Password again."
HDR = struct.Struct("<4sBBBx8s")
HELLO_B = struct.Struct("<16sBB")
WELCOME_B = struct.Struct("<BB")
STATE_B = struct.Struct("<IHBBffff")
ENTRY_B = struct.Struct("<HHBBHHHI")
PARTY_B_SIZE = 2 + 6 * ENTRY_B.size
STATUS_B = struct.Struct("<IBBBBHxxfff")
GIFT_B = struct.Struct("<IBBHI")
GIFT_ACK_B = struct.Struct("<IBBHI")
TRADE_REQ_B = struct.Struct("<IBxxxI")
TRADE_DATA_H = struct.Struct("<IBBHI")
TRADE_COMMIT_H = struct.Struct("<IBxxxI")
TRADE_ACK_B = struct.Struct("<IBBxxI")
WARP_B = struct.Struct("<IHxxfff")
WARP_ACK_B = struct.Struct("<IBxxx")
PKM_SIZE = 344
# v0.4 (20 = JSON stays): shared box, shared dex, emotes
BOX_REQ, BOX_DATA, BOX_REMOVE, BOX_ADD, BOX_ACK, DEX, DEX_SYNC, EMOTE = 18, 19, 21, 22, 23, 24, 25, 26
BOX_REQ_B = struct.Struct("<IBxxxI")      # op_id, party idx, expect_pid                 (12)
BOX_DATA_H = struct.Struct("<IBBHI")      # op_id, idx, status, species, pid + 344s       (356)
BOX_REMOVE_B = struct.Struct("<IBxxxI")   # op_id, party idx, pid                         (12)
BOX_ADD_H = struct.Struct("<IBxxxI")      # op_id, 0, pid + 344s                           (356)
BOX_ACK_B = struct.Struct("<IBBxxI")      # op_id, op (1 remove / 2 add), status, pid     (12)
EMOTE_B = struct.Struct("<BBxx")          # from slot, emote code                          (4)
TEAM_REQ, TEAM_DATA = 27, 28
TEAM_REQ_B = struct.Struct("<I")
TEAM_DATA_H = struct.Struct("<IBBBxHxxI")  # req_id, idx, status, count, species, pid + 344s (360)
PVP_RETRY, PVP_TIMEOUT = 2.0, 15.0
# v0.4.1: 45 s. The plugin only runs its full network pump in the overworld; during battles/menus/cutscenes it sends PING
# every 3 s (Sequencer::Update keep-alive), but a long loading screen must not drop a player (2 -> 0 -> 2).
TIMEOUT = 45.0
MAX_PER_ROOM = 4
MONEY_MAX, ITEM_MAX, QTY_MAX = 999999, 1822, 999
TRADE_RETRY, TRADE_TIMEOUT = 2.0, 20.0
PF_PRESENT, PF_SHINY, PF_EGG, PF_FAINTED = 1, 2, 4, 8
STATUS_TEXT = {0: "ok", 1: "not ready (battle / not in field)", 2: "invalid", 3: "bag full", 4: "mismatch", 5: "not in the same area", 6: "keep at least one usable Pokemon in the party", 7: "that is your walking partner (deposit a slot after it)"}


def pack(ptype, slot, room, body=b""):
    return HDR.pack(MAGIC, VER, ptype, slot, room.encode()[:8].ljust(8, b"\0")) + body


def unpack(data):
    if len(data) < HDR.size:
        return None
    magic, ver, ptype, slot, room = HDR.unpack_from(data)
    if magic != MAGIC or ver not in (1, 2):
        return None
    return ptype, slot, room.rstrip(b"\0").decode("ascii", "replace"), data[HDR.size:]


def pack_json(slot, room, obj):
    return pack(JSON, slot, room, json.dumps(obj, separators=(",", ":")).encode())


def parse_party(body):
    if len(body) < PARTY_B_SIZE:
        return None
    count, follow = body[0], body[1]
    mons = []
    for i in range(6):
        sp, form, lv, fl, item, hp, mhp, pid = ENTRY_B.unpack_from(body, 2 + i * ENTRY_B.size)
        mons.append(None if not fl & PF_PRESENT else {"species": sp, "form": form, "level": lv, "shiny": bool(fl & PF_SHINY),
                    "egg": bool(fl & PF_EGG), "fainted": bool(fl & PF_FAINTED), "item": item, "hp": hp, "maxhp": mhp, "pid": pid})
    return {"count": count, "follow": follow, "mons": mons}


def build_party(mons, follow=0xFF):
    out = bytearray([sum(1 for m in mons if m), follow])
    for i in range(6):
        m = mons[i] if i < len(mons) else None
        if not m:
            out += ENTRY_B.pack(0, 0, 0, 0, 0, 0, 0, 0); continue
        fl = PF_PRESENT | (PF_SHINY if m.get("shiny") else 0) | (PF_EGG if m.get("egg") else 0) | (PF_FAINTED if m.get("fainted") else 0)
        out += ENTRY_B.pack(m["species"], m.get("form", 0), m.get("level", 1), fl, m.get("item", 0), m.get("hp", 0), m.get("maxhp", 0), m.get("pid", 0))
    return bytes(out)


def parse_status(body):
    if len(body) < STATUS_B.size:
        return None
    money, badges, sex, fashion, flags, zone, x, y, z = STATUS_B.unpack_from(body)
    return {"money": money, "badges": badges, "sex": sex, "fashion": fashion, "flags": flags, "zone": zone, "pos": (x, y, z)}


def parse_state(body):
    if len(body) < STATE_B.size:
        return None
    seq, zone, anim, flags, x, y, z, yaw = STATE_B.unpack_from(body)
    return {"zone": zone, "flags": flags, "pos": (x, y, z), "yaw": yaw}


class Relay:
    def __init__(self, timeout=TIMEOUT, clock=time.monotonic, backup_dir=None, box_root=None, allowed_room=None):
        self.allowed_room = allowed_room.upper() if allowed_room else None  # room password check: only this room is served (None = any)
        self.rooms = {}   # room -> {slot: {"addr","last","name","avatar","sex","state","party","status"}}
        self.companions = {}  # room -> {addr: {"slot","name","last"}}
        self.trades = {}  # room -> trade dict
        self.timeout = timeout
        self.clock = clock
        self.backup_dir = backup_dir or os.path.join(os.path.expanduser("~"), "BDSPCoop", "trade_backups")
        self.next_id = 1
        self.log = []  # (room, event dict) history for tests / UI
        self.box = CS.SharedBox(box_root)
        self.box_ops = {}  # op id -> dict
        self.last_party = {}  # (room, slot) -> (party body, time) - survives disconnects for box recovery
        self.dex_union = {}  # room -> bytes
        self.dex_recent = {}  # room -> [(species, status, name)]
        self.dex_enabled = {}  # room -> bool
        self.pvp = {}  # req id -> {"room","challenger","target","count","mons":{idx:(species,pid,data)},"t","last_send"}
        self.pvp_dir = os.path.join(os.path.dirname(self.backup_dir), "pvp_teams")

    # ---------- helpers ----------
    def _id(self):
        self.next_id += 1; return self.next_id - 1

    def _comp_out(self, room, pkt):
        return [(pkt, a) for a in self.companions.get(room, {})]

    def _event(self, room, obj):
        self.log.append((room, obj))
        return self._comp_out(room, pack_json(RELAY_SLOT, room, obj))

    def roster(self, room):
        players = []
        for s, m in sorted(self.rooms.get(room, {}).items()):
            st = parse_status(m["status"]) if m.get("status") else None
            pt = parse_party(m["party"]) if m.get("party") else None
            players.append({"slot": s, "name": m["name"], "base_name": m.get("base_name", m["name"]), "renamed": m.get("base_name", m["name"]) != m["name"],
                            "host": m["addr"][0], "sex": m["sex"], "follower": CS.follower_of(pt, st)})
        names = [p["base_name"].lower() for p in players]
        return {"op": "roster", "players": players, "duplicate_names": len(names) != len(set(names))}

    def _resolve_me(self, room, comp, msg, addr=None):
        """v0.5.0: explicit slot > unique exact name > same-name (incl. auto-renamed 'Name (2)') on the companion's host IP.
        Never guesses between two equally good candidates."""
        members = self.rooms.get(room, {})
        if isinstance(msg.get("me"), int) and msg["me"] in members:
            return msg["me"]
        cn = comp["name"].lower()
        exact = [s for s, m in members.items() if m["name"].lower() == cn]
        base = [s for s, m in members.items() if m.get("base_name", m["name"]).lower() == cn]
        cands = exact if len(exact) == 1 and len(base) <= 1 else (base or exact)
        if len(cands) == 1:
            return cands[0]
        if len(cands) > 1 and addr is not None:
            same = [s for s in cands if members[s]["addr"][0] == addr[0]]
            if len(same) == 1:
                return same[0]
        return None

    # ---------- packet entry ----------
    def handle(self, data, addr):
        """Returns list of (bytes, addr) to send."""
        p = unpack(data)
        if not p:
            return []
        ptype, slot, room, body = p
        if self.allowed_room and room.upper() != self.allowed_room:
            if ptype != HELLO: return []
            return [(pack_json(RELAY_SLOT, room, {"op": "error", "text": WRONG_ROOM}), addr)]
        now = self.clock()
        members = self.rooms.setdefault(room, {})
        comps = self.companions.setdefault(room, {})
        out = []
        if ptype == HELLO and len(body) >= HELLO_B.size:
            name, avatar, sex = HELLO_B.unpack_from(body)
            name = name.rstrip(b"\0").decode(errors="replace")
            role = body[HELLO_B.size] if len(body) > HELLO_B.size else 0
            if role == 1:
                c = comps.get(addr)
                if c is None:
                    used = {x["slot"] for x in comps.values()}
                    c = {"slot": next(s for s in range(COMPANION_BASE, 0xFE) if s not in used)}
                c.update(name=name, last=now); comps[addr] = c
                out.append((pack(WELCOME, c["slot"], room, WELCOME_B.pack(c["slot"], MAX_PER_ROOM)), addr))
                out.append((pack_json(RELAY_SLOT, room, self.roster(room)), addr))
                for s, m in members.items():
                    for t, k in ((STATE, "state"), (PARTY, "party"), (STATUS, "status")):
                        if m.get(k):
                            out.append((pack(t, s, room, m[k]), addr))
                out.append((pack_json(RELAY_SLOT, room, self.trade_state(room)), addr))
                out.append((pack_json(RELAY_SLOT, room, self.box_state()), addr))
                out.append((pack_json(RELAY_SLOT, room, self.dex_state(room)), addr))
                return out
            mine = next((s for s, m in members.items() if m["addr"] == addr), None)
            if mine is None:
                free = [s for s in range(MAX_PER_ROOM) if s not in members]
                if not free:
                    return [(pack(FULL, 0xFF, room), addr)]
                mine = free[0]
            base = name
            prev = members.get(mine)
            if prev and prev.get("base_name") == base:
                name = prev["name"]  # re-HELLO keeps the disambiguated name
            else:
                name = CS.dedupe_name(base, [m["name"] for s, m in members.items() if s != mine])
            members[mine] = {"addr": addr, "last": now, "name": name, "base_name": base, "avatar": avatar, "sex": sex, "state": None, "party": None, "status": None, "party_t": 0.0, "dex": None}
            if name != base:
                out += self._event(room, {"op": "warning", "kind": "duplicate_name", "slot": mine, "name": name, "base_name": base,
                                          "text": f"Both players picked the name '{base}' - the second one is shown as '{name}'. Give yourselves different names in the Setup tab and click Install to Ryujinx again."})
            out.append((pack(WELCOME, mine, room, WELCOME_B.pack(mine, MAX_PER_ROOM)), addr))
            for s, m in members.items():
                if s != mine and m["state"]:
                    out.append((pack(STATE, s, room, m["state"]), addr))
            out += self._comp_out(room, pack_json(RELAY_SLOT, room, self.roster(room)))
            return out
        if slot >= COMPANION_BASE:
            c = comps.get(addr)
            if c is None or c["slot"] != slot:
                return []
            c["last"] = now
            if ptype == PING:
                return [(pack(PING, slot, room), addr)]
            if ptype == BYE:
                comps.pop(addr, None); return []
            if ptype == JSON:
                try:
                    msg = json.loads(body.decode())
                except (ValueError, UnicodeDecodeError):
                    return []
                if isinstance(msg, dict):
                    return self._companion_cmd(room, c, addr, msg)
            return []
        m = members.get(slot)
        if m is None or m["addr"] != addr:
            return []  # unknown sender: must HELLO first
        m["last"] = now
        others = [(o["addr"]) for s, o in members.items() if s != slot]
        if ptype == STATE and len(body) >= STATE_B.size:
            m["state"] = body[:STATE_B.size]
            pkt = pack(STATE, slot, room, m["state"])
            out += [(pkt, a) for a in others] + self._comp_out(room, pkt)
        elif ptype == PARTY and len(body) >= PARTY_B_SIZE:
            m["party"] = body[:PARTY_B_SIZE]; m["party_t"] = now
            self.last_party[(room, slot)] = (m["party"], now)
            out += self._comp_out(room, pack(PARTY, slot, room, m["party"]))
        elif ptype == STATUS and len(body) >= STATUS_B.size:
            m["status"] = body[:STATUS_B.size]
            out += self._comp_out(room, pack(STATUS, slot, room, m["status"]))
        elif ptype == GIFT_ACK and len(body) >= GIFT_ACK_B.size:
            gid, st, kind, item, amount = GIFT_ACK_B.unpack_from(body)
            out += self._event(room, {"op": "gift_ack", "id": gid, "to": slot, "to_name": m["name"], "status": st,
                                      "status_text": STATUS_TEXT.get(st, str(st)), "kind": "money" if kind == 0 else "item", "item": item, "amount": amount})
        elif ptype in (TRADE_DATA, TRADE_ACK):
            out += self._trade_from_game(room, slot, ptype, body)
        elif ptype == WARP_ACK and len(body) >= WARP_ACK_B.size:
            rid, st = WARP_ACK_B.unpack_from(body)
            out += self._event(room, {"op": "warp_ack", "id": rid, "slot": slot, "status": st, "status_text": STATUS_TEXT.get(st, str(st))})
        elif ptype in (BOX_DATA, BOX_ACK):
            out += self._box_from_game(room, slot, ptype, body)
        elif ptype == TEAM_DATA and len(body) >= TEAM_DATA_H.size + PKM_SIZE:
            out += self._pvp_from_game(room, slot, body)
        elif ptype == DEX and len(body) >= CS.DEX_N:
            out += self._dex_from_game(room, slot, bytes(body[:CS.DEX_N]))
        elif ptype == BYE:
            out += self._drop(room, slot)
        elif ptype == PING:
            out.append((pack(PING, slot, room), addr))
        return out

    # ---------- companion commands ----------
    def _companion_cmd(self, room, c, addr, msg):
        op = msg.get("op"); members = self.rooms.get(room, {})
        me = self._resolve_me(room, c, msg, addr)
        err = lambda text: [(pack_json(RELAY_SLOT, room, {"op": "error", "for": op, "text": text}), addr)]
        if op == "gift":
            to = msg.get("to"); kind = msg.get("kind"); amount = msg.get("amount"); item = msg.get("item", 0)
            if to not in members:
                return err("that player is not connected")
            if to == me:
                return err("that's your own player - pick your brother (both of you may be using the same name)")
            if kind not in ("money", "item") or not isinstance(amount, int) or not isinstance(item, int):
                return err("bad gift")
            if kind == "money" and not 1 <= amount <= MONEY_MAX:
                return err(f"money must be 1-{MONEY_MAX}")
            if kind == "item" and (not 1 <= item <= ITEM_MAX or not 1 <= amount <= QTY_MAX):
                return err(f"item id 1-{ITEM_MAX}, quantity 1-{QTY_MAX}")
            gid = self._id()
            body = GIFT_B.pack(gid, 0 if kind == "money" else 1, to, item if kind == "item" else 0, amount)
            out = [(pack(GIFT, RELAY_SLOT, room, body), members[to]["addr"])]
            frm = members[me]["name"] if me in members else c["name"]
            return out + self._event(room, {"op": "gift_sent", "id": gid, "from": me, "from_name": frm, "to": to, "to_name": members[to]["name"],
                                            "kind": kind, "item": item, "amount": amount})
        if op == "warp":
            to = msg.get("to")
            if me is None or me not in members:
                return err("your game is not connected (companion name must match your in-game co-op name)")
            if to == me:
                return err("that's your own player - pick your brother (both of you may be using the same name)")
            if to not in members or not members[to]["state"]:
                return err("brother's position unknown")
            st = parse_state(members[to]["state"])
            rid = self._id()
            pkt = pack(WARP, RELAY_SLOT, room, WARP_B.pack(rid, st["zone"], *st["pos"]))
            return [(pkt, members[me]["addr"])] + self._event(room, {"op": "warp_sent", "id": rid, "slot": me, "to": to, "zone": st["zone"]})
        if op in ("trade_offer", "trade_confirm", "trade_cancel"):
            if me is None:
                return err("your game is not connected (companion name must match your in-game co-op name)")
            return self._trade_cmd(room, me, op, msg, err)
        if op == "roster":
            return [(pack_json(RELAY_SLOT, room, self.roster(room)), addr)]
        if op in ("box_deposit", "box_withdraw"):
            if me is None or me not in members:
                return err("your game is not connected (companion name must match your in-game co-op name)")
            return self._box_cmd(room, me, op, msg, err)
        if op == "box_state":
            return [(pack_json(RELAY_SLOT, room, self.box_state()), addr)]
        if op == "dex_toggle":
            self.dex_enabled[room] = bool(msg.get("on", True))
            out = self._event(room, self.dex_state(room))
            return out + (self._dex_push(room) if self.dex_enabled[room] else [])
        if op == "emote":
            key = msg.get("emote")
            if key not in CS.EMOTES:
                return err("unknown emote")
            code, icon, label = CS.EMOTES[key]
            frm = members[me]["name"] if me in members else c["name"]
            out = []
            if me in members:
                pkt = pack(EMOTE, RELAY_SLOT, room, EMOTE_B.pack(me, code))
                out += [(pkt, o["addr"]) for s, o in members.items() if s != me]
            bl = CS.balloon_for(key)
            return out + self._event(room, {"op": "emote", "from": me, "from_name": frm, "emote": key, "icon": icon, "label": label,
                                            "balloon": bl[1] if bl else None})
        if op == "pvp_challenge":
            return self._pvp_cmd(room, me, msg, err)
        return []

    # ---------- v0.4 shared PC box ----------
    def box_state(self, note=""):
        return {"op": "box_state", "slots": self.box.public(), "locked": sorted(self.box.locks), "note": note}

    def _box_cmd(self, room, me, op, msg, err):
        if any(o["room"] == room and o["player"] == me for o in self.box_ops.values()):
            return err("a box move for you is already in progress")
        p = parse_party(self.rooms[room][me]["party"]) if self.rooms[room][me]["party"] else None
        if not p:
            return err("party not received yet - walk around in-game for a second")
        now = self.clock()
        if op == "box_deposit":
            idx = msg.get("idx")
            if not isinstance(idx, int) or not 0 <= idx < 6:
                return err("pick a party slot 1-6")
            mon = p["mons"][idx]
            if not mon:
                return err("that party slot is empty")
            if mon["egg"]:
                return err("eggs can't go in the shared box")
            g = CS.deposit_allowed(p["mons"], p["count"], idx, p["follow"] if p["follow"] != 0xFF else -1)
            if g != CS.ST_OK:
                return err(STATUS_TEXT.get(g, "not allowed"))
            bs = self.box.free_slot(msg.get("box_slot") if isinstance(msg.get("box_slot"), int) else None)
            if bs is None:
                return err("shared box slot is not free" if isinstance(msg.get("box_slot"), int) else "shared box is full (30)")
            oid = self._id()
            o = {"id": oid, "kind": "deposit", "room": room, "player": me, "idx": idx, "pid": mon["pid"], "box_slot": bs, "phase": "req",
                 "t": now, "last_send": now, "species": mon["species"], "level": mon["level"], "shiny": mon["shiny"]}
            self.box_ops[oid] = o; self.box.locks[bs] = oid
            return self._box_send(o) + self._event(room, self.box_state(f"{self.rooms[room][me]['name']} is depositing {mon['species']}..."))
        bs = msg.get("box_slot")
        if not isinstance(bs, int) or not 0 <= bs < CS.BOX_SLOTS or self.box.slots[bs] is None:
            return err("that shared box slot is empty")
        if bs in self.box.locks or self.box.slots[bs].get("pending"):
            return err("that Pokemon is busy")
        g = CS.withdraw_allowed(p["count"])
        if g != CS.ST_OK:
            return err("your party is full (6)")
        entry = self.box.slots[bs]
        data = self.box.data(bs)
        backup = self.box.backup(data, f"withdraw_{room}_{self.rooms[room][me]['name']}_box{bs + 1}_species{entry.get('species', 0)}")
        oid = self._id()
        o = {"id": oid, "kind": "withdraw", "room": room, "player": me, "pid": entry["pid"], "box_slot": bs, "phase": "add",
             "t": now, "last_send": now, "data": data, "backup": backup, "species": entry.get("species", 0)}
        self.box_ops[oid] = o; self.box.locks[bs] = oid
        return self._box_send(o) + self._event(room, self.box_state(f"{self.rooms[room][me]['name']} is withdrawing..."))

    def _box_send(self, o):
        m = self.rooms.get(o["room"], {}).get(o["player"])
        if not m:
            return []
        if o["phase"] == "req":
            pkt = pack(BOX_REQ, RELAY_SLOT, o["room"], BOX_REQ_B.pack(o["id"], o["idx"], o["pid"]))
        elif o["phase"] == "remove":
            pkt = pack(BOX_REMOVE, RELAY_SLOT, o["room"], BOX_REMOVE_B.pack(o["id"], o["idx"], o["pid"]))
        else:
            pkt = pack(BOX_ADD, RELAY_SLOT, o["room"], BOX_ADD_H.pack(o["id"], 0, o["pid"]) + o["data"])
        return [(pkt, m["addr"])]

    def _box_finish(self, o, ok, note):
        self.box_ops.pop(o["id"], None); self.box.locks.pop(o["box_slot"], None)
        room = o["room"]
        ev = {"op": "box_done", "id": o["id"], "kind": o["kind"], "ok": ok, "player": o["player"], "box_slot": o["box_slot"],
              "species": o.get("species", 0), "note": note}
        return self._event(room, ev) + self._event(room, self.box_state(note))

    def _box_from_game(self, room, slot, ptype, body):
        if ptype == BOX_DATA and len(body) >= BOX_DATA_H.size + PKM_SIZE:
            oid, idx, st, species, pid = BOX_DATA_H.unpack_from(body)
            o = self.box_ops.get(oid)
            if not o or o["player"] != slot or o["room"] != room or o["phase"] != "req":
                return []
            data = bytes(body[BOX_DATA_H.size:BOX_DATA_H.size + PKM_SIZE])
            if st != 0 or pid != o["pid"] or idx != o["idx"] or struct.unpack_from("<I", data)[0] != pid:
                return self._box_finish(o, False, f"deposit cancelled: {STATUS_TEXT.get(st, 'data mismatch') if st else 'data mismatch'} - nothing was changed")
            name = self.rooms[room][slot]["name"]
            o["backup"] = self.box.backup(data, f"deposit_{room}_{name}_slot{idx + 1}_species{species}")
            self.box.put(o["box_slot"], data, {"pid": pid, "species": species, "level": o["level"], "shiny": o["shiny"], "depositor": name,
                                               "ts": time.strftime("%Y-%m-%d %H:%M")}, pending=True)
            o["phase"] = "remove"; o["t"] = o["last_send"] = self.clock()
            return self._box_send(o)
        if ptype == BOX_ACK and len(body) >= BOX_ACK_B.size:
            oid, op, st, pid = BOX_ACK_B.unpack_from(body)
            o = self.box_ops.get(oid)
            if not o or o["player"] != slot or o["room"] != room or pid != o["pid"]:
                return []
            if o["kind"] == "deposit" and op == 1 and o["phase"] == "remove":
                if st == 0:
                    self.box.finalize(o["box_slot"])
                    return self._box_finish(o, True, f"deposited into shared box slot {o['box_slot'] + 1}")
                self.box.clear(o["box_slot"])  # rollback: the Pokemon is still in the party
                return self._box_finish(o, False, f"deposit rolled back: {STATUS_TEXT.get(st, st)}")
            if o["kind"] == "withdraw" and op == 2:
                if st == 0:
                    self.box.clear(o["box_slot"])
                    return self._box_finish(o, True, "withdrawn to party")
                return self._box_finish(o, False, f"withdraw failed: {STATUS_TEXT.get(st, st)} - it stays in the shared box")
        return []

    def _pid_in_party(self, room, slot, pid, since):
        body, t = self.last_party.get((room, slot), (None, 0.0))
        if not body or t <= since:
            return None  # unknown
        p = parse_party(body)
        return any(x and x["pid"] == pid for x in p["mons"])

    def _box_tick(self):
        now = self.clock(); out = []
        for o in list(self.box_ops.values()):
            gone = o["player"] not in self.rooms.get(o["room"], {})
            if gone or now - o["t"] > TRADE_TIMEOUT:
                if o["phase"] == "req":
                    out += self._box_finish(o, False, "deposit cancelled (disconnect/timeout) - nothing was changed")
                elif o["phase"] == "remove":
                    there = self._pid_in_party(o["room"], o["player"], o["pid"], o["t"])
                    if there is False:
                        self.box.finalize(o["box_slot"]); out += self._box_finish(o, True, "deposit confirmed from party snapshot")
                    else:  # still in party or unknown: never lose it - keep it in the party, drop the box copy (backup kept)
                        self.box.clear(o["box_slot"]); out += self._box_finish(o, False, f"deposit rolled back (disconnect/timeout). Backup: {o.get('backup')}")
                else:
                    there = self._pid_in_party(o["room"], o["player"], o["pid"], o["t"])
                    if there:
                        self.box.clear(o["box_slot"]); out += self._box_finish(o, True, "withdraw confirmed from party snapshot")
                    else:
                        out += self._box_finish(o, False, "withdraw cancelled (disconnect/timeout) - it stays in the shared box")
                continue
            if now - o["last_send"] >= TRADE_RETRY:
                o["last_send"] = now; out += self._box_send(o)
        return out

    # ---------- v0.5.0 PvP: fetch brother's live team ----------
    def _pvp_cmd(self, room, me, msg, err):
        members = self.rooms.get(room, {})
        if me is None or me not in members:
            return err("your game is not connected (companion name must match your in-game co-op name)")
        to = msg.get("to")
        if to is None:
            others = [s for s in members if s != me]
            to = others[0] if len(others) == 1 else None
        if to == me:
            return err("you can't challenge yourself - pick your brother (both of you may be using the same name)")
        if to not in members:
            return err("brother is not connected")
        if any(p["room"] == room and p["challenger"] == me for p in self.pvp.values()):
            return err("a PvP challenge is already in progress")
        rid = self._id(); now = self.clock()
        p = {"id": rid, "room": room, "challenger": me, "target": to, "count": None, "mons": {}, "t": now, "last_send": now}
        self.pvp[rid] = p
        return self._pvp_send(p) + self._event(room, {"op": "pvp_status", "id": rid, "phase": "requesting", "challenger": me, "target": to,
                                                       "text": f"{members[me]['name']} challenged {members[to]['name']} - fetching the live team..."})

    def _pvp_send(self, p):
        m = self.rooms.get(p["room"], {}).get(p["target"])
        return [(pack(TEAM_REQ, RELAY_SLOT, p["room"], TEAM_REQ_B.pack(p["id"])), m["addr"])] if m else []

    def _pvp_from_game(self, room, slot, body):
        rid, idx, st, count, species, pid = TEAM_DATA_H.unpack_from(body)
        p = self.pvp.get(rid)
        if not p or p["room"] != room or p["target"] != slot:
            return []
        if st != 0 and idx == 0xFF:
            return self._pvp_finish(p, False, f"brother's game is not ready ({STATUS_TEXT.get(st, st)}) - try again in the overworld")
        if not 1 <= count <= 6 or idx >= count:
            return []
        p["count"] = count
        data = bytes(body[TEAM_DATA_H.size:TEAM_DATA_H.size + PKM_SIZE])
        if st == 0 and struct.unpack_from("<I", data)[0] == pid and species:
            p["mons"][idx] = (species, pid, data)
        else:
            p["mons"][idx] = None  # egg / unreadable slot: skipped
        if len(p["mons"]) >= count:
            return self._pvp_save(p)
        return []

    def _pvp_save(self, p):
        members = self.rooms.get(p["room"], {})
        tname = members.get(p["target"], {}).get("name", f"slot{p['target']}")
        safe = "".join(ch for ch in tname if ch.isalnum() or ch in "-_") or "brother"
        d = os.path.join(self.pvp_dir, f"{time.strftime('%Y%m%d-%H%M%S')}_req{p['id']}_{safe}")
        os.makedirs(d, exist_ok=True)
        mons = []
        for i in sorted(p["mons"]):
            v = p["mons"][i]
            if not v:
                continue
            species, pid, data = v
            fn = os.path.join(d, f"slot{i + 1}_species{species}.pb8")
            with open(fn, "wb") as f:
                f.write(data)
            mons.append({"idx": i, "species": species, "pid": pid, "file": fn})
        p["files"] = mons; p["dir"] = d
        if not mons:
            return self._pvp_finish(p, False, "brother's party had no battle-ready Pokemon")
        return self._pvp_finish(p, True, f"got {tname}'s live team ({len(mons)} Pokemon, exact .pb8). In-game battle launch is not in v0.5.0 - "
                                          f"open the files in PKHeX / import to Showdown, or wait for the in-game version.", mons=mons, dir=d)

    def _pvp_finish(self, p, ok, text, **extra):
        self.pvp.pop(p["id"], None)
        ev = {"op": "pvp_team", "id": p["id"], "ok": ok, "challenger": p["challenger"], "target": p["target"], "text": text}
        ev.update(extra)
        return self._event(p["room"], ev)

    def _pvp_tick(self):
        now = self.clock(); out = []
        for p in list(self.pvp.values()):
            if p["target"] not in self.rooms.get(p["room"], {}):
                out += self._pvp_finish(p, False, "brother disconnected"); continue
            if now - p["t"] > PVP_TIMEOUT:
                out += self._pvp_finish(p, False, "brother's game didn't answer (needs v0.5.0 with PvP enabled, and must be in the overworld)"); continue
            if now - p["last_send"] >= PVP_RETRY:
                p["mons"] = {}; p["last_send"] = now; out += self._pvp_send(p)
        return out

    # ---------- v0.4 shared pokedex ----------
    def dex_state(self, room):
        u = self.dex_union.get(room) or bytes(CS.DEX_N)
        seen, caught = CS.dex_counts(u)
        return {"op": "dex_state", "enabled": self.dex_enabled.get(room, True), "seen": seen, "caught": caught,
                "recent": [{"species": s, "status": st, "by": by} for s, st, by in self.dex_recent.get(room, [])[-12:]]}

    def _dex_from_game(self, room, slot, dex):
        members = self.rooms.get(room, {})
        members[slot]["dex"] = dex
        old = self.dex_union.get(room)
        new = CS.dex_union([m["dex"] for m in members.values() if m.get("dex")] + ([old] if old else []))
        self.dex_union[room] = new
        diff = CS.dex_diff(old, new) if old else []
        if diff:
            rec = self.dex_recent.setdefault(room, [])
            rec += [(s, st, members[slot]["name"]) for s, st in diff]
            del rec[:-50]
        out = self._event(room, self.dex_state(room)) if (diff or old is None) else []
        return out + (self._dex_push(room) if self.dex_enabled.get(room, True) else [])

    def _dex_push(self, room):
        u = self.dex_union.get(room)
        if not u:
            return []
        return [(pack(DEX_SYNC, RELAY_SLOT, room, u), m["addr"]) for m in self.rooms.get(room, {}).values()
                if m.get("dex") and CS.dex_needs(m["dex"], u)]

    # ---------- trading ----------
    def _new_trade(self):
        return {"id": 0, "phase": "idle", "offers": {}, "confirm": set(), "data": {}, "acks": set(), "pids": {}, "species": {}, "t": 0.0, "last_send": 0.0, "note": ""}

    def trade_state(self, room):
        t = self.trades.get(room) or self._new_trade()
        return {"op": "trade_state", "id": t["id"], "phase": t["phase"], "offers": {str(k): v for k, v in t["offers"].items()},
                "confirm": sorted(t["confirm"]), "acks": sorted(t["acks"]), "note": t["note"]}

    def _party_mon(self, room, slot, idx):
        m = self.rooms.get(room, {}).get(slot)
        p = parse_party(m["party"]) if m and m["party"] else None
        return p["mons"][idx] if p and 0 <= idx < 6 else None

    def _trade_cmd(self, room, me, op, msg, err):
        t = self.trades.setdefault(room, self._new_trade())
        busy = t["phase"] in ("collecting", "committing")
        if op == "trade_cancel":
            if t["phase"] == "committing":
                return err("trade is being written - cannot cancel now")
            self.trades[room] = self._new_trade(); self.trades[room]["note"] = "cancelled"
            return self._event(room, self.trade_state(room))
        if busy:
            return err("a trade is already in progress")
        if t["phase"] in ("done", "rolled_back", "failed", "cancelled"):
            t = self.trades[room] = self._new_trade()
        if op == "trade_offer":
            idx = msg.get("idx")
            if not isinstance(idx, int) or not 0 <= idx < 6:
                return err("pick a party slot 1-6")
            mon = self._party_mon(room, me, idx)
            if not mon:
                return err("that party slot is empty")
            if mon["egg"]:
                return err("eggs can't be traded")
            if me not in t["offers"] and len(t["offers"]) >= 2:
                return err("two players are already trading")
            t["offers"][me] = idx; t["pids"][me] = mon["pid"]; t["species"][me] = mon["species"]
            t["confirm"] = set(); t["phase"] = "offering"; t["note"] = ""
            return self._event(room, self.trade_state(room))
        if op == "trade_confirm":
            if me not in t["offers"] or len(t["offers"]) != 2:
                return err("both players must lock an offer first")
            # offer must still match the live party (no swapping after locking)
            for s, idx in t["offers"].items():
                mon = self._party_mon(room, s, idx)
                if not mon or mon["pid"] != t["pids"][s]:
                    t["confirm"] = set(); t["note"] = "a party changed - re-lock offers"
                    return self._event(room, self.trade_state(room))
            t["confirm"].add(me)
            out = []
            if len(t["confirm"]) == 2:
                t["id"] = self._id(); t["phase"] = "collecting"; t["t"] = t["last_send"] = self.clock()
                out += self._send_reqs(room, t)
            return out + self._event(room, self.trade_state(room))
        return []

    def _send_reqs(self, room, t):
        members = self.rooms.get(room, {})
        return [(pack(TRADE_REQ, RELAY_SLOT, room, TRADE_REQ_B.pack(t["id"], idx, t["pids"][s])), members[s]["addr"])
                for s, idx in t["offers"].items() if s not in t["data"] and s in members]

    def _send_commits(self, room, t):
        members = self.rooms.get(room, {}); out = []
        a, b = list(t["offers"])
        for me, peer in ((a, b), (b, a)):
            if me in t["acks"] or me not in members:
                continue
            body = TRADE_COMMIT_H.pack(t["id"], t["offers"][me], t["pids"][me]) + t["data"][peer]
            out.append((pack(TRADE_COMMIT, RELAY_SLOT, room, body), members[me]["addr"]))
        return out

    def _backup(self, room, t):
        os.makedirs(self.backup_dir, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S"); paths = []
        members = self.rooms.get(room, {})
        for s, data in t["data"].items():
            name = "".join(ch for ch in members.get(s, {}).get("name", f"slot{s}") if ch.isalnum() or ch in "-_") or f"slot{s}"
            base = os.path.join(self.backup_dir, f"{stamp}_trade{t['id']}_{room}_{name}_slot{t['offers'][s] + 1}_species{t['species'][s]}")
            with open(base + ".pb8", "wb") as f:
                f.write(data)
            with open(base + ".json", "w") as f:
                json.dump({"room": room, "trade_id": t["id"], "player_slot": s, "party_index": t["offers"][s], "pid": t["pids"][s],
                           "species": t["species"][s], "format": "BDSP PokemonParam Serialize_FullData (344 bytes, encoded; PKHeX .pb8 party format)"}, f, indent=1)
            paths.append(base + ".pb8")
        t["backups"] = paths
        return paths

    def _trade_from_game(self, room, slot, ptype, body):
        t = self.trades.get(room)
        if not t or slot not in t["offers"]:
            return []
        if ptype == TRADE_DATA and len(body) >= TRADE_DATA_H.size + PKM_SIZE and t["phase"] == "collecting":
            tid, idx, st, species, pid = TRADE_DATA_H.unpack_from(body)
            data = body[TRADE_DATA_H.size:TRADE_DATA_H.size + PKM_SIZE]
            if tid != t["id"] or idx != t["offers"][slot]:
                return []
            if st != 0 or pid != t["pids"][slot] or species != t["species"][slot] or struct.unpack_from("<I", data)[0] != pid:
                self.trades[room] = self._new_trade(); self.trades[room]["phase"] = "failed"
                self.trades[room]["note"] = f"{self.rooms[room][slot]['name']}: {STATUS_TEXT.get(st, 'data mismatch') if st else 'data mismatch'} - nothing was changed"
                return self._event(room, self.trade_state(room))
            t["data"][slot] = bytes(data)
            if len(t["data"]) == 2:
                paths = self._backup(room, t)
                t["phase"] = "committing"; t["t"] = t["last_send"] = self.clock()
                return self._send_commits(room, t) + self._event(room, dict(self.trade_state(room), backups=paths))
            return []
        if ptype == TRADE_ACK and len(body) >= TRADE_ACK_B.size and t["phase"] in ("committing", "rolling_back"):
            tid, idx, st, new_pid = TRADE_ACK_B.unpack_from(body)
            if tid != t["id"]:
                return []
            peer = next(s for s in t["offers"] if s != slot)
            if t["phase"] == "rolling_back":
                if new_pid == t["pids"][slot]:
                    t.setdefault("restored", set()).add(slot)
                return []
            if new_pid == t["pids"][peer] and st in (0, 4):  # 4 = already applied (retransmitted commit)
                t["acks"].add(slot)
                if len(t["acks"]) == 2:
                    t["phase"] = "done"; t["note"] = "trade complete"
                    names = {s: self.rooms[room][s]["name"] for s in t["offers"]}
                    return self._event(room, self.trade_state(room)) + self._event(room, {"op": "trade_done", "id": t["id"],
                           "swapped": [{"slot": s, "name": names[s], "gave": t["species"][s], "got": t["species"][[x for x in t["offers"] if x != s][0]]} for s in t["offers"]]})
                return []
            return self._rollback(room, t, f"{self.rooms[room][slot]['name']} could not receive ({STATUS_TEXT.get(st, st)})")
        return []

    def _rollback(self, room, t, why):
        """Restore every participant that already received the peer's Pokemon back to its own original data."""
        members = self.rooms.get(room, {}); out = []
        a, b = list(t["offers"])
        for me, peer in ((a, b), (b, a)):
            if me in t["acks"] and me in members:
                body = TRADE_COMMIT_H.pack(t["id"], t["offers"][me], t["pids"][peer]) + t["data"][me]
                out.append((pack(TRADE_COMMIT, RELAY_SLOT, room, body), members[me]["addr"]))
        t["phase"] = "rolling_back" if out else "rolled_back"
        t["note"] = f"trade rolled back: {why}. Backups: {', '.join(t.get('backups', []))}"
        t["rollback_until"] = self.clock() + TRADE_TIMEOUT
        return out + self._event(room, self.trade_state(room))

    def _trade_tick(self, room):
        t = self.trades.get(room); now = self.clock(); out = []
        if not t or t["phase"] not in ("collecting", "committing", "rolling_back"):
            return out
        members = self.rooms.get(room, {})
        gone = [s for s in t["offers"] if s not in members]
        if t["phase"] == "collecting":
            if gone or now - t["t"] > TRADE_TIMEOUT:
                self.trades[room] = self._new_trade(); self.trades[room]["phase"] = "failed"
                self.trades[room]["note"] = "a player disconnected before the trade started - nothing was changed"
                return self._event(room, self.trade_state(room))
            if now - t["last_send"] >= TRADE_RETRY:
                t["last_send"] = now; out += self._send_reqs(room, t)
        elif t["phase"] == "committing":
            if gone or now - t["t"] > TRADE_TIMEOUT:
                return self._rollback(room, t, "a player disconnected mid-trade" if gone else "timed out")
            if now - t["last_send"] >= TRADE_RETRY:
                t["last_send"] = now; out += self._send_commits(room, t)
        elif t["phase"] == "rolling_back":
            pending = [s for s in t["acks"] if s not in t.get("restored", set()) and s in members]
            if not pending or now > t["rollback_until"]:
                t["phase"] = "rolled_back"; return self._event(room, self.trade_state(room))
            if now - t["last_send"] >= TRADE_RETRY:
                t["last_send"] = now; a, b = list(t["offers"])
                for me, peer in ((a, b), (b, a)):
                    if me in pending:
                        body = TRADE_COMMIT_H.pack(t["id"], t["offers"][me], t["pids"][peer]) + t["data"][me]
                        out.append((pack(TRADE_COMMIT, RELAY_SLOT, room, body), members[me]["addr"]))
        return out

    # ---------- lifecycle ----------
    def _drop(self, room, slot):
        members = self.rooms.get(room, {})
        members.pop(slot, None)
        pkt = pack(PEER_LEFT, slot, room, bytes([slot]))
        out = [(pkt, o["addr"]) for o in members.values()] + self._comp_out(room, pkt)
        out += self._comp_out(room, pack_json(RELAY_SLOT, room, self.roster(room)))
        out += self._trade_tick(room)
        out += self._box_tick()
        if not members and not self.companions.get(room):
            self.rooms.pop(room, None); self.companions.pop(room, None); self.trades.pop(room, None)
        return out

    def sweep(self):
        now = self.clock(); out = []
        for room in list(self.rooms):
            for slot, m in list(self.rooms.get(room, {}).items()):
                if now - m["last"] > self.timeout:
                    out += self._drop(room, slot)
            for a, c in list(self.companions.get(room, {}).items()):
                if now - c["last"] > self.timeout:
                    self.companions[room].pop(a, None)
            if room in self.rooms:
                out += self._trade_tick(room)
        out += self._box_tick()
        out += self._pvp_tick()
        return out


def _loop(sock, relay, stop=None):
    last_sweep = time.monotonic()
    while not (stop and stop.is_set()):
        r, _, _ = select.select([sock], [], [], 0.25)
        out = []
        if r:
            try:
                data, addr = sock.recvfrom(2048)
                out = relay.handle(data, addr)
            except (ConnectionResetError, OSError):
                pass  # Windows reports ICMP port-unreachable as recv errors; ignore
        if time.monotonic() - last_sweep > 0.5:
            out += relay.sweep(); last_sweep = time.monotonic()
        for pkt, a in out:
            try: sock.sendto(pkt, a)
            except OSError: pass


def serve(host, port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((host, port))
    print(f"BDSP co-op relay (protocol v2) listening on udp://{host}:{port}")
    _loop(sock, Relay())


class RelayThread:
    """Runs the relay in a background thread (used by the BDSPCoop.exe 'Start Host Server' button)."""
    def __init__(self, host="0.0.0.0", port=27015, backup_dir=None, box_root=None, allowed_room=None):
        import threading
        self.host, self.port = host, port
        self.relay = Relay(backup_dir=backup_dir, box_root=box_root, allowed_room=allowed_room)
        self._stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((host, port))  # raises OSError if the port is busy
        self.thread = threading.Thread(target=_loop, args=(self.sock, self.relay, self._stop), daemon=True)

    def start(self):
        self.thread.start(); return self

    def players(self):
        """[(room, slot, name)] snapshot of connected game players."""
        return [(room, s, m["name"]) for room, mem in list(self.relay.rooms.items()) for s, m in list(mem.items())]

    def stop(self):
        self._stop.set(); self.thread.join(2); self.sock.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=27015)
    a = ap.parse_args()
    serve(a.host, a.port)
