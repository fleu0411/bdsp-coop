import os, socket, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import bdsp_coop_setup as S
import relay_server as R

class T(unittest.TestCase):
    def test_install_layout(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as pay:
            for n in ["subsdk9", "libbdsp_coop.nro"]: open(os.path.join(pay, n), "wb").write(b"x")
            S.PAYLOAD = pay
            mod = S.install("192.168.1.5", "27015", "conn-01", "Connor", root=root)
            for rel in ["exefs/subsdk9", "romfs/skyline/plugins/libbdsp_coop.nro", "romfs/bdsp_coop.ini"]:
                self.assertTrue(os.path.exists(os.path.join(mod, rel)), rel)
            self.assertTrue(mod.endswith(os.path.join("0100000011d90000", "BDSP_Coop")))
            ini = open(os.path.join(root, "sdcard", "bdsp_coop.ini")).read()
            self.assertIn("server_ip=192.168.1.5", ini); self.assertIn("room=CONN-01", ini)

    def test_validate_and_lan_ip(self):
        self.assertIsNone(S.validate("127.0.0.1", "27015", "CONN-01", "C"))
        self.assertIsNotNone(S.validate("", "27015", "CONN-01", "C"))
        self.assertIsNotNone(S.validate("1.2.3.4", "x", "CONN-01", "C"))
        self.assertIsNotNone(S.validate("1.2.3.4", "27015", "TOO-LONG-CODE", "C"))
        socket.inet_aton(S.lan_ip())

    def test_relay_thread_player_list(self):
        srv = R.RelayThread("127.0.0.1", 27998).start()
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(2)
            s.sendto(R.pack(R.HELLO, 0xFF, "CONN-01", R.HELLO_B.pack(b"Connor", 0, 0)), ("127.0.0.1", 27998))
            self.assertEqual(R.unpack(s.recv(512))[0], R.WELCOME)
            time.sleep(0.1)
            self.assertEqual(srv.players(), [("CONN-01", 0, "Connor")])
        finally:
            srv.stop()

if __name__ == "__main__": unittest.main()
