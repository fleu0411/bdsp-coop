import json, os, struct, sys, tempfile, unittest
HERE = os.path.dirname(__file__)
sys.path[:0] = [os.path.join(HERE, ".."), os.path.join(HERE, "..", "..", "helper")]
import relay_server as R
import coop_logic as L
import coop_shared as CS
import coop_data as D

ROOM = "CONN-01"
ROOT = os.path.join(HERE, "..", "..")
def hello(name, role=0): return R.pack(R.HELLO, 0xFF, ROOM, R.HELLO_B.pack(name.encode(), 0, 0) + bytes([role]))
def mon(sp, lv=10, pid=1, shiny=False, fainted=False, egg=False):
    return {"species": sp, "form": 0, "level": lv, "shiny": shiny, "fainted": fainted, "egg": egg, "item": 0, "hp": 0 if fainted else 30, "maxhp": 30, "pid": pid}
def by_type(out, t): return [(R.unpack(p), a) for p, a in out if R.unpack(p)[0] == t]
def jsons(out): return [json.loads(R.unpack(p)[3]) for p, a in out if R.unpack(p)[0] == R.JSON]
def pkm(pid, fill): return struct.pack("<I", pid) + bytes([fill]) * (R.PKM_SIZE - 4)
def state(slot, zone, pos): return R.pack(R.STATE, slot, ROOM, R.STATE_B.pack(1, zone, 0, 0, *pos, 90.0))


class Clock:
    t = 0.0
    def __call__(self): return self.t


class Base(unittest.TestCase):
    def setUp(self):
        self.clk = Clock(); self.tmp = tempfile.mkdtemp()
        self.r = R.Relay(timeout=10, clock=self.clk, backup_dir=os.path.join(self.tmp, "bk"), box_root=os.path.join(self.tmp, "BDSPCoop"))
        self.A, self.B, self.C = ("1.1.1.1", 1), ("2.2.2.2", 2), ("3.3.3.3", 3)
        self.a = R.unpack(self.r.handle(hello("Connor"), self.A)[0][0])[3][0]
        self.b = R.unpack(self.r.handle(hello("Bro"), self.B)[0][0])[3][0]
        self.c = R.unpack(self.r.handle(hello("Connor", role=1), self.C)[0][0])[3][0]
    def party(self, slot, addr, mons, follow=0xFF):
        self.clk.t += 0.01
        return self.r.handle(R.pack(R.PARTY, slot, ROOM, R.build_party(mons, follow)), addr)
    def cmd(self, obj):
        return self.r.handle(R.pack_json(self.c, ROOM, obj), self.C)
    def game(self, t, body, slot=None, addr=None):
        return self.r.handle(R.pack(t, self.a if slot is None else slot, ROOM, body), addr or self.A)


