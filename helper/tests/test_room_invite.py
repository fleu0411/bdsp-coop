import os, sys, unittest
HERE = os.path.dirname(__file__)
sys.path[:0] = [os.path.join(HERE, ".."), os.path.join(HERE, "..", "..", "relay")]
import room_invite as RI
import bdsp_coop_setup as S
import relay_server as R


def hello(room, name="Bro"): return R.pack(R.HELLO, 0xFF, room, R.HELLO_B.pack(name.encode(), 0, 0))


class RoomInvite(unittest.TestCase):
    def test_roundtrip_and_wrong_password(self):
        code = RI.encode("203.0.113.9", 27015, "secret")
        self.assertRegex(code, r"^POKE(-[0-9A-Z]{4}){4}$")
        self.assertEqual(RI.decode(code, "secret"), ("203.0.113.9", 27015))
        self.assertEqual(RI.decode(code.lower().replace("-", " "), "secret"), ("203.0.113.9", 27015))
        for bad in ("wrong", ""):
            with self.assertRaises(ValueError) as e: RI.decode(code, bad)
            self.assertEqual(str(e.exception), RI.ERROR)
        with self.assertRaises(ValueError): RI.decode("POKE-1234", "secret")

    def test_blank_password_still_works(self):
        self.assertEqual(RI.decode(RI.encode("10.0.0.2", 27016), ""), ("10.0.0.2", 27016))
        self.assertEqual(RI.room_for(""), "CONN-01")

    def test_room_for_is_short_and_password_bound(self):
        r = RI.room_for("secret"); self.assertLessEqual(len(r), 8); self.assertEqual(r, RI.room_for("secret")); self.assertNotEqual(r, RI.room_for("Secret"))

    def test_paste_and_raw_fallback(self):
        code = RI.encode("198.51.100.4", 27015, "pw1")
        txt = RI.invite_text(code, "pw1")
        self.assertEqual(RI.resolve_join(txt, ""), ("198.51.100.4", 27015, RI.room_for("pw1")))
        self.assertEqual(RI.resolve_join(code, "pw1"), ("198.51.100.4", 27015, RI.room_for("pw1")))
        self.assertEqual(RI.resolve_join("192.168.1.5:27020", "pw1"), ("192.168.1.5", 27020, RI.room_for("pw1")))
        self.assertEqual(RI.resolve_join("192.168.1.5", ""), ("192.168.1.5", 27015, "CONN-01"))
        with self.assertRaises(ValueError): RI.resolve_join("hello", "x")
        with self.assertRaises(ValueError): RI.resolve_join(code, "nope")

    def test_public_ip_fetch(self):
        self.assertEqual(RI.public_ip(fetch=lambda u: "8.8.4.4"), "8.8.4.4")
        self.assertIsNone(RI.public_ip(fetch=lambda u: "not an ip"))

    def test_resolve_connection(self):
        self.assertEqual(S.resolve_connection("host", "", "pw", "27015", "Connor"), ("127.0.0.1", "27015", RI.room_for("pw"), "Connor"))
        code = RI.encode("198.51.100.4", 27016, "pw")
        self.assertEqual(S.resolve_connection("join", code, "pw", "27015", "Bro"), ("198.51.100.4", "27016", RI.room_for("pw"), "Bro"))
        with self.assertRaises(ValueError): S.resolve_connection("join", code, "bad", "27015", "Bro")
        with self.assertRaises(ValueError): S.resolve_connection("join", code, "pw", "27015", "")

    def test_relay_enforces_room_password(self):
        room = RI.room_for("pw")
        r = R.Relay(allowed_room=room)
        out = r.handle(hello(RI.room_for("wrong")), ("1.1.1.1", 1))
        t, slot, _, body = R.unpack(out[0][0]); self.assertEqual((t, slot), (R.JSON, R.RELAY_SLOT)); self.assertIn(b"Wrong room", body)
        self.assertNotIn(RI.room_for("wrong"), r.rooms)
        out = r.handle(hello(room), ("2.2.2.2", 2)); self.assertEqual(R.unpack(out[0][0])[0], R.WELCOME)
        self.assertEqual(R.Relay().allowed_room, None)
        open_r = R.Relay(); self.assertEqual(R.unpack(open_r.handle(hello("ANY-01"), ("3.3.3.3", 3))[0][0])[0], R.WELCOME)


if __name__ == "__main__": unittest.main()
