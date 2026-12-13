#!/usr/bin/env python3
"""Patches the official Skyline loader (skyline-dev/skyline 'beta' release, skyline.zip -> exefs/subsdk9,
NSO ModuleId eaa2c23a4aa1fabbeb98f389c47e0450570cab0c) so it does NOT touch nn::socket during boot.

Why: skyline_main() (subsdk9 text 0x7BC) runs from __custom_init inside nnrtld, i.e. inside
nn::init::Start() before the game's SDK runtime is up. That build calls
  0x7CC  bl skyline_socket_init   -> memalign(0x4000,0x600000); nn::socket::Initialize(pool,0x600000,0x20000,14)
  0x7D0  bl setup_socket_hooks    -> hooks the game's nn::socket::Initialize x2 / Finalize to stubs
  0x834  bl start_listen_thread   -> TCP logger thread on port 6969 (nn::socket::Socket/Bind/Listen)
On Pokemon BDSP 1.0.0 (Ryujinx 1.4.0) nn::socket::Initialize -> CreateClientMonitorByHipc ->
nn::lmem::AllocateFromExpHeap(NULL heap) => null deref at boot (return address subsdk9+0x5194).
We NOP those three calls (v0.3.3 also changes the task-queue thread core 3 -> 2, see REPLACE below).

v0.3.2: skyline_main also calls nn::fs::MountSdCardForDebug("sd") at 0x7DC. That is the first nn::fs use in
the process, so nn::fs latches its *default* allocator; Unity's nnMain (SwitchPlayer.nss+0x2aa9c8, nnMain+0x98)
then calls nn::fs::SetAllocator and aborts with ResultFsDefaultAllocatorAlreadyUsed (2002-6459). It is the
only nn::fs call Skyline makes before the game's MountRom (all other nn::fs calls are in the plugin loader,
which runs from the MountRom hook). We NOP it too; libbdsp_coop.nro mounts "sd" itself after MountRom. The logger still works through svcOutputDebugString (Ryujinx Guest log);
the TCP path is guarded by g_loggerInit (never set). libbdsp_coop.nro initializes sockets itself later,
from its #[skyline::main] (runs after nn::fs::MountRom, when the SDK heap exists).

usage: python patch_subsdk9.py <in subsdk9> <out subsdk9>
"""
import hashlib, struct, sys
import lz4.block

ORIG_MODID = "eaa2c23a4aa1fabbeb98f389c47e0450570cab0c"
NOP = bytes.fromhex("1f2003d5")
PATCHES = {  # text offset: expected original instruction (bl)
    0x7CC: bytes.fromhex("66120094"),  # bl 0x5164 skyline_socket_init
    0x7D0: bytes.fromhex("a1120094"),  # bl 0x5254 setup_socket_hooks
    0x7DC: bytes.fromhex("3a3f0094"),  # bl nn::fs::MountSdCardForDebug("sd")  (v0.3.2, see below)
    0x834: bytes.fromhex("60120094"),  # bl 0x51b4 start_listen_thread
}
# v0.3.3: byte patches that are not NOPs. SafeTaskQueue::startThread(prio=0x14, core=3, stack=0x10000) is called
# at text 0x590 from the MountRom hook; "mov w2,#3" (0x584) is the ideal core. BDSP's npdm only grants cores 0-2,
# so nn::os::CreateThread -> svc CreateThread fails with InvalidCoreId -> nn::err abort (ResultErrApplicationAborted).
REPLACE = {
    0x584: (bytes.fromhex("62008052"), bytes.fromhex("42008052")),  # mov w2,#3  ->  mov w2,#2
}


def load(d):
    flags, = struct.unpack_from("<I", d, 0xC)
    segs = []
    for i, o in enumerate((0x10, 0x20, 0x30)):
        fo, mo, sz = struct.unpack_from("<III", d, o)
        csz, = struct.unpack_from("<I", d, 0x60 + 4 * i)
        raw = d[fo:fo + csz]
        segs.append(bytearray(lz4.block.decompress(raw, uncompressed_size=sz) if flags >> i & 1 else raw))
    return flags, segs


def patch(d):
    if d[:4] != b"NSO0":
        raise SystemExit("not an NSO")
    modid = d[0x40:0x54].hex()
    flags, segs = load(d)
    text = segs[0]
    if all(text[o:o + 4] == NOP for o in PATCHES) and all(text[o:o + 4] == new for o, (old, new) in REPLACE.items()):
        return None  # already patched
    if modid != ORIG_MODID:
        raise SystemExit(f"unexpected Skyline build {modid}")
    for o, want in PATCHES.items():
        if text[o:o + 4] != want:
            raise SystemExit(f"unexpected bytes at text+{o:#x}: {text[o:o+4].hex()}")
        text[o:o + 4] = NOP
    for o, (old, new) in REPLACE.items():
        if text[o:o + 4] != old:
            raise SystemExit(f"unexpected bytes at text+{o:#x}: {text[o:o+4].hex()}")
        text[o:o + 4] = new
    hdr = bytearray(d[:0x100])
    pos = 0x100; body = b""
    for i, seg in enumerate(segs):
        comp = lz4.block.compress(bytes(seg), store_size=False) if flags >> i & 1 else bytes(seg)
        struct.pack_into("<I", hdr, 0x10 + 0x10 * i, pos)            # file offset
        struct.pack_into("<I", hdr, 0x60 + 4 * i, len(comp))         # compressed size
        hdr[0xA0 + 0x20 * i:0xC0 + 0x20 * i] = hashlib.sha256(seg).digest()
        body += comp; pos += len(comp)
    return bytes(hdr) + body


if __name__ == "__main__":
    src, dst = sys.argv[1], sys.argv[2]
    d = open(src, "rb").read()
    out = patch(d)
    if out is None:
        print("already patched"); out = d
    open(dst, "wb").write(out)
    print("wrote", dst, len(out), "bytes, sha256", hashlib.sha256(out).hexdigest())
