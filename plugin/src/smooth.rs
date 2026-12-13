//! v0.4.1 pure math (no game / skyline dependencies, so it is unit-tested on the host:
//! rustc --edition 2018 --test plugin/src/smooth.rs). Used by remote.rs (smoothing, animation gating)
//! and net.rs (STATE send cadence, packet ordering).
#![allow(dead_code)]
use std::time::{Duration, Instant};

/// Fastest speed (world units / s) a remote avatar may be extrapolated or smoothed at. Walking/running/cycling
/// is far below this; anything above is a warp/teleport and must never launch the clone.
pub const MAX_SPEED: f32 = 20.0;
/// How long after the newest packet we keep extrapolating (seconds). Beyond this the clone just holds still.
pub const EXTRAP_MAX: f32 = 0.10;
/// Distance (units) between two samples (or clone and target) above which we snap instead of glide.
pub const SNAP_DIST: f32 = 5.0;
/// Frame-rate independent smoothing rate: k = 1 - exp(-SMOOTH_RATE * dt).
pub const SMOOTH_RATE: f32 = 18.0;

pub fn smooth_k(dt: f32) -> f32 { 1.0 - (-SMOOTH_RATE * dt.clamp(0.0, 0.25)).exp() }

fn sub(a: [f32; 3], b: [f32; 3]) -> [f32; 3] { [a[0] - b[0], a[1] - b[1], a[2] - b[2]] }
fn len(a: [f32; 3]) -> f32 { (a[0] * a[0] + a[1] * a[1] + a[2] * a[2]).sqrt() }
fn dot(a: [f32; 3], b: [f32; 3]) -> f32 { a[0] * b[0] + a[1] * b[1] + a[2] * b[2] }

/// Per-remote-player position track: last network sample, estimated velocity and the displayed position.
#[derive(Clone, Copy, Debug)]
pub struct Track { pub sample: [f32; 3], pub vel: [f32; 3], pub shown: [f32; 3] }

impl Track {
    pub fn new(pos: [f32; 3]) -> Track { Track { sample: pos, vel: [0.0; 3], shown: pos } }

    /// A newer packet arrived. dt_sample = seconds between this packet's arrival and the previous one's.
    /// Velocity = (new - prev) / dt, dt floored (burst arrivals must not spike) and speed capped.
    pub fn on_sample(&mut self, pos: [f32; 3], dt_sample: f32) {
        let d = sub(pos, self.sample);
        let dist = len(d);
        self.sample = pos;
        if !(dist <= SNAP_DIST) { self.vel = [0.0; 3]; return; } // teleport/warp (or NaN): no launch
        let dt = dt_sample.clamp(0.016, 0.25);
        let mut raw = [d[0] / dt, d[1] / dt, d[2] / dt];
        let sp = len(raw);
        if sp < 0.05 { self.vel = [0.0; 3]; return; } // standing still: stop extrapolating immediately (no overshoot)
        if sp > MAX_SPEED { let s = MAX_SPEED / sp; raw = [raw[0] * s, raw[1] * s, raw[2] * s]; }
        for i in 0..3 { self.vel[i] = self.vel[i] * 0.4 + raw[i] * 0.6; }
    }

    /// Bounded dead-reckoning target, age = seconds since the newest sample arrived.
    pub fn target(&self, age: f32) -> [f32; 3] {
        let a = if age.is_finite() { age.clamp(0.0, EXTRAP_MAX) } else { 0.0 };
        [self.sample[0] + self.vel[0] * a, self.sample[1] + self.vel[1] * a, self.sample[2] + self.vel[2] * a]
    }

    /// Advance the displayed position toward the target. Returns true if it snapped (teleport).
    pub fn step(&mut self, age: f32, dt: f32) -> bool {
        let t = self.target(age);
        let d = sub(t, self.shown);
        if !(len(d) <= SNAP_DIST) { self.shown = t; return true; }
        // While the peer is moving never slide backwards along its direction of travel (late packet / jitter).
        if len(self.vel) > 0.5 && dot(d, self.vel) < 0.0 { return false; }
        let k = smooth_k(dt);
        for i in 0..3 { self.shown[i] += d[i] * k; }
        false
    }
}

