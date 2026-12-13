import json, os, sys, tempfile, unittest
HERE = os.path.dirname(__file__)
sys.path[:0] = [os.path.join(HERE, ".."), os.path.join(HERE, "..", "..", "relay")]
import bdsp_coop_setup as S
import coop_logic as L
import relay_server as R


class CompanionLogic(unittest.TestCase):
    def test_gift_request_validation(self):
        self.assertEqual(S.gift_request(1, "item", "Rare Candy (#50)", "5"), {"op": "gift", "to": 1, "kind": "item", "item": 50, "amount": 5})
        self.assertEqual(S.gift_request(1, "item", "2", "1")["item"], 2)
        self.assertEqual(S.gift_request(0, "money", "", "25000")["amount"], 25000)
        for args in ((1, "money", "", "0"), (1, "money", "", "abc"), (1, "item", "9999", "1"), (1, "item", "Poke Ball (#4)", "1000"), (1, "item", "Nonsense", "1")):
            with self.assertRaises(ValueError): S.gift_request(*args)

    def test_party_rows_and_summary(self):
        d = L.Dashboard(os.path.join(tempfile.mkdtemp(), "s.json"))
        d.process(R.JSON, R.RELAY_SLOT, json.dumps({"op": "roster", "players": [{"slot": 0, "name": "Connor"}]}).encode())
        d.process(R.STATUS, 0, R.STATUS_B.pack(12345, 3, 0, 0, 1, 0, 0, 0, 0))
        d.process(R.PARTY, 0, R.build_party([{"species": 448, "level": 40, "shiny": True, "hp": 15, "maxhp": 30, "pid": 1, "item": 234},
                                              {"species": 25, "level": 5, "fainted": True, "hp": 0, "maxhp": 20, "pid": 2}]))
        rows = S.party_rows(d, 0)
        self.assertEqual(len(rows), 6); self.assertIn("* Lucario Lv40", rows[0][0]); self.assertAlmostEqual(rows[0][2], 0.5)
        self.assertTrue(rows[0][3]); self.assertTrue(rows[1][4]); self.assertEqual(rows[2][0], "3. -")
        self.assertEqual(S.player_summary(d, 0), "Connor  |  3 badges  |  P12,345  |  Jubilife City")
        self.assertIn("waiting", S.player_summary(d, 1))

    def test_ini_has_feature_switches(self):
        t = S.ini_text("1.2.3.4", 27015, "CONN-01", "Connor")
        for k in ("render=1", "gifts=1", "trades=1", "warp=1"): self.assertIn(k, t)
        for k in ("shared_box=1", "shared_dex=1", "aura=1", "emotes=1"): self.assertIn(k, t)
        self.assertIn("aura=0", S.ini_text("1.2.3.4", 27015, "CONN-01", "Connor", {"aura": False}))

    def test_v04_dashboard_helpers(self):
        d = L.Dashboard(os.path.join(tempfile.mkdtemp(), "s.json"))
        slots = [None] * 30; slots[2] = {"species": 25, "level": 12, "shiny": True, "depositor": "Bro", "pid": 7}
        d.process(R.JSON, R.RELAY_SLOT, json.dumps({"op": "box_state", "slots": slots, "locked": [5], "note": ""}).encode())
        rows = S.box_rows(d); self.assertEqual(len(rows), 30)
        self.assertIn("* Pikachu", rows[2][0]); self.assertIn("by Bro", rows[2][0]); self.assertTrue(rows[2][1]); self.assertTrue(rows[5][2])
        d.process(R.STATE, 0, R.STATE_B.pack(1, 0, 0, 0, 0.0, 0.0, 0.0, 0.0)); d.process(R.STATE, 1, R.STATE_B.pack(1, 0, 0, 0, 3.0, 0.0, 4.0, 0.0))
        self.assertIn("ACTIVE - 5.0m", S.aura_text(d, 0, 1))
        d.process(R.STATE, 1, R.STATE_B.pack(1, 5, 0, 0, 3.0, 0.0, 4.0, 0.0)); self.assertIn("Different", S.aura_text(d, 0, 1))
        d.process(R.JSON, R.RELAY_SLOT, json.dumps({"op": "dex_state", "enabled": True, "seen": 40, "caught": 12, "recent": []}).encode())
        self.assertIn("Seen 40/493", S.dex_text(d)); self.assertIn("Caught 12/493", S.dex_text(d))