class SharedBoxTests(Base):
    def deposit(self, pid=7, fill=0xAB, idx=1):
        self.party(self.a, self.A, [mon(393, pid=1), mon(25, 12, pid=pid, shiny=True), None, None, None, None], follow=0)
        out = self.cmd({"op": "box_deposit", "idx": idx})
        req = by_type(out, R.BOX_REQ); self.assertEqual(len(req), 1)
        oid, i, epid = R.BOX_REQ_B.unpack(req[0][0][3])
        self.assertEqual((i, epid, req[0][1]), (idx, pid, self.A))
        out = self.game(R.BOX_DATA, R.BOX_DATA_H.pack(oid, idx, 0, 25, pid) + pkm(pid, fill))
        rem = by_type(out, R.BOX_REMOVE); self.assertEqual(len(rem), 1)
        return oid

    def test_deposit_two_phase_backup_and_persist(self):
        oid = self.deposit()
        self.assertTrue(self.r.box.slots[0]["pending"]); self.assertIn(0, self.r.box.locks)
        bk = os.listdir(self.r.box.backup_dir); self.assertEqual(len(bk), 1); self.assertTrue(bk[0].endswith(".pb8"))
        out = self.game(R.BOX_ACK, R.BOX_ACK_B.pack(oid, 1, 0, 7))
        self.assertTrue(any(j["op"] == "box_done" and j["ok"] for j in jsons(out)))
        self.assertFalse(self.r.box.slots[0]["pending"]); self.assertEqual(self.r.box.locks, {})
        again = CS.SharedBox(self.r.box.root)  # persistence
        self.assertEqual((again.slots[0]["species"], again.slots[0]["depositor"], again.slots[0]["shiny"]), (25, "Connor", True))
        self.assertEqual(again.data(0), pkm(7, 0xAB))

    def test_withdraw_backup_first_then_clear(self):
        oid = self.deposit(); self.game(R.BOX_ACK, R.BOX_ACK_B.pack(oid, 1, 0, 7))
        self.party(self.b, self.B, [mon(1, pid=50)] + [None] * 5)
        out = self.r.handle(R.pack_json(self.c, ROOM, {"op": "box_withdraw", "box_slot": 0, "me": self.b}), self.C)
        add = by_type(out, R.BOX_ADD); self.assertEqual(len(add), 1); self.assertEqual(add[0][1], self.B)
        body = add[0][0][3]; woid, _, pid = R.BOX_ADD_H.unpack_from(body)
        self.assertEqual((pid, body[R.BOX_ADD_H.size:]), (7, pkm(7, 0xAB)))
        self.assertEqual(len(os.listdir(self.r.box.backup_dir)), 2)  # backed up before the party write
        out = self.r.handle(R.pack(R.BOX_ACK, self.b, ROOM, R.BOX_ACK_B.pack(woid, 2, 0, 7)), self.B)
        self.assertIsNone(self.r.box.slots[0]); self.assertIsNone(CS.SharedBox(self.r.box.root).slots[0])

    def test_atomic_lock_blocks_second_move(self):
        self.deposit()
        out = self.cmd({"op": "box_deposit", "idx": 1})
        self.assertIn("already in progress", jsons(out)[0]["text"])
        out = self.r.handle(R.pack_json(self.c, ROOM, {"op": "box_withdraw", "box_slot": 0, "me": self.b}), self.C)
        self.assertEqual(jsons(out)[0]["op"], "error")

    def test_rollback_on_remove_failure_and_disconnect(self):
        oid = self.deposit()
        out = self.game(R.BOX_ACK, R.BOX_ACK_B.pack(oid, 1, 4, 7))  # mismatch -> still in party
        self.assertIsNone(self.r.box.slots[0]); self.assertEqual(self.r.box.locks, {})
        self.deposit()
        self.clk.t += 1; self.party(self.a, self.A, [mon(393, pid=1), mon(25, pid=7), None, None, None, None])  # still there
        self.r.rooms[ROOM].pop(self.a)
        self.r.sweep()
        self.assertIsNone(self.r.box.slots[0]); self.assertEqual(self.r.box_ops, {})

    def test_timeout_keeps_box_copy_if_party_shows_removed(self):
        self.deposit()
        self.clk.t += 1; self.party(self.a, self.A, [mon(393, pid=1), None, None, None, None, None])
        self.clk.t += R.TRADE_TIMEOUT + 1; self.r.sweep()
        self.assertFalse(self.r.box.slots[0]["pending"])

    def test_one_mon_guard_and_six_mon_guard(self):
        self.party(self.a, self.A, [mon(393, pid=1)] + [None] * 5)
        self.assertIn("usable", jsons(self.cmd({"op": "box_deposit", "idx": 0}))[0]["text"])
        self.r.box.put(3, pkm(9, 1), {"pid": 9, "species": 4, "level": 5, "shiny": False, "depositor": "Bro"})
        self.party(self.a, self.A, [mon(10 + i, pid=100 + i) for i in range(6)])
        self.assertIn("full", jsons(self.cmd({"op": "box_withdraw", "box_slot": 3}))[0]["text"])
        self.assertEqual(CS.withdraw_allowed(5, battling=True), CS.ST_NOT_READY)

    def test_deposit_guards_pure(self):
        f = lambda **k: mon(1, **k)
        self.assertEqual(CS.deposit_allowed([f()] + [None] * 5, 1, 0, -1), CS.ST_LAST_MON)
        self.assertEqual(CS.deposit_allowed([f(), f(fainted=True)] + [None] * 4, 2, 0, -1), CS.ST_LAST_MON)
        self.assertEqual(CS.deposit_allowed([f(), f()] + [None] * 4, 2, 0, 0), CS.ST_FOLLOWER)
        self.assertEqual(CS.deposit_allowed([f(), f()] + [None] * 4, 2, 1, 0), CS.ST_OK)
        self.assertEqual(CS.deposit_allowed([f(), f()] + [None] * 4, 2, 5, -1), CS.ST_INVALID)
        self.assertEqual(CS.deposit_allowed([{"flags": 1}, {"flags": 1 | 4}] + [None] * 4, 2, 0, -1), CS.ST_LAST_MON)


