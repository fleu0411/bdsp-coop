import socket, struct, threading, time, unittest, sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import relay_server as R

def hello(room, name, avatar=0, sex=0):
    return R.pack(R.HELLO, 0xFF, room, R.HELLO_B.pack(name.encode(), avatar, sex))

def state(room, slot, seq, zone, x, y, z, yaw, anim=0, flags=0):
    return R.pack(R.STATE, slot, room, R.STATE_B.pack(seq, zone, anim, flags, x, y, z, yaw))

class Clock:
    t = 0.0
    def __call__(self): return self.t

class RelayUnit(unittest.TestCase):
    def setUp(self):
        self.clk = Clock(); self.r = R.Relay(timeout=10, clock=self.clk)
        self.A, self.B = ("1.1.1.1", 1), ("2.2.2.2", 2)

    def join(self, addr, name):
        out = self.r.handle(hello("CONN-01", name), addr)
        t, slot, room, body = R.unpack(out[0][0])
        self.assertEqual(t, R.WELCOME); return slot

    def test_join_slots_and_forward_across_zones(self):
        a = self.join(self.A, "Connor"); b = self.join(self.B, "Bro")
        self.assertEqual((a, b), (0, 1))
        # Connor walks in Twinleaf (zone 411 example) then moves to Route 201
        for i, (zone, x) in enumerate([(411, 10.0), (411, 10.5), (412, 0.0)]):
            out = self.r.handle(state("CONN-01", a, i, zone, x, 0.0, 5.0, 90.0, flags=1), self.A)
            self.assertEqual(len(out), 1); self.assertEqual(out[0][1], self.B)
            t, slot, room, body = R.unpack(out[0][0])
            seq, z, anim, flags, x2, y, zz, yaw = R.STATE_B.unpack(body)
            self.assertEqual((t, slot, z, flags), (R.STATE, a, zone, 1)); self.assertAlmostEqual(x2, x)

    def test_late_joiner_gets_snapshot(self):
        a = self.join(self.A, "Connor")
        self.r.handle(state("CONN-01", a, 1, 412, 3, 0, 4, 0), self.A)
        out = self.r.handle(hello("CONN-01", "Bro"), self.B)
        self.assertEqual(len(out), 2); self.assertEqual(R.unpack(out[1][0])[0], R.STATE)

    def test_rooms_isolated_and_spoof_rejected(self):
        a = self.join(self.A, "Connor")
        self.r.handle(hello("OTHER-1", "X"), self.B)
        self.assertEqual(self.r.handle(state("CONN-01", a, 1, 1, 0, 0, 0, 0), self.A), [])
        self.assertEqual(self.r.handle(state("CONN-01", a, 1, 1, 0, 0, 0, 0), self.B), [])

    def test_heartbeat_timeout_and_bye(self):
        a = self.join(self.A, "Connor"); b = self.join(self.B, "Bro")
        self.clk.t = 5; self.r.handle(R.pack(R.PING, b, "CONN-01"), self.B)
        self.clk.t = 11; out = self.r.sweep()
        self.assertEqual([R.unpack(p)[0] for p, _ in out], [R.PEER_LEFT]); self.assertEqual(out[0][1], self.B)
        out = self.r.handle(R.pack(R.BYE, b, "CONN-01"), self.B)
        self.assertNotIn("CONN-01", self.r.rooms)

    def test_room_full(self):
        for i in range(R.MAX_PER_ROOM): self.join(("h", i), f"p{i}")
        out = self.r.handle(hello("CONN-01", "late"), ("h", 99))
        self.assertEqual(R.unpack(out[0][0])[0], R.FULL)

class RelayIntegration(unittest.TestCase):
    def test_two_real_udp_clients(self):
        port = 27999
        threading.Thread(target=R.serve, args=("127.0.0.1", port), daemon=True).start(); time.sleep(0.3)
        socks = [socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(2)]
        for s in socks: s.settimeout(2)
        slots = []
        for s, n in zip(socks, ["Connor", "Bro"]):
            s.sendto(hello("CONN-01", n), ("127.0.0.1", port))
            slots.append(R.unpack(s.recv(512))[1])
        for i in range(20):
            socks[0].sendto(state("CONN-01", slots[0], i, 412, i * 0.25, 0, 1, 45), ("127.0.0.1", port))
            t, slot, room, body = R.unpack(socks[1].recv(512))
            self.assertEqual((t, slot), (R.STATE, slots[0]))
            self.assertAlmostEqual(R.STATE_B.unpack(body)[4], i * 0.25)

if __name__ == "__main__":
    unittest.main()
