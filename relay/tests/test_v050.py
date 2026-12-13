"""v0.5.0: duplicate-name safeguard, balloon mapping, follower sync, PvP live-team transfer."""
import json, os, struct, sys, tempfile, unittest, re
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import relay_server as R
import coop_shared as CS
import coop_logic as L

ROOM = "CONN-01"
A, B, C = ("10.0.0.1", 5000), ("10.0.0.2", 5001), ("10.0.0.1", 6000)  # C = companion on A's PC


def hello(r, addr, name, role=0):
    return r.handle(R.pack(R.HELLO, 0xFF, ROOM, R.HELLO_B.pack(name.encode(), 0, 0) + bytes([role])), addr)


def jsons(out, addr=None):
    res = []
    for pkt, a in out:
        p = R.unpack(pkt)
        if p and p[0] == R.JSON and (addr is None or a == addr):
            res.append(json.loads(p[3].decode()))
    return res


def comp(r, msg):
    c = r.companions[ROOM][C]
    return r.handle(R.pack_json(c["slot"], ROOM, msg), C)


def pkm(pid, species):
    d = bytearray(344); struct.pack_into("<I", d, 0, pid); struct.pack_into("<H", d, 8, species); return bytes(d)


class Clock:
    def __init__(self): self.t = 100.0
    def __call__(self): return self.t


class DuplicateNames(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.clock = Clock()
        self.r = R.Relay(clock=self.clock, backup_dir=os.path.join(self.tmp, "trade_backups"), box_root=os.path.join(self.tmp, "box"))

    def test_dedupe_name(self):
        self.assertEqual(CS.dedupe_name("Connor", ["Bro"]), "Connor")
        self.assertEqual(CS.dedupe_name("Connor", ["connor"]), "Connor (2)")
        self.assertEqual(CS.dedupe_name("Connor", ["Connor", "Connor (2)"]), "Connor (3)")
        self.assertLessEqual(len(CS.dedupe_name("A" * 16, ["A" * 16]).encode()), 16)

    def test_second_player_renamed_and_warned(self):
        hello(self.r, C, "Connor", role=1)
        hello(self.r, A, "Connor")
        out = hello(self.r, B, "Connor")
        names = {s: m["name"] for s, m in self.r.rooms[ROOM].items()}
        self.assertEqual(names, {0: "Connor", 1: "Connor (2)"})
        w = [j for j in jsons(out) if j["op"] == "warning"]
        self.assertEqual(len(w), 1); self.assertIn("same name", w[0]["text"].replace("picked the name", "same name"))
        ro = self.r.roster(ROOM); self.assertTrue(ro["duplicate_names"]); self.assertTrue(ro["players"][1]["renamed"])

    def test_rehello_keeps_name(self):
        hello(self.r, A, "Connor"); hello(self.r, B, "Connor"); hello(self.r, B, "Connor")
        self.assertEqual(self.r.rooms[ROOM][1]["name"], "Connor (2)")

    def test_resolve_me_by_host_ip_when_names_collide(self):
        hello(self.r, A, "Connor"); hello(self.r, B, "Connor"); hello(self.r, C, "Connor", role=1)
        c = self.r.companions[ROOM][C]
        self.assertEqual(self.r._resolve_me(ROOM, c, {}, C), 0)   # same IP as slot 0
        self.assertIsNone(self.r._resolve_me(ROOM, c, {}, ("9.9.9.9", 1)))  # ambiguous -> never guess
        self.assertEqual(self.r._resolve_me(ROOM, c, {"me": 1}, C), 1)  # explicit slot wins

    def test_warp_and_gift_to_self_rejected(self):
        hello(self.r, A, "Connor"); hello(self.r, B, "Bro"); hello(self.r, C, "Connor", role=1)
        self.r.handle(R.pack(R.STATE, 0, ROOM, R.STATE_B.pack(1, 400, 0, 0, 1.0, 0.0, 2.0, 0.0)), A)
        e = jsons(comp(self.r, {"op": "warp", "to": 0}))
        self.assertIn("your own player", e[0]["text"])
        e = jsons(comp(self.r, {"op": "gift", "to": 0, "kind": "money", "amount": 5}))
        self.assertIn("your own player", e[0]["text"])

    def test_companion_resolver(self):
        f = L.resolve_me_brother
        self.assertEqual(f({0: "Connor", 1: "Bro"}, "connor")[:2], (0, 1))
        me, b, w = f({0: "Connor", 1: "Connor (2)"}, "Connor")
        self.assertEqual(me, 0); self.assertEqual(b, 1); self.assertIsNotNone(w)
        me, b, w = f({0: "Connor", 1: "Connor"}, "Connor")  # old relay: true collision -> refuse
        self.assertIsNone(me); self.assertIsNone(b); self.assertIn("same name", w)
        me, b, w = f({0: "Connor", 1: "Connor"}, "Connor", pick=1)
        self.assertEqual(b, 1)
        me, b, w = f({0: "Con", 1: "Bro"}, "Connor")
        self.assertIsNone(me); self.assertIsNone(b); self.assertIn("doesn't match", w)
        me, b, w = f({0: "Con", 1: "Bro"}, "Connor", pick=1); self.assertEqual(b, 1)
        for names in ({0: "Connor"}, {0: "Connor", 1: "Bro"}, {0: "Connor", 1: "Connor"}):
            for pick in (None, 0, 1):
                me, b, _ = f(names, "Connor", pick)
                self.assertTrue(b is None or b != me)


class Balloons(unittest.TestCase):
    def test_mapping_mirrors_rust(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "..", "plugin", "src", "balloon.rs")).read()
        consts = {k: int(v) for k, v in re.findall(r"pub const (T_\w+): i32 = (\d+);", src)}
        rust = {int(c): consts[t] for c, t in re.findall(r"(\d+) => (T_\w+),", src)}
        self.assertEqual(rust, CS.BALLOON_OF_CODE)
        self.assertTrue(all(0 <= t <= 13 for t in rust.values()))

    def test_every_emote_has_balloon(self):
        codes = [v[0] for v in CS.EMOTES.values()]
        self.assertEqual(len(codes), len(set(codes)))
        for k in CS.EMOTES:
            self.assertIsNotNone(CS.balloon_for(k), k)
        self.assertEqual(CS.balloon_for("heart")[1], "heart"); self.assertEqual(CS.balloon_for("shiny")[1], "sparkle")
        self.assertEqual(CS.balloon_for("follow")[1], "exclamation x2"); self.assertEqual(CS.balloon_for("battle")[1], "battle")

    def test_emote_packet_carries_code(self):
        r = R.Relay(backup_dir=tempfile.mkdtemp())
        hello(r, A, "Connor"); hello(r, B, "Bro"); hello(r, C, "Connor", role=1)
        out = comp(r, {"op": "emote", "emote": "battle"})
        pk = [R.unpack(p) for p, a in out if a == B]
        self.assertEqual(pk[0][0], R.EMOTE); self.assertEqual(R.EMOTE_B.unpack(pk[0][3]), (0, 16))
        self.assertEqual(jsons(out)[-1]["balloon"], "battle")


