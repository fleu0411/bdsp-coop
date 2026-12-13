//! Remote-player rendering. Runs ONLY on the Unity main thread, from inside the real player's
//! FieldPlayerEntity::OnUpdate (so the field is loaded, the player exists and we are not mid
//! scene-load). Remote avatars are clones of the local FieldPlayerEntity made with
//! Object::Instantiate (synchronous, no delegates/strings/async asset loads). The clones'
//! own OnUpdate/OnLateUpdate are short-circuited by our hooks, so they never read input or
//! move the camera; we drive position/yaw/animation directly.
use crate::game::{self, off, Ptr, V3};
use crate::net::{self, PlayerState};
use crate::smooth::{self, Track};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::time::{Duration, Instant};

pub const MAX_SLOTS: usize = 4;
static CLONES: [AtomicUsize; MAX_SLOTS] = [AtomicUsize::new(0), AtomicUsize::new(0), AtomicUsize::new(0), AtomicUsize::new(0)];
pub static RENDER: AtomicBool = AtomicBool::new(true);
/// v0.4 emotes: a 250 ms, 0.45-unit Y hop on the remote clone (render-only, existing position writes).
static mut HOPS: [Option<Instant>; MAX_SLOTS] = [None, None, None, None];
pub fn hop(slot: u8) { if (slot as usize) < MAX_SLOTS { unsafe { (*core::ptr::addr_of_mut!(HOPS))[slot as usize] = Some(Instant::now()); } } }
/// v0.5.0: live native balloon per slot: (Balloon*, the clone Transform it targets, spawn time). Main thread only.
static mut BALLOONS: [Option<(usize, usize, Instant)>; MAX_SLOTS] = [None, None, None, None];
/// Emote from the relay: native BDSP balloon above the clone (if enabled and possible) + the v0.4 hop as bonus/fallback.
pub fn emote(slot: u8, code: u8) {
    hop(slot);
    let s = slot as usize;
    if s >= MAX_SLOTS || !crate::net::FEAT_BALLOONS.load(Ordering::Relaxed) { return; }
    let ty = match crate::balloon::balloon_type(code) { Some(t) => t, None => return };
    unsafe {
        let c = CLONES[s].load(Ordering::Relaxed) as Ptr;
        if c.is_null() || !game::alive(c) { return; }
        drop_balloon(s);
        let t = game::transform(c);
        if t.is_null() { return; }
        let b = game::set_balloon(ty, t);
        if b.is_null() { println!("[bdsp_coop] balloon {} unavailable (no FieldCanvas / pool full) - hop only", ty); return; }
        (*core::ptr::addr_of_mut!(BALLOONS))[s] = Some((b as usize, t as usize, Instant::now()));
    }
}
/// Deletes slot s's balloon, but only while it still targets our clone's Transform (same scene, pool-rooted object).
unsafe fn drop_balloon(s: usize) {
    if let Some((b, t, _)) = (*core::ptr::addr_of_mut!(BALLOONS))[s].take() {
        let b = b as Ptr;
        if game::rd::<usize>(b, game::off5::BALLOON_TARGET) == t { game::delete_balloon(b); }
    }
}
/// Scene unload / scene change: the FieldCanvas (and its pool) may be going away - forget pointers, never touch them.
pub fn forget_balloons() { unsafe { *core::ptr::addr_of_mut!(BALLOONS) = [None, None, None, None]; } }
pub fn hop_offset(elapsed_ms: f32) -> f32 { if !(0.0..250.0).contains(&elapsed_ms) { 0.0 } else { 0.45 * (core::f32::consts::PI * elapsed_ms / 250.0).sin() } }

/// v0.4.1: per-slot visual state. track = velocity-aware position smoothing (smooth.rs), last_rx = arrival time of the
/// newest network sample we have folded into the track, last_anim = animation last sent to AnimationPlayer::Play
/// (reset with the Vis on spawn/despawn, so a fresh clone always gets its animation once).
struct Vis { track: Track, yaw: f32, last_rx: Option<Instant>, last_anim: Option<u8> }
struct MainState { last_zone: i32, settle_until: Option<Instant>, vis: [Option<Vis>; MAX_SLOTS], spawn_cd: [Option<Instant>; MAX_SLOTS] }
static mut MAIN: MainState = MainState { last_zone: -1, settle_until: None, vis: [None, None, None, None], spawn_cd: [None, None, None, None] };

