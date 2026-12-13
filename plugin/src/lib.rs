//! BDSP overworld co-op plugin (Skyline), Build ID F87FC6075104EC4D9642A4AA6BB22216.
//! v0.3: syncs local player state, party/status, gifts, trades and same-zone warp through the relay; renders peers in the same zone.
#![feature(proc_macro_hygiene)]

mod game;
mod net;
mod coop;
mod sockinit;
mod sdmount;
mod remote;

use game::{rva, Ptr};

#[skyline::hook(offset = rva::FPE_ON_UPDATE)]
unsafe fn fpe_on_update(this: Ptr, dt: f32, method: *const u8) {
    if remote::is_clone(this) { return; } // remote avatars: no input, no movement logic
    call_original!(this, dt, method);
    if this.is_null() || this != game::active_field_player() { return; }
    remote::local_tick(this, dt);
    coop::tick(this, game::zone_id());
}

#[skyline::hook(offset = rva::FPE_ON_LATE_UPDATE)]
unsafe fn fpe_on_late_update(this: Ptr, dt: f32, method: *const u8) {
    if remote::is_clone(this) { return; }
    call_original!(this, dt, method);
}

#[skyline::hook(offset = rva::FC_UNLOAD_FIELD)]
unsafe fn fc_unload_field(this: Ptr, method: *const u8) -> Ptr {
    remote::despawn_all("field unload");
    call_original!(this, method)
}

#[skyline::hook(offset = rva::FM_ON_SCENE_CHANGE)]
unsafe fn fm_on_scene_change(this: Ptr, method: *const u8) -> Ptr {
    remote::despawn_all("scene change");
    call_original!(this, method)
}

#[skyline::hook(offset = rva::FM_ON_ZONE_CHANGE)]
unsafe fn fm_on_zone_change(this: Ptr, walk: bool, method: *const u8) {
    remote::despawn_all("zone change");
    call_original!(this, walk, method);
}

#[skyline::hook(offset = rva::FM_ENCOUNT_START)]
unsafe fn fm_encount_start(this: Ptr, kind: i32, tr1: i32, tr2: i32, method: *const u8) {
    remote::despawn_all("battle");
    call_original!(this, kind, tr1, tr2, method);
}

#[skyline::main(name = "bdsp_coop")]
pub fn main() {
    println!("[bdsp_coop] v0.3.2 loading (BDSP build F87FC607)");
    *net::SHARED.lock().unwrap() = Some(net::Shared::new());
    skyline::install_hooks!(fpe_on_update, fpe_on_late_update, fc_unload_field, fm_on_scene_change, fm_on_zone_change, fm_encount_start);
    sdmount::mount_sd();
    match net::load_config() {
        Some(cfg) => {
            remote::RENDER.store(cfg.render, std::sync::atomic::Ordering::Relaxed);
            // Sex is read later by the game; the relay only uses it for display.
            if sockinit::init() { std::thread::spawn(move || net::run(cfg, 0, 0)); }
        }
        None => println!("[bdsp_coop] no sd:/bdsp_coop.ini or rom:/bdsp_coop.ini; networking disabled"),
    }
}
