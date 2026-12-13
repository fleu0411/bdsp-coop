import json, os, socket, struct, sys, tempfile, time, unittest
HERE = os.path.dirname(__file__)
sys.path[:0] = [os.path.join(HERE, ".."), os.path.join(HERE, "..", "..", "helper")]
import relay_server as R
import coop_logic as L

ROOM = "CONN-01"
def hello(name, role=0): return R.pack(R.HELLO, 0xFF, ROOM, R.HELLO_B.pack(name.encode(), 0, 0) + bytes([role]))
def mon(sp, lv=10, pid=1, shiny=False, fainted=False, egg=False, hp=None, item=0):
    return {"species": sp, "form": 0, "level": lv, "shiny": shiny, "fainted": fainted, "egg": egg, "item": item,
            "hp": 0 if fainted else (hp if hp is not None else 30), "maxhp": 30, "pid": pid}
def status(zone=0, money=3000, badges=0, pos=(1.0, 0.0, 2.0)): return R.STATUS_B.pack(money, badges, 0, 0, 1, zone, *pos)
def state(slot, zone, pos): return R.pack(R.STATE, slot, ROOM, R.STATE_B.pack(1, zone, 0, 0, *pos, 90.0))
def by_type(out, t): return [(R.unpack(p), a) for p, a in out if R.unpack(p)[0] == t]
def jsons(out): return [json.loads(R.unpack(p)[3]) for p, a in out if R.unpack(p)[0] == R.JSON]
def pkm(pid, fill): return struct.pack("<I", pid) + bytes([fill]) * (R.PKM_SIZE - 4)

class Clock:
    t = 0.0
    def __call__(self): return self.t

class Base(unittest.TestCase):
    def setUp(self):
        self.clk = Clock(); self.tmp = tempfile.mkdtemp()
        self.r = R.Relay(timeout=10, clock=self.clk, backup_dir=os.path.join(self.tmp, "bk"))
        self.A, self.B, self.C = ("1.1.1.1", 1), ("2.2.2.2", 2), ("3.3.3.3", 3)
        self.a = R.unpack(self.r.handle(hello("Connor"), self.A)[0][0])[3][0]
        self.b = R.unpack(self.r.handle(hello("Bro"), self.B)[0][0])[3][0]
        out = self.r.handle(hello("Connor", role=1), self.C)
        self.c = R.unpack(out[0][0])[3][0]
    def party(self, slot, addr, mons):
        return self.r.handle(R.pack(R.PARTY, slot, ROOM, R.build_party(mons)), addr)
    def cmd(self, obj, addr=None):
        return self.r.handle(R.pack_json(self.c, ROOM, obj), addr or self.C)

