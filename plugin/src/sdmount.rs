//! v0.3.2: SD card mount. The bundled Skyline subsdk9 no longer mounts "sd" during boot (that early
//! nn::fs use made Unity's nn::fs::SetAllocator abort with ResultFsDefaultAllocatorAlreadyUsed).
//! Plugin mains run from Skyline's nn::fs::MountRom hook, i.e. after the game installed its fs
//! allocator, so mounting here is safe. Config falls back to rom:/bdsp_coop.ini either way.
use std::sync::atomic::{AtomicBool, Ordering};

static MOUNTED: AtomicBool = AtomicBool::new(false);

extern "C" {
    #[link_name = "_ZN2nn2fs19MountSdCardForDebugEPKc"]
    fn nn_fs_mount_sd_card_for_debug(name: *const u8) -> u32;
}

pub fn mount_sd() -> bool {
    if MOUNTED.swap(true, Ordering::AcqRel) { return true; }
    let rc = unsafe { nn_fs_mount_sd_card_for_debug(b"sd\0".as_ptr()) };
    if rc != 0 { println!("[bdsp_coop] sd: mount returned {:#x}; using rom:/bdsp_coop.ini", rc); }
    rc == 0
}