pub fn is_clone(p: Ptr) -> bool {
    let a = p as usize;
    a != 0 && CLONES.iter().any(|c| c.load(Ordering::Relaxed) == a)
}

unsafe fn despawn(slot: usize, why: &str) {
    drop_balloon(slot); // before the clone (its Transform) is destroyed
    let c = CLONES[slot].swap(0, Ordering::Relaxed) as Ptr;
    if !c.is_null() {
        let go = game::game_object(c); // null if already destroyed by Unity
        game::destroy(go);
        println!("[bdsp_coop] despawned slot {} ({})", slot, why);
    }
    let m = &mut *core::ptr::addr_of_mut!(MAIN);
    m.vis[slot] = None;
}

/// Called from scene-unload / zone-change / encounter hooks (main thread).
pub fn despawn_all(why: &str) {
    unsafe {
        for s in 0..MAX_SLOTS { despawn(s, why); }
        let m = &mut *core::ptr::addr_of_mut!(MAIN);
        m.settle_until = Some(Instant::now() + Duration::from_millis(1500));
    }
}

fn lerp_angle(a: f32, b: f32, t: f32) -> f32 {
    let mut d = (b - a) % 360.0;
    if d > 180.0 { d -= 360.0; } else if d < -180.0 { d += 360.0; }
    a + d * t
}

