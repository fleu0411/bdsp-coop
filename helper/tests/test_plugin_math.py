"""v0.4.1: runs the plugin's pure-math unit tests (plugin/src/smooth.rs: remote smoothing / dead-reckoning, animation-change
gating, STATE cadence, state_is_newer) with the host rustc. smooth.rs has no skyline/game dependencies on purpose."""
import os, shutil, subprocess, tempfile, unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
SRC = os.path.join(ROOT, "plugin", "src", "smooth.rs")


@unittest.skipIf(shutil.which("rustc") is None, "needs rustc")
class SmoothMath(unittest.TestCase):
    def test_rust_unit_tests(self):
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "smooth_tests")
            b = subprocess.run(["rustc", "--edition", "2018", "--test", SRC, "-o", exe], capture_output=True, text=True)
            self.assertEqual(b.returncode, 0, b.stderr)
            self.assertNotIn("warning", b.stderr)
            r = subprocess.run([exe], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("9 passed", r.stdout)


class PluginWiring(unittest.TestCase):
    """Source-level guards for the v0.4.1 changes (the game itself cannot run in CI)."""
    def rd(self, f): return open(os.path.join(ROOT, "plugin", "src", f)).read()

    def test_anim_play_is_gated_and_saved_fields_still_written(self):
        r = self.rd("remote.rs")
        self.assertIn("if smooth::anim_changed(&mut v.last_anim, r.anim) { game::anim_play(", r)
        self.assertEqual(r.count("game::anim_play("), 1)
        for need in ("game::wr(c, off::SAVED_POS, shown)", "game::wr(c, off::SAVED_YAW, v.yaw)", "game::wr(c, off::POS, shown)", "game::wr(c, off::YAW, v.yaw)"):
            self.assertIn(need, r)  # v0.4.0 teleport-flicker fix intact

    def test_net_cadence_and_timeouts(self):
        n = self.rd("net.rs")
        self.assertIn("RELAY_SILENCE_SECS: u64 = 50", n)
        self.assertIn("smooth::state_interval(", n)
        self.assertIn("Duration::from_secs(3)", n)  # PING cadence unchanged
        self.assertIn("Duration::from_millis(50)", n)  # party/status/dex cadence unchanged
        self.assertNotIn("Duration::from_secs(12)", n)

    def test_keepalive_hook_only_pings(self):
        l = self.rd("lib.rs")
        self.assertIn("rva::SEQ_UPDATE", l); self.assertIn("net::pump_light();", l)
        self.assertIn("0x1A67B30", self.rd("game.rs"))
        body = l.split("unsafe fn seq_update")[1].split("}")[0]
        self.assertEqual(body.count("net::"), 1)  # nothing but the light pump runs there


if __name__ == "__main__":
    unittest.main()