class ProtocolV2(Base):
    def test_hello_slots_and_companion(self):
        self.assertEqual((self.a, self.b), (0, 1)); self.assertGreaterEqual(self.c, R.COMPANION_BASE)
        self.assertEqual(R.unpack(R.pack(R.PING, 0, ROOM))[0], R.PING)
        old = R.HDR.pack(R.MAGIC, 1, R.PING, 0, ROOM.encode().ljust(8, b"\0"))  # v1 still accepted
        self.assertIsNotNone(R.unpack(old))

    def test_state_forwarded_to_peer_and_companion(self):
        out = self.r.handle(state(self.a, 411, (1, 2, 3)), self.A)
        self.assertEqual(sorted(a for _, a in out), sorted([self.B, self.C]))

    def test_party_status_sync_and_late_companion_snapshot(self):
        out = self.party(self.a, self.A, [mon(393, 12, pid=7, item=4), None, None, None, None, None])
        self.assertEqual([a for _, a in out], [self.C])
        p = R.parse_party(R.unpack(out[0][0])[3])
        self.assertEqual((p["count"], p["mons"][0]["species"], p["mons"][0]["item"], p["mons"][1]), (1, 393, 4, None))
        out = self.r.handle(R.pack(R.STATUS, self.a, ROOM, status(zone=411, money=1234, badges=2)), self.A)
        s = R.parse_status(R.unpack(out[0][0])[3]); self.assertEqual((s["money"], s["badges"], s["zone"]), (1234, 2, 411))
        late = self.r.handle(hello("Viewer", role=1), ("9.9.9.9", 9))
        types = [R.unpack(p)[0] for p, _ in late]
        self.assertIn(R.PARTY, types); self.assertIn(R.STATUS, types); self.assertEqual(jsons(late)[0]["op"], "roster")

    def test_gift_send_validate_and_ack(self):
        out = self.cmd({"op": "gift", "to": self.b, "kind": "item", "item": 50, "amount": 3})
        g = by_type(out, R.GIFT); self.assertEqual(len(g), 1); self.assertEqual(g[0][1], self.B)
        (t, slot, room, body), _ = g[0]; self.assertEqual(slot, R.RELAY_SLOT)
        gid, kind, target, item, amount = R.GIFT_B.unpack(body); self.assertEqual((kind, item, amount), (1, 50, 3))
        self.assertEqual(jsons(out)[0]["op"], "gift_sent")
        ack = self.r.handle(R.pack(R.GIFT_ACK, self.b, ROOM, R.GIFT_ACK_B.pack(gid, 0, 1, 50, 3)), self.B)
        self.assertEqual(jsons(ack)[0]["op"], "gift_ack"); self.assertEqual(jsons(ack)[0]["status"], 0)
        for bad in ({"op": "gift", "to": self.b, "kind": "money", "amount": 0}, {"op": "gift", "to": self.b, "kind": "item", "item": 5000, "amount": 1},
                    {"op": "gift", "to": 3, "kind": "money", "amount": 5}):
            out = self.cmd(bad); self.assertEqual(by_type(out, R.GIFT), []); self.assertEqual(jsons(out)[0]["op"], "error")

    def test_warp_command(self):
        self.r.handle(state(self.b, 412, (5.0, 1.0, 9.0)), self.B)
        out = self.cmd({"op": "warp", "to": self.b})
        w = by_type(out, R.WARP); self.assertEqual(w[0][1], self.A)
        rid, zone, x, y, z = R.WARP_B.unpack(w[0][0][3]); self.assertEqual((zone, x, z), (412, 5.0, 9.0))
        ack = self.r.handle(R.pack(R.WARP_ACK, self.a, ROOM, R.WARP_ACK_B.pack(rid, 5)), self.A)
        self.assertEqual(jsons(ack)[0]["status_text"], R.STATUS_TEXT[5])

    def test_spoofed_commands_rejected(self):
        self.assertEqual(self.r.handle(R.pack_json(self.c, ROOM, {"op": "gift"}), self.A), [])
        self.assertEqual(self.r.handle(R.pack(R.GIFT, R.RELAY_SLOT, ROOM, b"\0" * 12), self.A), [])