class Follower(unittest.TestCase):
    def test_follower_of(self):
        p = R.parse_party(R.build_party([{"species": 393, "level": 9, "pid": 1}, {"species": 25, "level": 5, "shiny": True, "pid": 2}], follow=1))
        self.assertEqual(CS.follower_of(p), {"idx": 1, "species": 25, "form": 0, "shiny": True, "level": 5})
        self.assertIsNone(CS.follower_of(p, {"flags": CS.SF_NO_FOLLOWER}))
        self.assertIsNone(CS.follower_of(R.parse_party(R.build_party([{"species": 393, "pid": 1}], follow=0xFF))))
        self.assertIsNone(CS.follower_of(R.parse_party(R.build_party([{"species": 393, "pid": 1, "egg": True}], follow=0))))

    def test_roster_includes_follower(self):
        r = R.Relay(backup_dir=tempfile.mkdtemp())
        hello(r, A, "Connor"); hello(r, B, "Bro")
        r.handle(R.pack(R.PARTY, 1, ROOM, R.build_party([{"species": 390, "level": 12, "pid": 7}], follow=0)), B)
        pl = r.roster(ROOM)["players"]
        self.assertIsNone(pl[0]["follower"]); self.assertEqual(pl[1]["follower"]["species"], 390)


class PvP(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.clock = Clock()
        self.r = R.Relay(clock=self.clock, backup_dir=os.path.join(self.tmp, "trade_backups"), box_root=os.path.join(self.tmp, "box"))
        hello(self.r, A, "Connor"); hello(self.r, B, "Bro"); hello(self.r, C, "Connor", role=1)

    def team(self, rid, mons, status=0):
        out = []
        for i, (sp, pid) in enumerate(mons):
            body = R.TEAM_DATA_H.pack(rid, i, status, len(mons), sp, pid) + pkm(pid, sp)
            out += self.r.handle(R.pack(R.TEAM_DATA, 1, ROOM, body), B)
        return out

    def test_full_flow_saves_exact_pb8(self):
        out = comp(self.r, {"op": "pvp_challenge"})
        req = [R.unpack(p) for p, a in out if a == B]
        self.assertEqual(req[0][0], R.TEAM_REQ); rid = R.TEAM_REQ_B.unpack(req[0][3])[0]
        ev = jsons(self.team(rid, [(387, 11), (25, 22), (448, 33)]))
        done = [e for e in ev if e["op"] == "pvp_team"][0]
        self.assertTrue(done["ok"]); self.assertEqual([m["species"] for m in done["mons"]], [387, 25, 448])
        for m in done["mons"]:
            self.assertEqual(open(m["file"], "rb").read(), pkm(m["pid"], m["species"]))
        self.assertEqual(self.r.pvp, {})

    def test_cannot_challenge_self(self):
        e = jsons(comp(self.r, {"op": "pvp_challenge", "to": 0}))
        self.assertIn("yourself", e[0]["text"])

    def test_not_ready_and_mismatch(self):
        rid = R.TEAM_REQ_B.unpack([R.unpack(p) for p, a in comp(self.r, {"op": "pvp_challenge"}) if a == B][0][3])[0]
        body = R.TEAM_DATA_H.pack(rid, 0xFF, 1, 0, 0, 0) + bytes(344)
        ev = jsons(self.r.handle(R.pack(R.TEAM_DATA, 1, ROOM, body), B))
        self.assertFalse(ev[0]["ok"]); self.assertIn("not ready", ev[0]["text"])
        rid = R.TEAM_REQ_B.unpack([R.unpack(p) for p, a in comp(self.r, {"op": "pvp_challenge"}) if a == B][0][3])[0]
        body = R.TEAM_DATA_H.pack(rid, 0, 0, 2, 387, 99) + pkm(5, 387)  # pid mismatch -> slot skipped
        self.r.handle(R.pack(R.TEAM_DATA, 1, ROOM, body), B)
        ev = jsons(self.r.handle(R.pack(R.TEAM_DATA, 1, ROOM, R.TEAM_DATA_H.pack(rid, 1, 0, 2, 25, 6) + pkm(6, 25)), B))
        done = [e for e in ev if e["op"] == "pvp_team"][0]
        self.assertEqual([m["species"] for m in done["mons"]], [25])

    def test_spoofed_sender_ignored_and_retry_timeout(self):
        rid = R.TEAM_REQ_B.unpack([R.unpack(p) for p, a in comp(self.r, {"op": "pvp_challenge"}) if a == B][0][3])[0]
        body = R.TEAM_DATA_H.pack(rid, 0, 0, 1, 387, 1) + pkm(1, 387)
        self.assertEqual(self.r.handle(R.pack(R.TEAM_DATA, 0, ROOM, body), A), [])  # challenger can't answer for brother
        self.clock.t += 2.5
        self.assertTrue(any(a == B and R.unpack(p)[0] == R.TEAM_REQ for p, a in self.r.sweep()))
        self.clock.t += 20
        ev = jsons(self.r.sweep()); self.assertFalse([e for e in ev if e["op"] == "pvp_team"][0]["ok"])

    def test_brother_leaves(self):
        comp(self.r, {"op": "pvp_challenge"})
        self.r.handle(R.pack(R.BYE, 1, ROOM), B)
        ev = jsons(self.r.sweep()); self.assertIn("disconnected", [e for e in ev if e["op"] == "pvp_team"][0]["text"])


class PluginSourceChecks(unittest.TestCase):
    """Static guards on the Rust side (the plugin can't run on the host)."""
    def setUp(self):
        d = os.path.join(os.path.dirname(__file__), "..", "..", "plugin", "src")
        self.src = {f: open(os.path.join(d, f)).read() for f in os.listdir(d) if f.endswith(".rs")}

    def test_version_and_rvas(self):
        self.assertIn('v0.5.0 loading', self.src["lib.rs"])
        g = self.src["game.rs"]
        self.assertIn("FC_SET_BALLOON: usize = 0x1E66A90", g); self.assertIn("FC_DELETE_BALLOON: usize = 0x1E66B50", g)

    def test_toggles_and_no_threads(self):
        n = self.src["net.rs"]
        for k in ("balloons", "follower", "pvp"): self.assertIn(f'on("{k}")', n)
        for f, s in self.src.items():
            self.assertNotIn("thread::spawn", s, f); self.assertNotIn("pthread_create", s, f)

    def test_balloon_dropped_before_clone_destroy(self):
        r = self.src["remote.rs"]
        i = r.index("unsafe fn despawn("); body = r[i:i + 400]
        self.assertLess(body.index("drop_balloon(slot)"), body.index("game::destroy"))
        lib = self.src["lib.rs"]
        self.assertLess(lib.index("remote::forget_balloons();\n    remote::despawn_all(\"scene change\")") if "scene change" in lib else 0, len(lib))


if __name__ == "__main__":
    unittest.main()
