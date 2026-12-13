import hashlib, os, sys, unittest
HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(ROOT, "tools"))
try:
    import lz4.block  # noqa: F401
    import patch_subsdk9 as P
except ImportError:  # pragma: no cover
    P = None

PAYLOAD = os.path.join(ROOT, "helper", "payload", "subsdk9")
ORIG = os.path.join(ROOT, "tools", "orig", "subsdk9.skyline-beta-2026-04-12")


@unittest.skipIf(P is None, "needs lz4 (pip install lz4)")
class PatchedSkyline(unittest.TestCase):
    def test_boot_socket_calls_removed(self):
        d = open(PAYLOAD, "rb").read()
        flags, segs = P.load(d)
        for off in P.PATCHES:
            self.assertEqual(segs[0][off:off + 4], P.NOP, hex(off))
        self.assertEqual(segs[0][0x584:0x588], bytes.fromhex("42008052"))  # mov w2,#2: task thread on core 2, not 3
        for i in range(3):  # NSO segment hashes must match or the loader rejects it
            self.assertEqual(d[0xA0 + 0x20 * i:0xC0 + 0x20 * i], hashlib.sha256(segs[i]).digest())
        self.assertIsNone(P.patch(d))  # idempotent: already patched
        self.assertEqual(sorted(P.PATCHES), [0x7CC, 0x7D0, 0x7DC, 0x834])  # sockets x3 + early nn::fs mount

    def test_only_three_instructions_differ_from_upstream(self):
        o = open(ORIG, "rb").read()
        self.assertEqual(hashlib.sha256(o).hexdigest(), "9959ecb13eab6db81a07cee04a789b1905fd605409fc84efeb7ec43da7e29280")
        _, s0 = P.load(o); _, s1 = P.load(open(PAYLOAD, "rb").read())
        diff = sorted({i & ~3 for i in range(len(s0[0])) if s0[0][i] != s1[0][i]})
        self.assertEqual(diff, sorted(list(P.PATCHES) + list(P.REPLACE))); self.assertEqual(s0[1:], s1[1:])
        self.assertEqual(P.patch(o), open(PAYLOAD, "rb").read())


class PluginPayload(unittest.TestCase):
    def test_nro_is_v041_inits_sockets_and_mounts_sd(self):
        n = open(os.path.join(ROOT, "helper", "payload", "libbdsp_coop.nro"), "rb").read()
        self.assertEqual(n[0x10:0x14], b"NRO0")
        self.assertIn(b"v0.4.1 loading", n)
        self.assertIn(b"nn::socket initialized by plugin", n)
        self.assertIn(b"_ZN2nn2fs19MountSdCardForDebugEPKc", n)
        self.assertIn(b"config loaded from", n)
        self.assertNotIn(b"pthread_create", n)  # no worker threads: networking is pumped on the main thread
        self.assertNotIn(b"_ZN2nn2os12CreateThread", n)


if __name__ == "__main__":
    unittest.main()
