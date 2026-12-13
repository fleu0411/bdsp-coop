//! Socket bring-up for v0.3.1.
//! The bundled Skyline subsdk9 is patched (tools/patch_subsdk9.py) so it no longer calls
//! nn::socket::Initialize from inside nnrtld/nn::init::Start, which crashed BDSP at boot
//! (nn::lmem::AllocateFromExpHeap on a NULL heap). We do the same job here instead: plugin
//! mains run from Skyline's nn::fs::MountRom hook, i.e. after the SDK + game heap are up.
//! Mirrors upstream Skyline: initialise once with our own pool, then stub the game's own
//! Initialize/Finalize so a later call by the game can't double-init or tear sockets down.
//! If the game already initialised sockets first, Initialize fails and we just use theirs.
use std::sync::atomic::{AtomicBool, Ordering};

pub static READY: AtomicBool = AtomicBool::new(false);
const POOL_SIZE: usize = 0x60_0000;   // same values as upstream skyline_socket_init
const ALLOC_POOL: usize = 0x2_0000;
const CONCURRENCY: i32 = 14;

extern "C" {
    #[link_name = "_ZN2nn6socket10InitializeEPvmmi"]
    fn nn_socket_initialize(pool: *mut u8, pool_size: u64, alloc_pool_size: u64, concurrency: i32) -> u32;
    #[link_name = "_ZN2nn2ro12LookupSymbolEPmPKc"]
    fn nn_ro_lookup_symbol(out: *mut usize, name: *const u8) -> u32;
}

extern "C" fn stub_init_pool(_p: *mut u8, _a: u64, _b: u64, _c: i32) -> u32 { 0 }
extern "C" fn stub_init_config(_cfg: *const u8) -> u32 { 0 }
extern "C" fn stub_finalize() -> u32 { 0 }

unsafe fn hook(sym: &[u8], replace: *const u8) -> bool {
    let mut addr = 0usize;
    if nn_ro_lookup_symbol(&mut addr, sym.as_ptr()) != 0 || addr == 0 { return false; }
    skyline::hooks::A64HookFunction(addr as *const _, replace as *const _, core::ptr::null_mut());
    true
}

/// Called once from #[skyline::main]. Returns true when sockets are usable.
pub fn init() -> bool {
    if READY.load(Ordering::Acquire) { return true; }
    unsafe {
        let layout = match std::alloc::Layout::from_size_align(POOL_SIZE, 0x4000) { Ok(l) => l, Err(_) => return false };
        let pool = std::alloc::alloc(layout);
        if pool.is_null() { println!("[bdsp_coop] socket pool alloc failed; networking disabled"); return false; }
        let rc = nn_socket_initialize(pool, POOL_SIZE as u64, ALLOC_POOL as u64, CONCURRENCY);
        if rc == 0 {
            let a = hook(b"_ZN2nn6socket10InitializeEPvmmi\0", stub_init_pool as *const u8);
            let b = hook(b"_ZN2nn6socket10InitializeERKNS0_6ConfigE\0", stub_init_config as *const u8);
            let c = hook(b"_ZN2nn6socket8FinalizeEv\0", stub_finalize as *const u8);
            println!("[bdsp_coop] nn::socket initialized by plugin (game init/finalize stubbed: {} {} {})", a, b, c);
        } else {
            // Most likely the game initialised sockets already; its pool stays in charge.
            std::alloc::dealloc(pool, layout);
            println!("[bdsp_coop] nn::socket::Initialize returned {:#x}; assuming the game already initialized sockets", rc);
        }
    }
    READY.store(true, Ordering::Release);
    true
}