class DexTests(Base):
    def test_union_and_counts(self):
        a = bytearray(CS.DEX_N); b = bytearray(CS.DEX_N)
        a[0] = 3 | CS.DXF_MALE; b[0] = 2 | CS.DXF_FEMALE; b[24] = 3 | CS.DXF_MALE_COLOR; a[1] = 1
        u = CS.dex_union([a, b])
        self.assertEqual(u[0], 3 | CS.DXF_MALE | CS.DXF_FEMALE); self.assertEqual(u[24] & 3, 3)
        self.assertEqual(CS.dex_counts(u), (2, 2))
        self.assertEqual(CS.dex_needs(a, u), [1, 25]); self.assertEqual(CS.dex_needs(u, u), [])

    def test_dex_calls_mirror_never_downgrade(self):
        self.assertEqual(CS.dex_calls(0, 3 | CS.DXF_MALE), [(0, False)])
        self.assertEqual(CS.dex_calls(2 | CS.DXF_MALE, 3 | CS.DXF_MALE), [(0, False)])
        self.assertEqual(CS.dex_calls(3 | CS.DXF_MALE, 2 | CS.DXF_MALE), [])
        self.assertEqual(CS.dex_calls(0, 1), [])  # 'heard of' is never synced
        self.assertEqual(CS.dex_calls(0, 2 | CS.DXF_FEMALE | CS.DXF_FEMALE_COLOR), [(1, False), (1, True)])

    def test_relay_sync_and_diff_events(self):
        a = bytearray(CS.DEX_N); a[386] = 3 | CS.DXF_MALE
        b = bytearray(CS.DEX_N); b[392] = 2 | CS.DXF_FEMALE
        self.game(R.DEX, bytes(a))
        out = self.r.handle(R.pack(R.DEX, self.b, ROOM, bytes(b)), self.B)
        syncs = by_type(out, R.DEX_SYNC)
        self.assertEqual(sorted(x[1] for x in syncs), sorted([self.A, self.B]))
        u = syncs[0][0][3]; self.assertEqual((u[386] & 3, u[392] & 3), (3, 2))
        st = [j for j in jsons(out) if j["op"] == "dex_state"][-1]
        self.assertEqual((st["seen"], st["caught"]), (2, 1)); self.assertEqual(st["recent"][-1]["species"], 393)
        self.cmd({"op": "dex_toggle", "on": False})
        out = self.game(R.DEX, bytes(a)); self.assertEqual(by_type(out, R.DEX_SYNC), [])
        d = L.Dashboard(os.path.join(self.tmp, "s.json")); d.process(R.JSON, R.RELAY_SLOT, json.dumps(st).encode())
        self.assertEqual(d.dex["caught"], 1)


class AuraTests(unittest.TestCase):
    def test_distance_and_zone(self):
        s = lambda z, p: {"zone": z, "pos": p}
        self.assertEqual(CS.aura_info(s(1, (0, 0, 0)), s(1, (3, 0, 4))), (True, 5.0))
        self.assertFalse(CS.aura_info(s(1, (0, 0, 0)), s(1, (30, 0, 0)))[0])
        self.assertEqual(CS.aura_info(s(1, (0, 0, 0)), s(2, (0, 0, 0))), (False, None))
        self.assertEqual(CS.aura_info(None, s(2, (0, 0, 0))), (False, None))

    def test_never_revives_never_overheals(self):
        self.assertIsNone(CS.aura_heal(0, 30))  # fainted stays fainted (Soul-Link)
        self.assertIsNone(CS.aura_heal(30, 30)); self.assertIsNone(CS.aura_heal(10, 30, egg=True))
        self.assertEqual(CS.aura_heal(29, 30), 30); self.assertEqual(CS.aura_heal(1, 30), 2)

    def test_plugin_source_matches(self):
        src = open(os.path.join(ROOT, "plugin", "src", "coop.rs")).read()
        self.assertIn("if egg || hp == 0 || hp >= max { None }", src)
        self.assertIn("pub const AURA_RANGE: f32 = 7.0;", src)


