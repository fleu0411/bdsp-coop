//! UDP client for relay_server.py (protocol v2, documented there and in DESIGN_AND_STATUS.md).
//! Runs on its own thread and only touches plain data behind a Mutex; the Unity main thread
//! uses try_lock and never blocks.
use std::collections::HashMap;
use std::net::UdpSocket;
use std::sync::Mutex;
use std::time::{Duration, Instant};
use crate::smooth;

pub const MAGIC: &[u8; 4] = b"BDCO";
pub const VER: u8 = 2;
const T_HELLO: u8 = 1; const T_WELCOME: u8 = 2; const T_STATE: u8 = 3;
const T_PEER_LEFT: u8 = 5; const T_PING: u8 = 6; const T_FULL: u8 = 7;
const T_PARTY: u8 = 8; const T_STATUS: u8 = 9; const T_GIFT: u8 = 10; const T_GIFT_ACK: u8 = 11;
const T_TRADE_REQ: u8 = 12; const T_TRADE_DATA: u8 = 13; const T_TRADE_COMMIT: u8 = 14; const T_TRADE_ACK: u8 = 15;
const T_WARP: u8 = 16; const T_WARP_ACK: u8 = 17;
// v0.4 (type 20 = companion JSON, never sent to games)
const T_BOX_REQ: u8 = 18; const T_BOX_DATA: u8 = 19; const T_BOX_REMOVE: u8 = 21; const T_BOX_ADD: u8 = 22; const T_BOX_ACK: u8 = 23;
const T_DEX: u8 = 24; const T_DEX_SYNC: u8 = 25; const T_EMOTE: u8 = 26;
// v0.5.0: PvP team fetch (relay asks a game for its live party as .pb8, one TEAM_DATA per slot)
const T_TEAM_REQ: u8 = 27; const T_TEAM_DATA: u8 = 28;
pub const DEX_N: usize = crate::game::DEX_MAX;
use std::sync::atomic::{AtomicBool, Ordering};
pub static FEAT_BOX: AtomicBool = AtomicBool::new(false);
pub static FEAT_DEX: AtomicBool = AtomicBool::new(false);
pub static FEAT_AURA: AtomicBool = AtomicBool::new(false);
pub static FEAT_EMOTES: AtomicBool = AtomicBool::new(false);
pub static FEAT_BALLOONS: AtomicBool = AtomicBool::new(false);
pub static FEAT_FOLLOWER: AtomicBool = AtomicBool::new(true);
const FULL: usize = crate::game::FULL_SIZE;
/// v0.4.1: client rejoins if the relay has been silent this long (relay TIMEOUT is 45 s; PING every 3 s keeps both sides alive).
const RELAY_SILENCE_SECS: u64 = 50;

#[derive(Clone, Copy, Default, Debug)]
pub struct PlayerState { pub zone: u16, pub anim: u8, pub flags: u8, pub pos: [f32; 3], pub yaw: f32 }
pub const F_RUN: u8 = 1; pub const F_BIKE: u8 = 2;

#[derive(Clone, Copy, Default, Debug, PartialEq)]
pub struct PartyEntry { pub species: u16, pub form: u16, pub level: u8, pub flags: u8, pub item: u16, pub hp: u16, pub maxhp: u16, pub pid: u32 }
#[derive(Clone, Copy, Default, Debug, PartialEq)]
pub struct Status { pub money: u32, pub badges: u8, pub sex: u8, pub fashion: u8, pub flags: u8, pub zone: u16, pub pos: [f32; 3] }

