//! Remote-player rendering. Runs ONLY on the Unity main thread, from inside the real player's
//! FieldPlayerEntity::OnUpdate (so the field is loaded, the player exists and we are not mid
//! scene-load). Remote avatars are clones of the local FieldPlayerEntity made with
//! Object::Instantiate (synchronous, no delegates/strings/async asset loads). The clones'
//! own OnUpdate/OnLateUpdate are short-circuited by our hooks, so they never read input or
//! move the camera; we drive position/yaw/animation directly.
use crate::game::{self, off, Ptr, V3};
use crate::net::{self, PlayerState};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::time::{Duration, Instant};

pub const MAX_SLOTS: usize = 4;
static CLONES: [AtomicUsize; MAX_SLOTS] = [AtomicUsize::new(0), AtomicUsize::new(0), AtomicUsize::new(0), AtomicUsize::new(0)];
pub static RENDER: AtomicBool = AtomicBool::new(true);
/// v0.4 emotes: a 250 ms, 0.45-unit Y hop on the remote clone (render-only, existing position writes).
static mut HOPS: [Option<Instant>; MAX_SLOTS] = [None, None, None, None];
pub fn hop(slot: u8) { if (slot as usize) < MAX_SLOTS { unsafe { (*core::ptr::addr_of_mut!(HOPS))[slot as usize] = Some(Instant::now()); } } }
pub fn hop_offset(elapsed_ms: f32) -> f32 { if !(0.0..250.0).contains(&elapsed_ms) { 0.0 } else { 0.45 * (core::f32::consts::PI * elapsed_ms / 250.0).sin() } }

struct Vis { pos: V3, yaw: f32 }
struct MainState { last_zone: i32, settle_until: Option<Instant>, vis: [Option<Vis>; MAX_SLOTS], spawn_cd: [Option<Instant>; MAX_SLOTS] }
static mut MAIN: MainState = MainState { last_zone: -1, settle_until: None, vis: [None, None, None, None], spawn_cd: [None, None, None, None] };

pub fn is_clone(p: Ptr) -> bool {
    let a = p as usize;
    a != 0 && CLONES.iter().any(|c| c.load(Ordering::Relaxed) == a)
}

unsafe fn despawn(slot: usize, why: &str) {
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
    let mut snap: [Option<PlayerState>; MAX_SLOTS] = [None; MAX_SLOTS];
    if let Ok(mut g) = net::SHARED.try_lock() {
        if let Some(s) = g.as_mut() {
            s.local = Some(st);
            s.remotes.retain(|_, (_, t)| t.elapsed() < Duration::from_secs(10));
            for (slot, (r, _)) in s.remotes.iter() { if (*slot as usize) < MAX_SLOTS && *slot != s.my_slot { snap[*slot as usize] = Some(*r); } }
        }
    } else { return; }

    if zone != m.last_zone {
        if m.last_zone != -1 { for s in 0..MAX_SLOTS { despawn(s, "zone changed"); } }
        m.last_zone = zone;
        m.settle_until = Some(Instant::now() + Duration::from_millis(1500));
    }
    let settled = m.settle_until.map(|t| Instant::now() >= t).unwrap_or(true);
    let render = RENDER.load(Ordering::Relaxed);
    let k = (dt * 12.0).clamp(0.0, 1.0);

    for slot in 0..MAX_SLOTS {
        let want = render && settled && snap[slot].map(|r| r.zone as i32 == zone).unwrap_or(false);
        let mut c = CLONES[slot].load(Ordering::Relaxed) as Ptr;
        if !c.is_null() && !game::alive(c) { CLONES[slot].store(0, Ordering::Relaxed); m.vis[slot] = None; c = core::ptr::null_mut(); }
        if !want { if !c.is_null() { despawn(slot, "peer left zone"); } continue; }
        let r = match snap[slot] { Some(r) => r, None => continue };
        let target = V3 { x: r.pos[0], y: r.pos[1], z: r.pos[2] };
        if c.is_null() {
            // Only clone while the local player is in normal walking form (no bike mesh on the clone)
            if bike || m.spawn_cd[slot].map(|t| Instant::now() < t).unwrap_or(false) { continue; }
            m.spawn_cd[slot] = Some(Instant::now() + Duration::from_secs(3));
            let nc = game::instantiate(player);
            if nc.is_null() || !game::alive(nc) || nc == player { println!("[bdsp_coop] spawn failed for slot {}", slot); continue; }
            CLONES[slot].store(nc as usize, Ordering::Relaxed);
            game::wr::<bool>(nc, off::IGNORE_PLAYER_COL, true);
            m.vis[slot] = Some(Vis { pos: target, yaw: r.yaw });
            c = nc;
            println!("[bdsp_coop] spawned slot {} in zone {}", slot, zone);
        }
        let v = m.vis[slot].get_or_insert(Vis { pos: target, yaw: r.yaw });
        let dx = target.x - v.pos.x; let dy = target.y - v.pos.y; let dz = target.z - v.pos.z;
        if dx * dx + dy * dy + dz * dz > 25.0 { v.pos = target; v.yaw = r.yaw; } else {
            v.pos = V3 { x: v.pos.x + dx * k, y: v.pos.y + dy * k, z: v.pos.z + dz * k };
            v.yaw = lerp_angle(v.yaw, r.yaw, k);
        }
        let hops = &mut *core::ptr::addr_of_mut!(HOPS);
        let lift = match hops[slot] { Some(t0) => { let ms = t0.elapsed().as_secs_f32() * 1000.0; if ms >= 250.0 { hops[slot] = None; } hop_offset(ms) } None => 0.0 };
        let shown = V3 { x: v.pos.x, y: v.pos.y + lift, z: v.pos.z };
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
        game::anim_play(c, r.anim as i32, 0.15);
    }
}
