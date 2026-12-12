//! UDP client for relay_server.py (protocol documented there). Runs on its own thread and
//! only touches plain data behind a Mutex; the Unity main thread uses try_lock and never blocks.
use std::collections::HashMap;
use std::net::UdpSocket;
use std::sync::Mutex;
use std::time::{Duration, Instant};

pub const MAGIC: &[u8; 4] = b"BDCO";
const T_HELLO: u8 = 1; const T_WELCOME: u8 = 2; const T_STATE: u8 = 3;
const T_PEER_LEFT: u8 = 5; const T_PING: u8 = 6; const T_FULL: u8 = 7;

#[derive(Clone, Copy, Default, Debug)]
pub struct PlayerState { pub zone: u16, pub anim: u8, pub flags: u8, pub pos: [f32; 3], pub yaw: f32 }
pub const F_RUN: u8 = 1; pub const F_BIKE: u8 = 2;

pub struct Shared { pub local: Option<PlayerState>, pub remotes: HashMap<u8, (PlayerState, Instant)>, pub my_slot: u8 }
pub static SHARED: Mutex<Option<Shared>> = Mutex::new(None);

pub struct Config { pub server: String, pub room: String, pub name: String, pub render: bool }

pub fn load_config() -> Option<Config> {
    let text = std::fs::read_to_string("sd:/bdsp_coop.ini")
        .or_else(|_| std::fs::read_to_string("rom:/bdsp_coop.ini")).ok()?;
    let mut map = HashMap::new();
    for line in text.lines() {
        let line = line.trim();
        if line.starts_with('#') || line.starts_with(';') || line.starts_with('[') { continue; }
        if let Some((k, v)) = line.split_once('=') { map.insert(k.trim().to_lowercase(), v.trim().to_string()); }
    }
    Some(Config {
        server: format!("{}:{}", map.get("server_ip")?, map.get("server_port").map(|s| s.as_str()).unwrap_or("27015")),
        room: map.get("room").cloned().unwrap_or_else(|| "CONN-01".into()).to_uppercase(),
        name: map.get("name").cloned().unwrap_or_else(|| "Trainer".into()),
        render: map.get("render").map(|v| v != "0").unwrap_or(true),
    })
}

fn header(t: u8, slot: u8, room: &str) -> Vec<u8> {
    let mut v = Vec::with_capacity(48);
    v.extend_from_slice(MAGIC); v.push(1); v.push(t); v.push(slot); v.push(0);
    let mut r = [0u8; 8]; for (i, b) in room.bytes().take(8).enumerate() { r[i] = b; }
    v.extend_from_slice(&r); v
}

pub fn run(cfg: Config, avatar: u8, sex: u8) {
    let sock = match UdpSocket::bind("0.0.0.0:0") { Ok(s) => s, Err(e) => { println!("[bdsp_coop] socket bind failed: {:?}", e); return; } };
    if let Err(e) = sock.connect(&cfg.server) { println!("[bdsp_coop] bad server {}: {:?}", cfg.server, e); return; }
    let _ = sock.set_read_timeout(Some(Duration::from_millis(15)));
    println!("[bdsp_coop] connecting to {} room {}", cfg.server, cfg.room);
    let mut slot: u8 = 0xFF; let mut seq: u32 = 0;
    let mut last_hello = Instant::now() - Duration::from_secs(5);
    let mut last_send = Instant::now(); let mut last_ping = Instant::now(); let mut last_rx = Instant::now();
    let mut buf = [0u8; 512];
    loop {
        let now = Instant::now();
        if slot != 0xFF && now - last_rx > Duration::from_secs(12) { println!("[bdsp_coop] relay timeout, rejoining"); slot = 0xFF; }
        if slot == 0xFF && now - last_hello > Duration::from_secs(1) {
            let mut p = header(T_HELLO, 0xFF, &cfg.room);
            let mut name = [0u8; 16]; for (i, b) in cfg.name.bytes().take(16).enumerate() { name[i] = b; }
            p.extend_from_slice(&name); p.push(avatar); p.push(sex);
            let _ = sock.send(&p); last_hello = now;
        }
        if slot != 0xFF && now - last_send > Duration::from_millis(50) {
            let st = SHARED.lock().ok().and_then(|g| g.as_ref().and_then(|s| s.local));
            if let Some(st) = st {
                let mut p = header(T_STATE, slot, &cfg.room);
                p.extend_from_slice(&seq.to_le_bytes()); p.extend_from_slice(&st.zone.to_le_bytes());
                p.push(st.anim); p.push(st.flags);
                for f in [st.pos[0], st.pos[1], st.pos[2], st.yaw] { p.extend_from_slice(&f.to_le_bytes()); }
                let _ = sock.send(&p); seq = seq.wrapping_add(1);
            }
            last_send = now;
        }
        if slot != 0xFF && now - last_ping > Duration::from_secs(3) { let _ = sock.send(&header(T_PING, slot, &cfg.room)); last_ping = now; }
        if let Ok(n) = sock.recv(&mut buf) {
            if n >= 16 && &buf[0..4] == MAGIC {
                last_rx = now;
                let (t, from) = (buf[5], buf[6]); let body = &buf[16..n];
                match t {
                    T_WELCOME if !body.is_empty() => {
                        slot = body[0];
                        if let Ok(mut g) = SHARED.lock() { if let Some(s) = g.as_mut() { s.my_slot = slot; } }
                        println!("[bdsp_coop] joined room {} as slot {}", cfg.room, slot);
                    }
                    T_FULL => println!("[bdsp_coop] room {} is full", cfg.room),
                    T_STATE if body.len() >= 24 && from != slot => {
                        let f = |o: usize| f32::from_le_bytes([body[o], body[o + 1], body[o + 2], body[o + 3]]);
                        let st = PlayerState { zone: u16::from_le_bytes([body[4], body[5]]), anim: body[6], flags: body[7],
                                               pos: [f(8), f(12), f(16)], yaw: f(20) };
                        let ok = st.pos.iter().all(|v| v.is_finite() && v.abs() < 100000.0) && st.yaw.is_finite();
                        if ok { if let Ok(mut g) = SHARED.lock() { if let Some(s) = g.as_mut() {
                            if !s.remotes.contains_key(&from) { println!("[bdsp_coop] peer slot {} online", from); }
                            s.remotes.insert(from, (st, now));
                        } } }
                    }
                    T_PEER_LEFT if !body.is_empty() => {
                        if let Ok(mut g) = SHARED.lock() { if let Some(s) = g.as_mut() { s.remotes.remove(&body[0]); } }
                        println!("[bdsp_coop] peer slot {} left", body[0]);
                    }
                    _ => {}
                }
            }
        }
    }
}
