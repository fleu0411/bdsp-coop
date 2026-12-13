//! UDP client for relay_server.py (protocol v2, documented there and in DESIGN_AND_STATUS.md).
//! Runs on its own thread and only touches plain data behind a Mutex; the Unity main thread
//! uses try_lock and never blocks.
use std::collections::HashMap;
use std::net::UdpSocket;
use std::sync::Mutex;
use std::time::{Duration, Instant};

pub const MAGIC: &[u8; 4] = b"BDCO";
pub const VER: u8 = 2;
const T_HELLO: u8 = 1; const T_WELCOME: u8 = 2; const T_STATE: u8 = 3;
const T_PEER_LEFT: u8 = 5; const T_PING: u8 = 6; const T_FULL: u8 = 7;
const T_PARTY: u8 = 8; const T_STATUS: u8 = 9; const T_GIFT: u8 = 10; const T_GIFT_ACK: u8 = 11;
const T_TRADE_REQ: u8 = 12; const T_TRADE_DATA: u8 = 13; const T_TRADE_COMMIT: u8 = 14; const T_TRADE_ACK: u8 = 15;
const T_WARP: u8 = 16; const T_WARP_ACK: u8 = 17;
const FULL: usize = crate::game::FULL_SIZE;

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
}
pub enum Reply {
    GiftAck { id: u32, status: u8, kind: u8, item: u16, amount: u32 },
    TradeData { id: u32, idx: u8, status: u8, species: u16, pid: u32, data: Box<[u8; FULL]> },
    TradeAck { id: u32, idx: u8, status: u8, new_pid: u32 },
    WarpAck { id: u32, status: u8 },
}

pub struct Shared {
    pub local: Option<PlayerState>, pub remotes: HashMap<u8, (PlayerState, Instant)>, pub my_slot: u8,
    pub status: Option<Status>, pub party: Option<([PartyEntry; 6], u8, u8)>,
    pub cmds: Vec<Cmd>, pub replies: Vec<Reply>,
}
impl Shared {
    pub fn new() -> Shared { Shared { local: None, remotes: HashMap::new(), my_slot: 0xFF, status: None, party: None, cmds: Vec::new(), replies: Vec::new() } }
}
pub static SHARED: Mutex<Option<Shared>> = Mutex::new(None);

pub struct Config { pub server: String, pub room: String, pub name: String, pub render: bool, pub gifts: bool, pub trades: bool, pub warp: bool }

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
}
static mut CLIENT: Option<Client> = None;

pub fn start(cfg: Config, avatar: u8, sex: u8) -> bool {
    let sock = match UdpSocket::bind("0.0.0.0:0") { Ok(s) => s, Err(e) => { println!("[bdsp_coop] socket bind failed: {:?}", e); return false; } };
    if let Err(e) = sock.connect(&cfg.server) { println!("[bdsp_coop] bad server {}: {:?}", cfg.server, e); return false; }
    if let Err(e) = sock.set_nonblocking(true) { println!("[bdsp_coop] set_nonblocking failed: {:?}", e); return false; }
    println!("[bdsp_coop] connecting to {} room {} (main-thread pump, no extra threads)", cfg.server, cfg.room);
    let now = Instant::now();
    unsafe { *core::ptr::addr_of_mut!(CLIENT) = Some(Client { sock, cfg, avatar, sex, slot: 0xFF, seq: 0, last_hello: now - Duration::from_secs(5),
        last_send: now, last_ping: now, last_rx: now, last_party: None, last_status: None, last_info: now - Duration::from_secs(5), buf: [0u8; 1024] }); }
    true
}

/// Main thread only (called once per frame from FieldPlayerEntity::OnUpdate).
pub fn pump() {
    unsafe { if let Some(c) = (*core::ptr::addr_of_mut!(CLIENT)).as_mut() { c.step(); } }
}

impl Client {
    fn step(&mut self) {
        let (cfg, avatar, sex, sock) = (&self.cfg, self.avatar, self.sex, &self.sock);
        let (mut slot, mut seq, mut last_hello, mut last_send, mut last_ping, mut last_rx) = (self.slot, self.seq, self.last_hello, self.last_send, self.last_ping, self.last_rx);
        let (mut last_party, mut last_status, mut last_info) = (self.last_party, self.last_status, self.last_info);
        let buf = &mut self.buf;
        {
        let now = Instant::now();
        if slot != 0xFF && now - last_rx > Duration::from_secs(12) { println!("[bdsp_coop] relay timeout, rejoining"); slot = 0xFF; }
        if slot == 0xFF && now - last_hello > Duration::from_secs(1) {
            let mut p = header(T_HELLO, 0xFF, &cfg.room);
            let mut name = [0u8; 16]; for (i, b) in cfg.name.bytes().take(16).enumerate() { name[i] = b; }
            p.extend_from_slice(&name); p.push(avatar); p.push(sex); p.push(0); // role 0 = game client
            let _ = sock.send(&p); last_hello = now;
        }
        if slot != 0xFF && now - last_send > Duration::from_millis(50) {
            let (st, party, status, replies) = match SHARED.lock() {
                Ok(mut g) => match g.as_mut() { Some(s) => (s.local, s.party, s.status, std::mem::take(&mut s.replies)), None => (None, None, None, Vec::new()) },
                Err(_) => (None, None, None, Vec::new()),
            };
            if let Some(st) = st {
                let mut p = header(T_STATE, slot, &cfg.room);
                p.extend_from_slice(&seq.to_le_bytes()); p.extend_from_slice(&st.zone.to_le_bytes());
                p.push(st.anim); p.push(st.flags);
                for f in [st.pos[0], st.pos[1], st.pos[2], st.yaw] { p.extend_from_slice(&f.to_le_bytes()); }
                let _ = sock.send(&p); seq = seq.wrapping_add(1);
            }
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
                    _ => {}
                }
            }
        }
    
        }
        self.slot = slot; self.seq = seq; self.last_hello = last_hello; self.last_send = last_send; self.last_ping = last_ping; self.last_rx = last_rx;
        self.last_party = last_party; self.last_status = last_status; self.last_info = last_info;
    }
}