pub enum Cmd {
    Gift { id: u32, kind: u8, item: u16, amount: u32 },
    TradeReq { id: u32, idx: u8, expect_pid: u32 },
    TradeCommit { id: u32, idx: u8, expect_pid: u32, data: Box<[u8; FULL]> },
    Warp { id: u32, zone: u16, pos: [f32; 3] },
    BoxReq { id: u32, idx: u8, expect_pid: u32 },
    BoxRemove { id: u32, idx: u8, pid: u32 },
    BoxAdd { id: u32, pid: u32, data: Box<[u8; FULL]> },
    TeamReq { id: u32 },
}
pub enum Reply {
    GiftAck { id: u32, status: u8, kind: u8, item: u16, amount: u32 },
    TradeData { id: u32, idx: u8, status: u8, species: u16, pid: u32, data: Box<[u8; FULL]> },
    TradeAck { id: u32, idx: u8, status: u8, new_pid: u32 },
    WarpAck { id: u32, status: u8 },
    BoxData { id: u32, idx: u8, status: u8, species: u16, pid: u32, data: Box<[u8; FULL]> },
    BoxAck { id: u32, op: u8, status: u8, pid: u32 },
    TeamData { id: u32, idx: u8, status: u8, count: u8, species: u16, pid: u32, data: Box<[u8; FULL]> },
}

pub struct Shared {
    pub local: Option<PlayerState>, pub remotes: HashMap<u8, (PlayerState, Instant)>, pub my_slot: u8,
    pub status: Option<Status>, pub party: Option<([PartyEntry; 6], u8, u8)>,
    pub cmds: Vec<Cmd>, pub replies: Vec<Reply>,
    /// v0.4: local dex snapshot to send, union from the relay to apply, emote hops per slot.
    pub dex_out: Option<Box<[u8; DEX_N]>>, pub dex_in: Option<Box<[u8; DEX_N]>>, pub hops: Vec<(u8, u8)>,
}
impl Shared {
    pub fn new() -> Shared { Shared { local: None, remotes: HashMap::new(), my_slot: 0xFF, status: None, party: None, cmds: Vec::new(), replies: Vec::new(), dex_out: None, dex_in: None, hops: Vec::new() } }
}
pub static SHARED: Mutex<Option<Shared>> = Mutex::new(None);

pub struct Config { pub server: String, pub room: String, pub name: String, pub render: bool, pub gifts: bool, pub trades: bool, pub warp: bool,
                   pub shared_box: bool, pub shared_dex: bool, pub aura: bool, pub emotes: bool,
                   pub balloons: bool, pub follower: bool, pub pvp: bool }

pub fn load_config() -> Option<Config> {
    // v0.3.4: never touch "sd:" unless our mount succeeded (unmounted sd: => game abort).
    let sd = if crate::sdmount::ok() { std::fs::read_to_string("sd:/bdsp_coop.ini") } else { Err(std::io::Error::from(std::io::ErrorKind::NotFound)) };
    let (text, src) = match sd {
        Ok(t) => (t, "sd:/bdsp_coop.ini"),
        Err(_) => (std::fs::read_to_string("rom:/bdsp_coop.ini").ok()?, "rom:/bdsp_coop.ini"),
    };
    println!("[bdsp_coop] config loaded from {}", src);
    let mut map = HashMap::new();
    for line in text.lines() {
        let line = line.trim();
        if line.starts_with('#') || line.starts_with(';') || line.starts_with('[') { continue; }
        if let Some((k, v)) = line.split_once('=') { map.insert(k.trim().to_lowercase(), v.trim().to_string()); }
    }
    let on = |k: &str| map.get(k).map(|v| v != "0").unwrap_or(true);
    Some(Config {
        server: format!("{}:{}", map.get("server_ip")?, map.get("server_port").map(|s| s.as_str()).unwrap_or("27015")),
        room: map.get("room").cloned().unwrap_or_else(|| "CONN-01".into()).to_uppercase(),
        name: map.get("name").cloned().unwrap_or_else(|| "Trainer".into()),
        render: on("render"), gifts: on("gifts"), trades: on("trades"), warp: on("warp"),
        shared_box: on("shared_box"), shared_dex: on("shared_dex"), aura: on("aura"), emotes: on("emotes"),
        balloons: on("balloons"), follower: on("follower"), pvp: on("pvp"),
    })
}

fn header(t: u8, slot: u8, room: &str) -> Vec<u8> {
    let mut v = Vec::with_capacity(400);
    v.extend_from_slice(MAGIC); v.push(VER); v.push(t); v.push(slot); v.push(0);
    let mut r = [0u8; 8]; for (i, b) in room.bytes().take(8).enumerate() { r[i] = b; }
    v.extend_from_slice(&r); v
}
fn u16at(b: &[u8], o: usize) -> u16 { u16::from_le_bytes([b[o], b[o + 1]]) }
fn u32at(b: &[u8], o: usize) -> u32 { u32::from_le_bytes([b[o], b[o + 1], b[o + 2], b[o + 3]]) }
fn f32at(b: &[u8], o: usize) -> f32 { f32::from_le_bytes([b[o], b[o + 1], b[o + 2], b[o + 3]]) }