@unittest.skipUnless(os.environ.get("DISPLAY") or sys.platform == "win32", "needs a display (run under xvfb-run)")
class GuiLayout(unittest.TestCase):
    def test_tabs_and_widgets(self):
        app = S.App()
        try:
            nb = app.nb
            self.assertEqual([nb.tab(t, "text") for t in nb.tabs()], S.TABS)
            self.assertEqual(len(app.panels), 2); self.assertEqual(len(app.panels[0][1]), 6)
            self.assertEqual(len(app.trade_lists), 2)
            app.dash.process(R.JSON, R.RELAY_SLOT, json.dumps({"op": "roster", "players": [{"slot": 0, "name": "Connor"}, {"slot": 1, "name": "Bro"}]}).encode())
            app.dash.process(R.PARTY, 1, R.build_party([{"species": 387, "level": 7, "hp": 20, "maxhp": 20, "pid": 5}]))
            app.refresh()
            self.assertEqual(app.my_slot(), 0); self.assertEqual(app.brother_slot(), 1)
            self.assertIn("Turtwig", app.trade_lists[1].get(0)); self.assertIn("Turtwig", app.panels[1][1][0][0].cget("text"))
            app.mode.set("join"); app.on_mode(); app.mode.set("host"); app.on_mode()
            self.assertTrue(app.vars["pw"].get()); self.assertEqual(str(app.code_entry.cget("state")), "disabled")
            # v0.4 widgets
            self.assertEqual(len(app.box_cells), 30); self.assertEqual(set(app.feat), {"shared_box", "shared_dex", "aura", "emotes", "balloons", "follower", "pvp"}); app.refresh_v05(); self.assertEqual(app.brother_slot(), 1)
            app.dash.process(R.STATE, 0, R.STATE_B.pack(1, 0, 0, 0, 0.0, 0.0, 0.0, 0.0)); app.dash.process(R.STATE, 1, R.STATE_B.pack(1, 0, 0, 0, 2.0, 0.0, 0.0, 0.0))
            app.dash.process(R.JSON, R.RELAY_SLOT, json.dumps({"op": "emote", "from": 1, "from_name": "Bro", "emote": "gg", "icon": "x", "label": "GG"}).encode())
            app.refresh()
            self.assertIn("ACTIVE", app.aura_lbl.cget("text")); self.assertIn("GG", app.banner_lbl.cget("text"))
            self.assertEqual(str(app.map_warp.cget("state")), "normal"); self.assertTrue(app.map_cv.find_withtag("marker"))
        finally:
            app.quit()


@unittest.skipUnless(os.environ.get("DISPLAY") or sys.platform == "win32", "needs a display (run under xvfb-run)")
class RoomFlow(unittest.TestCase):
    def test_host_start_makes_invite_and_join_resolves(self):
        import room_invite as RI
        tmp = tempfile.mkdtemp(); os.environ["APPDATA"] = tmp
        orig = (RI.public_ip, RI.open_port); self.addCleanup(lambda: (setattr(RI, "public_ip", orig[0]), setattr(RI, "open_port", orig[1])))
        RI.public_ip = lambda *a, **k: "203.0.113.7"; RI.open_port = lambda *a, **k: (True, RI.UPNP_OK)
        app = S.App()
        try:
            app.vars["pw"].set("tester"); app.vars["port"].set("27931"); app.vars["name"].set("Connor")
            app.toggle_server()
            self.assertIsNotNone(app.server); self.assertTrue(app.inv_var.get().startswith("POKE-"))
            import time; time.sleep(0.5); app.poll_public()
            self.assertEqual(RI.decode(app.inv_var.get(), "tester"), ("203.0.113.7", 27931))
            ini = open(os.path.join(tmp, "Ryujinx", "sdcard", "bdsp_coop.ini")).read()
            self.assertIn("server_ip=127.0.0.1", ini); self.assertIn("room=" + RI.room_for("tester").upper(), ini)
            app.toggle_server(); self.assertIsNone(app.server)
            app.mode.set("join"); app.on_mode()
            app.vars["code"].set(RI.invite_text(app.invite or RI.encode("203.0.113.7", 27931, "tester"), "tester")); app.vars["pw"].set("tester")
            self.assertEqual(app.connection(), ("203.0.113.7", "27931", RI.room_for("tester"), "Connor"))
            app.vars["pw"].set("bad"); self.assertIsNone(app.connection()); self.assertIn("Wrong password", app.msg.cget("text"))
        finally:
            app.quit()


if __name__ == "__main__":
    unittest.main()