class Trading(Base):
    def setUp(self):
        super().setUp()
        self.party(self.a, self.A, [mon(393, 15, pid=0xA1), mon(396, 9, pid=0xA2)] + [None] * 4)
        self.party(self.b, self.B, [mon(387, 14, pid=0xB1, shiny=True, item=4)] + [None] * 5)
        self.cb = ("4.4.4.4", 4); self.cbs = R.unpack(self.r.handle(hello("Bro", role=1), self.cb)[0][0])[3][0]
    def bro(self, obj): return self.r.handle(R.pack_json(self.cbs, ROOM, obj), self.cb)
    def lock_both(self):
        self.cmd({"op": "trade_offer", "idx": 1}); self.bro({"op": "trade_offer", "idx": 0})
        self.cmd({"op": "trade_confirm"}); out = self.bro({"op": "trade_confirm"})
        reqs = by_type(out, R.TRADE_REQ); self.assertEqual(sorted(a for _, a in reqs), sorted([self.A, self.B]))
        return R.TRADE_REQ_B.unpack(reqs[0][0][3])[0]
    def data(self, slot, addr, tid, idx, sp, pid, fill):
        return self.r.handle(R.pack(R.TRADE_DATA, slot, ROOM, R.TRADE_DATA_H.pack(tid, idx, 0, sp, pid) + pkm(pid, fill)), addr)
    def ack(self, slot, addr, tid, idx, st, pid):
        return self.r.handle(R.pack(R.TRADE_ACK, slot, ROOM, R.TRADE_ACK_B.pack(tid, idx, st, pid)), addr)

    def test_atomic_trade_handshake_with_backup(self):
        tid = self.lock_both()
        self.assertEqual(by_type(self.data(self.a, self.A, tid, 1, 396, 0xA2, 0x11), R.TRADE_COMMIT), [])
        out = self.data(self.b, self.B, tid, 0, 387, 0xB1, 0x22)
        commits = {a: R.unpack(p)[3] for p, a in out if R.unpack(p)[0] == R.TRADE_COMMIT}
        self.assertEqual(set(commits), {self.A, self.B})
        tA, idxA, expA = R.TRADE_COMMIT_H.unpack_from(commits[self.A])
        self.assertEqual((idxA, expA), (1, 0xA2)); self.assertEqual(commits[self.A][12:], pkm(0xB1, 0x22))
        self.assertEqual(commits[self.B][12:], pkm(0xA2, 0x11))
        files = os.listdir(os.path.join(self.tmp, "bk")); self.assertEqual(len([f for f in files if f.endswith(".pb8")]), 2)
        self.ack(self.a, self.A, tid, 1, 0, 0xB1)
        out = self.ack(self.b, self.B, tid, 0, 0, 0xA2)
        ops = [j["op"] for j in jsons(out)]; self.assertIn("trade_done", ops)
        self.assertEqual(self.r.trades[ROOM]["phase"], "done")

    def test_rollback_on_disconnect_mid_trade(self):
        tid = self.lock_both()
        self.data(self.a, self.A, tid, 1, 396, 0xA2, 0x11); self.data(self.b, self.B, tid, 0, 387, 0xB1, 0x22)
        self.ack(self.a, self.A, tid, 1, 0, 0xB1)          # Connor received Turtwig's partner...
        out = self.r.handle(R.pack(R.BYE, self.b, ROOM), self.B)   # ...brother vanishes before acking
        back = [(R.unpack(p)[3], a) for p, a in out if R.unpack(p)[0] == R.TRADE_COMMIT]
        self.assertEqual(len(back), 1); self.assertEqual(back[0][1], self.A)
        tid2, idx, exp = R.TRADE_COMMIT_H.unpack_from(back[0][0])
        self.assertEqual((idx, exp), (1, 0xB1)); self.assertEqual(back[0][0][12:], pkm(0xA2, 0x11))  # original restored
        self.ack(self.a, self.A, tid, 1, 0, 0xA2)
        self.r.sweep(); self.assertEqual(self.r.trades[ROOM]["phase"], "rolled_back")

    def test_collect_mismatch_aborts_without_changes(self):
        tid = self.lock_both()
        out = self.data(self.a, self.A, tid, 1, 396, 0xDEAD, 0x11)
        self.assertEqual(by_type(out, R.TRADE_COMMIT), []); self.assertEqual(self.r.trades[ROOM]["phase"], "failed")

    def test_commit_retry_and_timeout_rollback(self):
        tid = self.lock_both()
        self.data(self.a, self.A, tid, 1, 396, 0xA2, 0x11); self.data(self.b, self.B, tid, 0, 387, 0xB1, 0x22)
        self.ack(self.b, self.B, tid, 0, 4, 0xA2)  # retransmit case: already applied counts as ack
        self.clk.t += 3; self.r.handle(R.pack(R.PING, self.a, ROOM), self.A); self.r.handle(R.pack(R.PING, self.b, ROOM), self.B)
        out = self.r.sweep(); self.assertEqual([a for _, a in by_type(out, R.TRADE_COMMIT)], [self.A])
        self.clk.t += 9; [self.r.handle(R.pack(R.PING, s, ROOM), a) for s, a in ((self.a, self.A), (self.b, self.B))]
        self.clk.t += 9; [self.r.handle(R.pack(R.PING, s, ROOM), a) for s, a in ((self.a, self.A), (self.b, self.B))]
        out = self.r.sweep()
        back = by_type(out, R.TRADE_COMMIT); self.assertEqual(back[0][1], self.B)
        self.assertEqual(back[0][0][3][12:], pkm(0xB1, 0x22))

    def test_offer_validation(self):
        self.assertEqual(jsons(self.cmd({"op": "trade_offer", "idx": 4}))[0]["op"], "error")
        self.cmd({"op": "trade_offer", "idx": 0})
        self.assertEqual(jsons(self.cmd({"op": "trade_confirm"}))[0]["op"], "error")  # brother hasn't offered

class LogicTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.d = L.Dashboard(os.path.join(self.tmp, "soul.json"))
        self.d.process(R.JSON, R.RELAY_SLOT, json.dumps({"op": "roster", "players": [{"slot": 0, "name": "Connor"}, {"slot": 1, "name": "Bro"}]}).encode())
    def feedp(self, slot, mons): return self.d.process(R.PARTY, slot, R.build_party(mons))
    def st(self, slot, zone, badges=0): return self.d.process(R.STATUS, slot, status(zone=zone, badges=badges))

    def test_catch_shiny_faint_badge_zone(self):
        self.st(0, 411); self.feedp(0, [mon(393, pid=1)])
        evs = self.feedp(0, [mon(393, pid=1), mon(399, 3, pid=2, shiny=True)])
        self.assertEqual(evs[0]["type"], "catch"); self.assertIn("SHINY Bidoof", evs[0]["text"])
        evs = self.feedp(0, [mon(393, pid=1, fainted=True), mon(399, 3, pid=2, shiny=True)])
        self.assertEqual(evs[0]["type"], "faint")
        self.assertEqual(self.st(0, 411, badges=1)[0]["type"], "badge")
        self.assertIn("entered", self.st(0, 412, badges=1)[0]["text"])
        self.assertTrue(any("fainted" in f for f in self.d.feed))

    def test_soul_link_auto_pair_persist_and_faint_alert(self):
        z = 412
        self.st(0, z); self.st(1, z); self.feedp(0, [mon(390, pid=1)]); self.feedp(1, [mon(387, pid=9)])
        self.feedp(0, [mon(390, pid=1), mon(396, pid=2)])
        evs = self.feedp(1, [mon(387, pid=9), mon(403, pid=10)])
        self.assertTrue(any(e["type"] == "soul_pair" for e in evs))
        self.assertEqual(L.SoulLink(os.path.join(self.tmp, "soul.json")).linked(0, 2)[:2], [1, 10])  # persisted
        evs = self.feedp(1, [mon(387, pid=9), mon(403, pid=10, fainted=True)])
        alert = [e for e in evs if e["type"] == "soul_faint"]; self.assertEqual(len(alert), 1)
        self.assertIn("Starly", alert[0]["text"])
        self.d.soul.unpair(0, 2); self.assertIsNone(self.d.soul.linked(1, 10))
        self.d.soul.pair([0, 1, 390], [1, 9, 387]); self.assertEqual(self.d.soul.linked(1, 9)[1], 1)

    def test_names(self):
        self.assertEqual(L.species_name(493), "Arceus"); self.assertEqual(L.zone_name(0), "Jubilife City")
        self.assertTrue(L.zone_name(5).endswith("(inside)"))

class RealUdpCompanion(unittest.TestCase):
    def test_companion_client_over_loopback(self):
        srv = R.RelayThread(host="127.0.0.1", port=0, backup_dir=tempfile.mkdtemp()); srv.port = srv.sock.getsockname()[1]; srv.start()
        game = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); game.settimeout(1)
        try:
            game.sendto(hello("Connor"), ("127.0.0.1", srv.port)); slot = R.unpack(game.recvfrom(512)[0])[3][0]
            cli = L.CompanionClient("127.0.0.1", srv.port, ROOM, "Connor").start()
            for _ in range(40):
                if cli.slot is not None: break
                time.sleep(0.05)
            self.assertIsNotNone(cli.slot)
            game.sendto(R.pack(R.PARTY, slot, ROOM, R.build_party([mon(25, 50, pid=3, shiny=True)])), ("127.0.0.1", srv.port))
            d = L.Dashboard(os.path.join(tempfile.mkdtemp(), "s.json")); got = False
            for _ in range(40):
                for t, s, b in cli.drain(): d.process(t, s, b)
                if d.live.party.get(slot): got = True; break
                time.sleep(0.05)
            self.assertTrue(got); self.assertEqual(d.live.party[slot]["mons"][0]["species"], 25)
            cli.stop()
        finally:
            game.close(); srv.stop()

if __name__ == "__main__":
    unittest.main()