fn encode_reply(r: &Reply, slot: u8, room: &str) -> Vec<u8> {
    match r {
        Reply::GiftAck { id, status, kind, item, amount } => {
            let mut p = header(T_GIFT_ACK, slot, room);
            p.extend_from_slice(&id.to_le_bytes()); p.push(*status); p.push(*kind); p.extend_from_slice(&item.to_le_bytes()); p.extend_from_slice(&amount.to_le_bytes()); p
        }
        Reply::TradeData { id, idx, status, species, pid, data } => {
            let mut p = header(T_TRADE_DATA, slot, room);
            p.extend_from_slice(&id.to_le_bytes()); p.push(*idx); p.push(*status); p.extend_from_slice(&species.to_le_bytes());
            p.extend_from_slice(&pid.to_le_bytes()); p.extend_from_slice(&data[..]); p
        }
        Reply::TradeAck { id, idx, status, new_pid } => {
            let mut p = header(T_TRADE_ACK, slot, room);
            p.extend_from_slice(&id.to_le_bytes()); p.push(*idx); p.push(*status); p.extend_from_slice(&[0, 0]); p.extend_from_slice(&new_pid.to_le_bytes()); p
        }
        Reply::WarpAck { id, status } => {
            let mut p = header(T_WARP_ACK, slot, room);
            p.extend_from_slice(&id.to_le_bytes()); p.push(*status); p.extend_from_slice(&[0, 0, 0]); p
        }
        Reply::BoxData { id, idx, status, species, pid, data } => {
            let mut p = header(T_BOX_DATA, slot, room);
            p.extend_from_slice(&id.to_le_bytes()); p.push(*idx); p.push(*status); p.extend_from_slice(&species.to_le_bytes());
            p.extend_from_slice(&pid.to_le_bytes()); p.extend_from_slice(&data[..]); p
        }
        Reply::BoxAck { id, op, status, pid } => {
            let mut p = header(T_BOX_ACK, slot, room);
            p.extend_from_slice(&id.to_le_bytes()); p.push(*op); p.push(*status); p.extend_from_slice(&[0, 0]); p.extend_from_slice(&pid.to_le_bytes()); p
        }
        Reply::TeamData { id, idx, status, count, species, pid, data } => {
            let mut p = header(T_TEAM_DATA, slot, room);
            p.extend_from_slice(&id.to_le_bytes()); p.push(*idx); p.push(*status); p.push(*count); p.push(0);
            p.extend_from_slice(&species.to_le_bytes()); p.extend_from_slice(&[0, 0]); p.extend_from_slice(&pid.to_le_bytes()); p.extend_from_slice(&data[..]); p
        }
    }
}

fn push_cmd(c: Cmd) { if let Ok(mut g) = SHARED.lock() { if let Some(s) = g.as_mut() { if s.cmds.len() < 16 { s.cmds.push(c); } } } }

/// v0.3.3: no network thread. Skyline-rs std threads go through the game's pthread layer, whose ideal
/// core could not be verified for BDSP (cores 0-2 only). So the client is a non-blocking socket that
/// the main thread pumps once per frame from the real player's OnUpdate (after coop::tick).
pub struct Client {
    sock: UdpSocket, cfg: Config, avatar: u8, sex: u8, slot: u8, seq: u32,
    last_hello: Instant, last_send: Instant, last_ping: Instant, last_rx: Instant,
    last_party: Option<([PartyEntry; 6], u8, u8)>, last_status: Option<Status>, last_info: Instant, buf: [u8; 1024],
    seqs: HashMap<u8, (u32, Instant)>,
    /// v0.4.1: STATE cadence (20 ms while moving / 100 ms idle heartbeat), last STATE content sent, and keep-alive bookkeeping.
    last_state: Instant, last_sent: Option<(u16, u8, u8, [f32; 3], f32)>, field_seen: bool, last_full: Instant,
}
static mut CLIENT: Option<Client> = None;