/// Main-thread tick, called after the real player's original OnUpdate.
pub unsafe fn local_tick(player: Ptr, dt: f32) {
    let m = &mut *core::ptr::addr_of_mut!(MAIN);
    let zone = game::zone_id();
    let bike = game::is_bike(player);
    let mut flags = 0u8;
    if game::is_run(player) { flags |= net::F_RUN; }
    if bike { flags |= net::F_BIKE; }
    let pos: V3 = game::rd(player, off::POS);
    let yaw: f32 = game::rd(player, off::YAW);
    let anim = game::anim_index(player);
    let st = PlayerState { zone: zone as u16, anim: if (0..=255).contains(&anim) { anim as u8 } else { 0 }, flags, pos: [pos.x, pos.y, pos.z], yaw };

    // Publish local state; copy remote snapshot (never block the game thread).
    let mut snap: [Option<(PlayerState, Instant)>; MAX_SLOTS] = [None; MAX_SLOTS];
    if let Ok(mut g) = net::SHARED.try_lock() {
        if let Some(s) = g.as_mut() {
            s.local = Some(st);
            s.remotes.retain(|_, (_, t)| t.elapsed() < Duration::from_secs(10));
            for (slot, (r, t)) in s.remotes.iter() { if (*slot as usize) < MAX_SLOTS && *slot != s.my_slot { snap[*slot as usize] = Some((*r, *t)); } }
        }
    } else { return; }

    if zone != m.last_zone {
        if m.last_zone != -1 { for s in 0..MAX_SLOTS { despawn(s, "zone changed"); } }
        m.last_zone = zone;
        m.settle_until = Some(Instant::now() + Duration::from_millis(1500));
    }
    let settled = m.settle_until.map(|t| Instant::now() >= t).unwrap_or(true);
    let render = RENDER.load(Ordering::Relaxed);
    let k = smooth::smooth_k(dt); // frame-rate independent: 1 - exp(-18 dt)

    for s in 0..MAX_SLOTS {
        let old = (*core::ptr::addr_of!(BALLOONS))[s].map(|(_, _, t0)| t0.elapsed().as_secs_f32() >= crate::balloon::BALLOON_SECS).unwrap_or(false);
        if old { drop_balloon(s); }
    }
    for slot in 0..MAX_SLOTS {
        let want = render && settled && snap[slot].map(|(r, _)| r.zone as i32 == zone).unwrap_or(false);
        let mut c = CLONES[slot].load(Ordering::Relaxed) as Ptr;
        if !c.is_null() && !game::alive(c) { CLONES[slot].store(0, Ordering::Relaxed); m.vis[slot] = None; c = core::ptr::null_mut(); }
        if !want { if !c.is_null() { despawn(slot, "peer left zone"); } continue; }
        let (r, rx) = match snap[slot] { Some(x) => x, None => continue };
        if c.is_null() {
            // Only clone while the local player is in normal walking form (no bike mesh on the clone)
            if bike || m.spawn_cd[slot].map(|t| Instant::now() < t).unwrap_or(false) { continue; }
            m.spawn_cd[slot] = Some(Instant::now() + Duration::from_secs(3));
            let nc = game::instantiate(player);
            if nc.is_null() || !game::alive(nc) || nc == player { println!("[bdsp_coop] spawn failed for slot {}", slot); continue; }
            CLONES[slot].store(nc as usize, Ordering::Relaxed);
            game::wr::<bool>(nc, off::IGNORE_PLAYER_COL, true);
            m.vis[slot] = Some(Vis { track: Track::new(r.pos), yaw: r.yaw, last_rx: Some(rx), last_anim: None });
            c = nc;
            println!("[bdsp_coop] spawned slot {} in zone {}", slot, zone);
        }
        let v = m.vis[slot].get_or_insert(Vis { track: Track::new(r.pos), yaw: r.yaw, last_rx: Some(rx), last_anim: None });
        // New network sample? Fold it into the velocity estimate (dt = arrival gap), then glide toward the bounded
        // dead-reckoned target (<= 100 ms of extrapolation) with 1 - exp(-18 dt) smoothing. Teleports (> 5 units) snap.
        if v.last_rx != Some(rx) {
            let gap = v.last_rx.map(|p| rx.saturating_duration_since(p).as_secs_f32()).unwrap_or(0.033);
            v.track.on_sample(r.pos, gap);
            v.last_rx = Some(rx);
        }
        let age = rx.elapsed().as_secs_f32();
        if v.track.step(age, dt) { v.yaw = r.yaw; } else { v.yaw = lerp_angle(v.yaw, r.yaw, k); }
        let p = v.track.shown;
        let vpos = V3 { x: p[0], y: p[1], z: p[2] };
        let hops = &mut *core::ptr::addr_of_mut!(HOPS);
        let lift = match hops[slot] { Some(t0) => { let ms = t0.elapsed().as_secs_f32() * 1000.0; if ms >= 250.0 { hops[slot] = None; } hop_offset(ms) } None => 0.0 };
        let shown = V3 { x: vpos.x, y: vpos.y + lift, z: vpos.z };
        // v0.4 teleport-flicker fix. Every BaseEntity (our clone too, via its OnEnable registration) runs
        // OnEarlyUpdate (0x205AB50: worldPosition = savedPosition = transform.position, yaw = savedYaw = euler.y)
        // and OnPostLateUpdate (0x205A790: transform.position += worldPosition - savedPosition,
        // euler.y += yawAngle - savedYawAngle). v0.3 wrote worldPosition AND transform, so PostLate added the
        // delta a second time: x(n+1) = 2*target - x(n), an undamped flip between two mirrored spots.
        // Now we write all four fields + transform consistently (exactly what BaseEntity::SetPositionDirect
        // 0x205AC60 does for position), so PostLate's delta is zero and the clone sits exactly on target.
        game::wr(c, off::POS, shown);
        game::wr(c, off::SAVED_POS, shown);
        game::wr(c, off::YAW, v.yaw);
        game::wr(c, off::SAVED_YAW, v.yaw);
        game::wr(c, off::MOVE_VECTOR, V3::default());
        let t = game::transform(c);
        game::set_position(t, shown);
        game::set_euler(t, V3 { x: 0.0, y: v.yaw, z: 0.0 });
        // v0.4.1: only (re)start the clip when the peer's animation index actually changed (was every frame -> constant restart/cross-fade).
        if smooth::anim_changed(&mut v.last_anim, r.anim) { game::anim_play(c, r.anim as i32, 0.15); }
    }
}