class MapAndEmoteTests(Base):
    def test_every_real_zone_maps(self):
        skip = {"DIRECT2", "DIRECT4", "EVERYWHERE", "NOTHING", "RECORD", "UNKNOWN"}
        missing = [c for z, c in D.ZONE_CODES.items() if c not in skip and CS.zone_map_point(z, D.ZONE_CODES) is None]
        self.assertEqual(missing, [])
        for z, c in D.ZONE_CODES.items():
            p = CS.zone_map_point(z, D.ZONE_CODES)
            if p: self.assertTrue(0 <= p[0] <= 1000 and 0 <= p[1] <= 700)
        self.assertEqual(CS.zone_map_point(0, D.ZONE_CODES)[2], "Jubilife City")

    def test_emote_broadcast_and_dashboard(self):
        out = self.cmd({"op": "emote", "emote": "heart"})
        em = by_type(out, R.EMOTE); self.assertEqual([x[1] for x in em], [self.B])  # only the other game hops our clone
        self.assertEqual(R.EMOTE_B.unpack(em[0][0][3]), (self.a, 2))
        j = [x for x in jsons(out) if x["op"] == "emote"][0]; self.assertEqual((j["from_name"], j["label"]), ("Connor", "Heart"))
        self.assertEqual(jsons(self.cmd({"op": "emote", "emote": "nope"}))[0]["op"], "error")
        d = L.Dashboard(os.path.join(self.tmp, "s.json"))
        d.process(R.JSON, R.RELAY_SLOT, json.dumps({"op": "roster", "players": [{"slot": 0, "name": "Connor"}]}).encode())
        d.process(R.STATE, 0, R.STATE_B.pack(1, 0, 0, 0, 5.0, 0.0, 6.0, 0.0))
        d.process(R.JSON, R.RELAY_SLOT, json.dumps(j).encode())
        self.assertIn("Heart", d.banner["text"]); self.assertIn("Heart", d.feed[-1])
        mk = d.map_marker(0); self.assertEqual((mk["area"], mk["emote"]), ("Jubilife City", "\u2764\ufe0f"))
        self.assertEqual(len(CS.EMOTES), 16)  # v0.5.0: +9 balloon callouts


class CloneFlickerRegression(unittest.TestCase):
    """Model of BaseEntity::OnEarlyUpdate (0x205AB50) / OnPostLateUpdate (0x205A790) acting on our clone."""
    def run_frames(self, fixed, frames=6, target=10.0):
        tr = 0.0; seen = []
        for _ in range(frames):
            world = saved = tr                       # OnEarlyUpdate
            world = target; tr = target              # our remote.rs write (worldPosition + transform)
            if fixed: saved = target                 # v0.4: also savedPosition
            tr = tr + (world - saved)                # OnPostLateUpdate
            seen.append(tr)
        return seen

    def test_v03_oscillates_v04_stable(self):
        self.assertEqual(len(set(self.run_frames(False)[-4:])), 2)  # flips between two spots (the bug)
        self.assertEqual(set(self.run_frames(True)), {10.0})
        src = open(os.path.join(ROOT, "plugin", "src", "remote.rs")).read()
        self.assertIn("game::wr(c, off::SAVED_POS, shown);", src); self.assertIn("game::wr(c, off::SAVED_YAW, v.yaw);", src)
        g = open(os.path.join(ROOT, "plugin", "src", "game.rs")).read()
        self.assertIn("SAVED_YAW: usize = 0x34", g); self.assertIn("SAVED_POS: usize = 0x38", g)
        lib = open(os.path.join(ROOT, "plugin", "src", "lib.rs")).read()
        self.assertIn("if remote::is_clone(this) { return; }", lib); self.assertIn("this != game::active_field_player()", lib)


if __name__ == "__main__":
    unittest.main()