pub fn start(cfg: Config, avatar: u8, sex: u8) -> bool {
    let sock = match UdpSocket::bind("0.0.0.0:0") { Ok(s) => s, Err(e) => { println!("[bdsp_coop] socket bind failed: {:?}", e); return false; } };
    if let Err(e) = sock.connect(&cfg.server) { println!("[bdsp_coop] bad server {}: {:?}", cfg.server, e); return false; }
    if let Err(e) = sock.set_nonblocking(true) { println!("[bdsp_coop] set_nonblocking failed: {:?}", e); return false; }
    println!("[bdsp_coop] connecting to {} room {} (main-thread pump, no extra threads)", cfg.server, cfg.room);
    FEAT_BOX.store(cfg.shared_box, Ordering::Relaxed); FEAT_DEX.store(cfg.shared_dex, Ordering::Relaxed);
    FEAT_AURA.store(cfg.aura, Ordering::Relaxed); FEAT_EMOTES.store(cfg.emotes, Ordering::Relaxed);
    FEAT_BALLOONS.store(cfg.balloons, Ordering::Relaxed); FEAT_FOLLOWER.store(cfg.follower, Ordering::Relaxed);
    println!("[bdsp_coop] v0.5 features: balloons={} follower={} pvp={}", cfg.balloons, cfg.follower, cfg.pvp);
    println!("[bdsp_coop] v0.4 features: shared_box={} shared_dex={} aura={} emotes={}", cfg.shared_box, cfg.shared_dex, cfg.aura, cfg.emotes);
    let now = Instant::now();
    unsafe { *core::ptr::addr_of_mut!(CLIENT) = Some(Client { sock, cfg, avatar, sex, slot: 0xFF, seq: 0, last_hello: now - Duration::from_secs(5),
        last_send: now, last_ping: now, last_rx: now, last_party: None, last_status: None, last_info: now - Duration::from_secs(5), buf: [0u8; 1024], seqs: HashMap::new(),
        last_state: now - Duration::from_secs(5), last_sent: None, field_seen: false, last_full: now }); }
    true
}

/// Main thread only (called once per frame from FieldPlayerEntity::OnUpdate): full pump (STATE, party, status, dex, replies).
pub fn pump() {
    unsafe { if let Some(c) = (*core::ptr::addr_of_mut!(CLIENT)).as_mut() { c.field_seen = true; c.last_full = Instant::now(); c.step(true); } }
}

/// v0.4.1: keep-alive from an always-running per-frame hook (Sequencer::Update). Never touches the game: only
/// receives, answers HELLO/timeouts and sends PING. Does nothing before the first overworld frame (so boot/title are
/// untouched) and while the full pump is running (overworld).
pub fn pump_light() {
    unsafe { if let Some(c) = (*core::ptr::addr_of_mut!(CLIENT)).as_mut() {
        if c.field_seen && c.last_full.elapsed() > Duration::from_millis(250) { c.step(false); }
    } }
}