/// Animation gating: true (and remember it) only when the animation index actually changed, so
/// AnimationPlayer::Play is not re-issued (restarting / cross-fading the clip) every frame.
pub fn anim_changed(last: &mut Option<u8>, new: u8) -> bool {
    if *last == Some(new) { false } else { *last = Some(new); true }
}

/// STATE send cadence: ~50 Hz cap while position/yaw/anim/flags/zone change, 100 ms heartbeat when idle.
pub const STATE_MOVING_MS: u64 = 20;
pub const STATE_IDLE_MS: u64 = 100;
pub fn state_interval(changed: bool) -> Duration { Duration::from_millis(if changed { STATE_MOVING_MS } else { STATE_IDLE_MS }) }
/// Compare the state we last sent with the current one (zone, anim, flags, pos, yaw).
pub fn state_changed(prev: Option<(u16, u8, u8, [f32; 3], f32)>, cur: (u16, u8, u8, [f32; 3], f32)) -> bool {
    match prev {
        None => true,
        Some(p) => p.0 != cur.0 || p.1 != cur.1 || p.2 != cur.2
            || (0..3).any(|i| (p.3[i] - cur.3[i]).abs() > 1e-4) || (p.4 - cur.4).abs() > 1e-3,
    }
}

/// Drop late/reordered UDP STATE packets (they made avatars twitch backwards). A peer that restarted
/// (seq reset) or went quiet for 2 s is accepted again immediately. Wrap-safe (signed 32-bit difference).
pub fn state_is_newer(prev: Option<(u32, Instant)>, seq: u32, now: Instant) -> bool {
    match prev {
        None => true,
        Some((p, t)) => now.saturating_duration_since(t) > Duration::from_secs(2) || seq < 64 || (seq.wrapping_sub(p) as i32) > 0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Simulate a peer walking along +x at v u/s, sending a STATE every `send_dt` s with the given arrival jitter,
    /// rendered at `fps`. Returns the displayed x for every frame.
    fn simulate(v: f32, send_dt: f32, fps: f32, jitter: &dyn Fn(usize) -> f32, walk_s: f32, total_s: f32) -> (Vec<f32>, f32) {
        let mut tr = Track::new([0.0, 0.0, 0.0]);
        let dt = 1.0 / fps;
        let mut shown = Vec::new();
        // packet n is sent at n*send_dt (position = v*min(t, walk_s)) and arrives at n*send_dt + 0.05 + jitter(n), kept in order.
        let n_pk = (total_s / send_dt) as usize;
        let mut arrivals: Vec<(f32, f32)> = Vec::new();
        let mut last = 0.0f32;
        for n in 0..n_pk {
            let ts = n as f32 * send_dt;
            let a = (ts + 0.05 + jitter(n)).max(last + 0.001); last = a;
            arrivals.push((a, v * ts.min(walk_s)));
        }
        let (mut next, mut t, mut last_rx) = (0usize, 0.0f32, 0.0f32);
        let mut final_x = 0.0;
        while t < total_s {
            while next < arrivals.len() && arrivals[next].0 <= t {
                let (a, x) = arrivals[next];
                tr.on_sample([x, 0.0, 0.0], a - last_rx); last_rx = a; next += 1;
                final_x = x;
            }
            tr.step(t - last_rx, dt);
            shown.push(tr.shown[0]);
            t += dt;
        }
        (shown, final_x)
    }

    #[test]
    fn smooth_monotonic_no_overshoot_ideal_network() {
        let (s, fin) = simulate(4.0, 1.0 / 30.0, 30.0, &|_| 0.0, 3.0, 5.0);
        for w in s.windows(2) { assert!(w[1] >= w[0] - 1e-6, "went backwards: {} -> {}", w[0], w[1]); }
        assert!(s.iter().all(|x| *x <= fin + 1e-3), "overshot final {}", fin);
        assert!((s.last().unwrap() - fin).abs() < 0.01, "did not settle: {} vs {}", s.last().unwrap(), fin);
        // no stutter: while walking, per-frame step stays near v*dt (4/30 = 0.133)
        let mid: Vec<f32> = s.windows(2).skip(30).take(30).map(|w| w[1] - w[0]).collect();
        let (mn, mx) = (mid.iter().cloned().fold(f32::MAX, f32::min), mid.iter().cloned().fold(f32::MIN, f32::max));
        assert!(mn > 0.08 && mx < 0.19, "uneven steps {}..{}", mn, mx);
    }

    #[test]
    fn jittery_wan_stays_monotonic_and_bounded() {
        // +/- 40 ms deterministic jitter. While the peer walks the clone never moves backwards; after the peer
        // stops, the (bounded) dead-reckoning overshoot settles back in ONE direction (no oscillation/flicker).
        let j = |n: usize| (((n * 7919) % 17) as f32 / 16.0 - 0.5) * 0.08;
        for (v, sdt, fps) in [(4.0f32, 0.02f32, 60.0f32), (8.0, 1.0 / 30.0, 30.0), (4.0, 0.05, 60.0)] {
            let (s, fin) = simulate(v, sdt, fps, &j, 3.0, 5.0);
            let walk_frames = ((3.0 + 0.2) * fps) as usize; // walking + max network delay
            let peak = s.iter().cloned().enumerate().fold((0usize, f32::MIN), |a, (i, x)| if x > a.1 { (i, x) } else { a });
            for w in s[..peak.0.min(walk_frames)].windows(2) { assert!(w[1] >= w[0] - 1e-6, "backwards while walking at v={}: {} -> {}", v, w[0], w[1]); }
            let over = peak.1 - fin;
            assert!(over <= v * EXTRAP_MAX * 0.8, "overshoot {} too large at v={}", over, v);
            // after the peak: monotonically non-increasing (single settle), converges exactly
            for w in s[peak.0..].windows(2) { assert!(w[1] <= w[0] + 1e-6, "oscillation after stop at v={}: {} -> {}", v, w[0], w[1]); }
            assert!((s.last().unwrap() - fin).abs() < 0.01);
        }
    }

    #[test]
    fn stall_then_resume_does_not_freeze_then_jump() {
        // 300 ms gap in packets: clone extrapolates at most EXTRAP_MAX then holds, then glides (no teleport snap).
        let mut tr = Track::new([0.0; 3]);
        let mut t_rx = 0.0;
        for n in 1..=10 { let x = n as f32 * 0.133; tr.on_sample([x, 0.0, 0.0], 0.033); t_rx = n as f32 * 0.033; for _ in 0..2 { tr.step(0.0, 1.0 / 60.0); } }
        let before = tr.shown[0];
        let mut x_max = before;
        for f in 0..18 { let age = f as f32 / 60.0; tr.step(age, 1.0 / 60.0); x_max = x_max.max(tr.shown[0]); }
        assert!(x_max - tr.sample[0] <= 4.0 * EXTRAP_MAX + 1e-3, "extrapolated too far: {}", x_max - tr.sample[0]);
        let _ = t_rx;
        // resume: next sample ~0.4 unit ahead -> glide, never snap
        tr.on_sample([tr.sample[0] + 0.4, 0.0, 0.0], 0.3);
        let snapped = tr.step(0.0, 1.0 / 60.0);
        assert!(!snapped);
    }

    #[test]
    fn teleport_snaps_and_never_launches() {
        let mut tr = Track::new([0.0; 3]);
        for n in 1..=5 { tr.on_sample([n as f32 * 0.13, 0.0, 0.0], 0.033); }
        assert!(len(tr.vel) > 3.0);
        tr.on_sample([100.0, 0.0, 0.0], 0.033); // warp
        assert_eq!(tr.vel, [0.0; 3]);
        assert!(tr.step(0.0, 1.0 / 30.0)); // snapped
        assert_eq!(tr.shown, [100.0, 0.0, 0.0]);
        for f in 0..30 { tr.step(f as f32 / 60.0, 1.0 / 60.0); }
        assert!((tr.shown[0] - 100.0).abs() < 1e-3);
        // NaN sample cannot poison the track
        tr.on_sample([f32::NAN, 0.0, 0.0], 0.033);
        assert_eq!(tr.vel, [0.0; 3]);
    }

    #[test]
    fn velocity_is_capped_and_burst_arrivals_do_not_spike() {
        let mut tr = Track::new([0.0; 3]);
        tr.on_sample([2.0, 0.0, 0.0], 0.0001); // 2 units "instantly" (burst): floor dt 16 ms then cap
        assert!(len(tr.vel) <= MAX_SPEED + 1e-3);
        let t = tr.target(10.0); // huge age is bounded by EXTRAP_MAX
        assert!(t[0] - tr.sample[0] <= MAX_SPEED * EXTRAP_MAX + 1e-3);
        tr.on_sample([2.0, 0.0, 0.0], 0.033); // stopped
        assert_eq!(tr.vel, [0.0; 3]);
        assert_eq!(tr.target(1.0), [2.0, 0.0, 0.0]);
    }

    #[test]
    fn smoothing_is_frame_rate_independent() {
        let run = |fps: f32| { let mut t = Track::new([0.0; 3]); t.sample = [1.0, 0.0, 0.0]; let n = (fps * 0.1) as usize; for _ in 0..n { t.step(0.0, 1.0 / fps); } t.shown[0] };
        let (a, b, c) = (run(30.0), run(60.0), run(144.0));
        assert!((a - b).abs() < 0.01 && (b - c).abs() < 0.01, "{} {} {}", a, b, c);
        assert!((smooth_k(1.0 / 60.0) - (1.0 - (-0.3f32).exp())).abs() < 1e-6);
    }

    #[test]
    fn anim_play_only_on_change() {
        let mut last = None;
        let calls: Vec<bool> = [3u8, 3, 3, 3, 5, 5, 3, 3].iter().map(|a| anim_changed(&mut last, *a)).collect();
        assert_eq!(calls, vec![true, false, false, false, true, false, true, false]);
        last = None; // respawn / despawn resets
        assert!(anim_changed(&mut last, 3));
    }

    #[test]
    fn state_cadence() {
        let a = (411u16, 1u8, 0u8, [1.0, 2.0, 3.0], 90.0f32);
        assert!(state_changed(None, a));
        assert!(!state_changed(Some(a), a));
        assert!(state_changed(Some(a), (411, 1, 0, [1.01, 2.0, 3.0], 90.0)));
        assert!(state_changed(Some(a), (411, 2, 0, [1.0, 2.0, 3.0], 90.0)));
        assert!(state_changed(Some(a), (412, 1, 0, [1.0, 2.0, 3.0], 90.0)));
        assert!(state_changed(Some(a), (411, 1, 0, [1.0, 2.0, 3.0], 91.0)));
        assert_eq!(state_interval(true), Duration::from_millis(20));
        assert_eq!(state_interval(false), Duration::from_millis(100));
    }

    #[test]
    fn state_is_newer_wrap_restart_reorder() {
        let t0 = Instant::now(); let t1 = t0 + Duration::from_millis(30);
        assert!(state_is_newer(None, 500, t1));
        assert!(state_is_newer(Some((100, t0)), 101, t1));
        assert!(!state_is_newer(Some((100, t0)), 100, t1)); // duplicate
        assert!(!state_is_newer(Some((100, t0)), 99, t1));  // reordered
        assert!(state_is_newer(Some((u32::MAX - 1, t0)), 2, t1)); // wrap
        assert!(state_is_newer(Some((u32::MAX - 1, t0)), u32::MAX, t1));
        assert!(!state_is_newer(Some((5000, t0)), 4990, t1));
        assert!(state_is_newer(Some((5000, t0)), 3, t1)); // peer restart
        assert!(state_is_newer(Some((5000, t0)), 4000, t0 + Duration::from_secs(3))); // quiet 3 s
        // a long session of in-order packets is never dropped
        let mut p = Some((0u32, t0)); let mut now = t0;
        for s in 1..20000u32 { now += Duration::from_millis(20); assert!(state_is_newer(p, s, now)); p = Some((s, now)); }
    }
}
