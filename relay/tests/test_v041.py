"""v0.4.1: relay keeps ping-only players for 45 s (battles/menus), still drops silent ones, BYE and rejoin still work."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import relay_server as R
from test_relay import hello, state, Clock


class Timeout45(unittest.TestCase):
    def setUp(self):
        self.clk = Clock(); self.r = R.Relay(clock=self.clk)  # default timeout
        self.A, self.B = ("1.1.1.1", 1), ("2.2.2.2", 2)

    def join(self, addr, name):
        out = self.r.handle(hello("CONN-01", name), addr)
        t, slot, room, body = R.unpack(out[0][0]); self.assertEqual(t, R.WELCOME); return slot

    def test_default_timeout_is_45(self):
        self.assertEqual(R.TIMEOUT, 45.0); self.assertEqual(self.r.timeout, 45.0)

    def test_ping_only_player_survives_a_long_battle(self):
        a = self.join(self.A, "Connor"); b = self.join(self.B, "Bro")
        self.r.handle(state("CONN-01", a, 1, 411, 1, 0, 1, 0), self.A)
        # Bro sits in a battle for 3 minutes: only PING every 3 s, no STATE
        for i in range(1, 61):
            self.clk.t = i * 3.0
            out = self.r.handle(R.pack(R.PING, b, "CONN-01"), self.B)
            self.assertEqual(R.unpack(out[0][0])[0], R.PING)
            self.r.handle(R.pack(R.PING, a, "CONN-01"), self.A)
            self.assertEqual(self.r.sweep(), [])
        self.assertEqual(len(self.r.rooms["CONN-01"]), 2)

    def test_silent_player_still_dropped_after_45s(self):
        a = self.join(self.A, "Connor"); b = self.join(self.B, "Bro")
        self.clk.t = 40; self.r.handle(R.pack(R.PING, a, "CONN-01"), self.A)
        self.assertEqual(self.r.sweep(), [])               # 40 s: Bro still counted as connected
        self.clk.t = 46; self.r.handle(R.pack(R.PING, a, "CONN-01"), self.A)
        out = self.r.sweep()
        self.assertEqual([R.unpack(p)[0] for p, _ in out], [R.PEER_LEFT]); self.assertEqual(out[0][1], self.A)
        self.assertEqual(list(self.r.rooms["CONN-01"]), [a])

    def test_bye_and_explicit_rejoin(self):
        a = self.join(self.A, "Connor"); b = self.join(self.B, "Bro")
        out = self.r.handle(R.pack(R.BYE, b, "CONN-01"), self.B)
        self.assertEqual(R.unpack(out[0][0])[0], R.PEER_LEFT)
        self.assertEqual(list(self.r.rooms["CONN-01"]), [a])
        self.assertEqual(self.join(self.B, "Bro"), b)       # same slot again
        # a client that timed out locally (50 s of silence) just re-HELLOs from the same address: same slot, no duplicate
        self.clk.t = 20
        self.assertEqual(self.join(self.B, "Bro"), b); self.assertEqual(len(self.r.rooms["CONN-01"]), 2)

    def test_stale_state_snapshot_is_replayed_to_rejoiner(self):
        a = self.join(self.A, "Connor")
        self.r.handle(state("CONN-01", a, 1, 412, 3, 0, 4, 0), self.A)
        out = self.r.handle(hello("CONN-01", "Bro"), self.B)
        self.assertEqual([R.unpack(p)[0] for p, _ in out], [R.WELCOME, R.STATE])

    def test_state_forwarded_immediately_no_buffering(self):
        a = self.join(self.A, "Connor"); b = self.join(self.B, "Bro")
        for i in range(5):  # every STATE is forwarded in the same handle() call, one per packet
            out = self.r.handle(state("CONN-01", a, i, 411, float(i), 0, 0, 0), self.A)
            self.assertEqual([(R.unpack(p)[0], ad) for p, ad in out], [(R.STATE, self.B)])


if __name__ == "__main__":
    unittest.main()