impl Client {
    fn step(&mut self, full: bool) {
        let (cfg, avatar, sex, sock) = (&self.cfg, self.avatar, self.sex, &self.sock);
        let (mut slot, mut seq, mut last_hello, mut last_send, mut last_ping, mut last_rx) = (self.slot, self.seq, self.last_hello, self.last_send, self.last_ping, self.last_rx);
        let (mut last_party, mut last_status, mut last_info) = (self.last_party, self.last_status, self.last_info);
        let (mut last_state, mut last_sent) = (self.last_state, self.last_sent);
        let buf = &mut self.buf;
        let seqs = &mut self.seqs;
        {
        let now = Instant::now();
        if slot != 0xFF && now - last_rx > Duration::from_secs(RELAY_SILENCE_SECS) { println!("[bdsp_coop] relay timeout, rejoining"); slot = 0xFF; }
        if slot == 0xFF && now - last_hello > Duration::from_secs(1) && (full || self.field_seen) {
            let mut p = header(T_HELLO, 0xFF, &cfg.room);
            let mut name = [0u8; 16]; for (i, b) in cfg.name.bytes().take(16).enumerate() { name[i] = b; }
            p.extend_from_slice(&name); p.push(avatar); p.push(sex); p.push(0); // role 0 = game client
            let _ = sock.send(&p); last_hello = now;
        }
        // v0.4.1: STATE goes out at up to ~50 Hz (20 ms) while pos/yaw/anim/flags/zone change, else a 100 ms heartbeat.
        // Party / status / dex / replies keep their 50 ms cadence below.
        if full && slot != 0xFF {
            let local = match SHARED.lock() { Ok(g) => g.as_ref().and_then(|s| s.local), Err(_) => None };
            if let Some(st) = local {
                let cur = (st.zone, st.anim, st.flags, st.pos, st.yaw);
                if now - last_state >= smooth::state_interval(smooth::state_changed(last_sent, cur)) {
                    let mut p = header(T_STATE, slot, &cfg.room);
                    p.extend_from_slice(&seq.to_le_bytes()); p.extend_from_slice(&st.zone.to_le_bytes());
                    p.push(st.anim); p.push(st.flags);
                    for f in [st.pos[0], st.pos[1], st.pos[2], st.yaw] { p.extend_from_slice(&f.to_le_bytes()); }
                    let _ = sock.send(&p); seq = seq.wrapping_add(1);
                    last_state = now; last_sent = Some(cur);
                }
            }
        }
        if full && slot != 0xFF && now - last_send > Duration::from_millis(50) {
            let (party, status, replies, dex) = match SHARED.lock() {
                Ok(mut g) => match g.as_mut() { Some(s) => (s.party, s.status, std::mem::take(&mut s.replies), s.dex_out.take()), None => (None, None, Vec::new(), None) },
                Err(_) => (None, None, Vec::new(), None),
            };
            if let Some(d) = dex { let mut p = header(T_DEX, slot, &cfg.room); p.extend_from_slice(&d[..]); let _ = sock.send(&p); }
            let resend = now - last_info > Duration::from_secs(2);
            if let Some(pt) = party { if resend || last_party != Some(pt) {
                let mut p = header(T_PARTY, slot, &cfg.room);
                p.push(pt.1); p.push(pt.2);
                for e in pt.0.iter() {
                    p.extend_from_slice(&e.species.to_le_bytes()); p.extend_from_slice(&e.form.to_le_bytes()); p.push(e.level); p.push(e.flags);
                    p.extend_from_slice(&e.item.to_le_bytes()); p.extend_from_slice(&e.hp.to_le_bytes()); p.extend_from_slice(&e.maxhp.to_le_bytes());
                    p.extend_from_slice(&e.pid.to_le_bytes());
                }
                let _ = sock.send(&p); last_party = Some(pt);
            } }
            if let Some(s) = status { if resend || last_status != Some(s) {
                let mut p = header(T_STATUS, slot, &cfg.room);
                p.extend_from_slice(&s.money.to_le_bytes()); p.push(s.badges); p.push(s.sex); p.push(s.fashion); p.push(s.flags);
                p.extend_from_slice(&s.zone.to_le_bytes()); p.extend_from_slice(&[0, 0]);
                for f in s.pos { p.extend_from_slice(&f.to_le_bytes()); }
                let _ = sock.send(&p); last_status = Some(s);
            } }
            if resend { last_info = now; }
            for r in replies.iter() { let _ = sock.send(&encode_reply(r, slot, &cfg.room)); }
            last_send = now;
        }
        if slot != 0xFF && now - last_ping > Duration::from_secs(3) { let _ = sock.send(&header(T_PING, slot, &cfg.room)); last_ping = now; }
        while let Ok(n) = sock.recv(&mut buf[..]) {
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
                        let st = PlayerState { zone: u16at(body, 4), anim: body[6], flags: body[7], pos: [f32at(body, 8), f32at(body, 12), f32at(body, 16)], yaw: f32at(body, 20) };
                        let fresh = state_is_newer(seqs.get(&from).copied(), u32at(body, 0), now);
                        if fresh { seqs.insert(from, (u32at(body, 0), now)); }
                        let ok = fresh && st.pos.iter().all(|v| v.is_finite() && v.abs() < 100000.0) && st.yaw.is_finite();
                        if ok { if let Ok(mut g) = SHARED.lock() { if let Some(s) = g.as_mut() {
                            if !s.remotes.contains_key(&from) { println!("[bdsp_coop] peer slot {} online", from); }
                            s.remotes.insert(from, (st, now));
                        } } }
                    }
                    T_PEER_LEFT if !body.is_empty() => {
                        if let Ok(mut g) = SHARED.lock() { if let Some(s) = g.as_mut() { s.remotes.remove(&body[0]); } }
                        println!("[bdsp_coop] peer slot {} left", body[0]);
                    }
                    // v0.3 commands: only accepted from the relay (slot 0xFE) and only if enabled in the ini
                    T_GIFT if body.len() >= 12 && from == 0xFE && cfg.gifts => push_cmd(Cmd::Gift { id: u32at(body, 0), kind: body[4], item: u16at(body, 6), amount: u32at(body, 8) }),
                    T_TRADE_REQ if body.len() >= 12 && from == 0xFE && cfg.trades => push_cmd(Cmd::TradeReq { id: u32at(body, 0), idx: body[4], expect_pid: u32at(body, 8) }),
                    T_TRADE_COMMIT if body.len() >= 12 + FULL && from == 0xFE && cfg.trades => {
                        let mut d = Box::new([0u8; FULL]); d.copy_from_slice(&body[12..12 + FULL]);
                        push_cmd(Cmd::TradeCommit { id: u32at(body, 0), idx: body[4], expect_pid: u32at(body, 8), data: d });
                    }
                    T_WARP if body.len() >= 20 && from == 0xFE && cfg.warp => {
                        let pos = [f32at(body, 8), f32at(body, 12), f32at(body, 16)];
                        if pos.iter().all(|v| v.is_finite() && v.abs() < 100000.0) { push_cmd(Cmd::Warp { id: u32at(body, 0), zone: u16at(body, 4), pos }); }
                    }
                    // v0.4
                    T_BOX_REQ if body.len() >= 12 && from == 0xFE && cfg.shared_box => push_cmd(Cmd::BoxReq { id: u32at(body, 0), idx: body[4], expect_pid: u32at(body, 8) }),
                    T_BOX_REMOVE if body.len() >= 12 && from == 0xFE && cfg.shared_box => push_cmd(Cmd::BoxRemove { id: u32at(body, 0), idx: body[4], pid: u32at(body, 8) }),
                    T_BOX_ADD if body.len() >= 12 + FULL && from == 0xFE && cfg.shared_box => {
                        let mut d = Box::new([0u8; FULL]); d.copy_from_slice(&body[12..12 + FULL]);
                        push_cmd(Cmd::BoxAdd { id: u32at(body, 0), pid: u32at(body, 8), data: d });
                    }
                    T_DEX_SYNC if body.len() >= DEX_N && from == 0xFE && cfg.shared_dex => {
                        let mut d = Box::new([0u8; DEX_N]); d.copy_from_slice(&body[..DEX_N]);
                        if let Ok(mut g) = SHARED.lock() { if let Some(s) = g.as_mut() { s.dex_in = Some(d); } }
                    }
                    T_EMOTE if body.len() >= 2 && from == 0xFE && cfg.emotes => {
                        if let Ok(mut g) = SHARED.lock() { if let Some(s) = g.as_mut() { if s.hops.len() < 8 { s.hops.push((body[0], body[1])); } } }
                    }
                    // v0.5.0: brother's PvP challenge asks for our live party (.pb8); only if pvp=1 in our ini
                    T_TEAM_REQ if body.len() >= 4 && from == 0xFE && cfg.pvp => push_cmd(Cmd::TeamReq { id: u32at(body, 0) }),
                    _ => {}
                }
            }
        }
    
        }
        self.slot = slot; self.seq = seq; self.last_hello = last_hello; self.last_send = last_send; self.last_ping = last_ping; self.last_rx = last_rx;
        self.last_party = last_party; self.last_status = last_status; self.last_info = last_info;
        self.last_state = last_state; self.last_sent = last_sent;
    }
}

pub use crate::smooth::state_is_newer;

