//! v0.3 main-thread co-op features: party/status snapshots, gifts, trades and same-zone warp.
//! Everything here runs ONLY from the real player's FieldPlayerEntity::OnUpdate (field loaded,
//! save loaded, player exists). The network thread queues Cmds; we answer with Replies.
use crate::game::{self, V3, FULL_SIZE};
use crate::net::{self, Cmd, PartyEntry, Reply, Status};
use std::time::{Duration, Instant};

pub const ST_OK: u8 = 0; pub const ST_NOT_READY: u8 = 1; pub const ST_INVALID: u8 = 2;
pub const ST_FULL: u8 = 3; pub const ST_MISMATCH: u8 = 4; pub const ST_OTHER_ZONE: u8 = 5;
pub const ST_LAST_MON: u8 = 6; pub const ST_FOLLOWER: u8 = 7;
pub const SF_AURA: u8 = 2;
pub const SF_NO_FOLLOWER: u8 = 4; // v0.5.0: follower=0 in the ini -> relay/app hide our walking partner // Status.flags bit: proximity aura active
pub const AURA_RANGE: f32 = 7.0;
pub const PF_PRESENT: u8 = 1; pub const PF_SHINY: u8 = 2; pub const PF_EGG: u8 = 4; pub const PF_FAINTED: u8 = 8;

static mut LAST_SNAP: Option<Instant> = None;
static mut LAST_AURA: Option<Instant> = None;
static mut LAST_DEX: Option<Instant> = None;
static mut DEX_SENT: Option<(Box<[u8; net::DEX_N]>, Instant)> = None;
static mut DEX_APPLY: Option<(Box<[u8; net::DEX_N]>, usize)> = None;
static mut AURA_ON: bool = false;
/// v0.5.0: extra TEAM_DATA replies produced by one TeamReq (main thread only).
struct TeamExtra;
static mut TEAM_EXTRA_V: Vec<Reply> = Vec::new();
static TEAM_EXTRA: TeamExtra = TeamExtra;
impl TeamExtra {
    fn with_vec(&self, v: Vec<Reply>) { unsafe { *core::ptr::addr_of_mut!(TEAM_EXTRA_V) = v; } }
    fn take(&self) -> Vec<Reply> { unsafe { core::mem::take(&mut *core::ptr::addr_of_mut!(TEAM_EXTRA_V)) } }
}

/// Deposit guard (pure logic, mirrored by relay/coop_logic.py tests): keep >= 1 Pokemon, keep >= 1 usable
/// (non-egg, non-fainted) Pokemon, and never shift the walking partner (only slots above it may leave).
pub fn deposit_allowed(entries: &[PartyEntry; 6], count: u8, idx: u8, follow: i32) -> u8 {
    if count < 2 { return ST_LAST_MON; }
    if idx >= count { return ST_INVALID; }
    let usable = (0..count as usize).filter(|&i| i != idx as usize && entries[i].flags & PF_PRESENT != 0 && entries[i].flags & (PF_EGG | PF_FAINTED) == 0).count();
    if usable == 0 { return ST_LAST_MON; }
    if (0..6).contains(&follow) && (idx as i32) <= follow { return ST_FOLLOWER; }
    ST_OK
}
unsafe fn find_pid(pid: u32) -> Option<usize> {
    let p = game::party();
    (0..6).find(|&i| { let m = game::party_member(p, i); !m.is_null() && !game::cp_is_null(m) && game::cp_pid(m) == pid })
}

unsafe fn read_party() -> ([PartyEntry; 6], u8) {
    let mut out = [PartyEntry::default(); 6];
    let p = game::party();
    if p.is_null() { return (out, 0); }
    let mut n = 0u8;
    for i in 0..6 {
        let m = game::party_member(p, i);
        if m.is_null() || game::cp_is_null(m) { continue; }
        let egg = game::cp_egg(m);
        let hp = game::cp_hp(m);
        let mut flags = PF_PRESENT;
        if game::cp_rare(m) { flags |= PF_SHINY; }
        if egg { flags |= PF_EGG; } else if hp == 0 { flags |= PF_FAINTED; }
        out[i] = PartyEntry { species: game::cp_monsno(m).clamp(0, 0xFFFF) as u16, form: game::cp_formno(m), level: game::cp_level(m).min(255) as u8,
                              flags, item: game::cp_item(m), hp: hp.min(0xFFFF) as u16, maxhp: game::cp_maxhp(m).min(0xFFFF) as u16, pid: game::cp_pid(m) };
        n += 1;
    }
    (out, n)
}

unsafe fn exec(cmd: Cmd, player: game::Ptr, zone: i32, battling: bool) -> Reply {
    match cmd {
        Cmd::Gift { id, kind, item, amount } => {
            if battling { return Reply::GiftAck { id, status: ST_NOT_READY, kind, item, amount: 0 }; }
            if kind == 0 {
                let cur = game::money();
                let add = (amount.min(game::MONEY_MAX as u32) as i32).min(game::MONEY_MAX - cur.clamp(0, game::MONEY_MAX));
                game::set_money(cur + add);
                println!("[bdsp_coop] gift: +{} money", add);
                Reply::GiftAck { id, status: ST_OK, kind, item, amount: add.max(0) as u32 }
            } else {
                let num = amount.min(999) as i32;
                if !(1..=game::ITEM_MAX).contains(&(item as i32)) || num <= 0 { return Reply::GiftAck { id, status: ST_INVALID, kind, item, amount: 0 }; }
                if !game::item_can_add(item as i32, num) { return Reply::GiftAck { id, status: ST_FULL, kind, item, amount: 0 }; }
                game::item_add(item as i32, num);
                println!("[bdsp_coop] gift: item {} x{}", item, num);
                Reply::GiftAck { id, status: ST_OK, kind, item, amount: num as u32 }
            }
        }
        Cmd::TradeReq { id, idx, expect_pid } => {
            let mut data = [0u8; FULL_SIZE];
            let m = game::party_member(game::party(), idx as usize);
            if battling || m.is_null() || game::cp_is_null(m) { return Reply::TradeData { id, idx, status: ST_NOT_READY, species: 0, pid: 0, data: Box::new(data) }; }
            let pid = game::cp_pid(m);
            if expect_pid != 0 && pid != expect_pid { return Reply::TradeData { id, idx, status: ST_MISMATCH, species: 0, pid, data: Box::new(data) }; }
            if !game::cp_serialize(m, &mut data) { return Reply::TradeData { id, idx, status: ST_INVALID, species: 0, pid, data: Box::new(data) }; }
            Reply::TradeData { id, idx, status: ST_OK, species: game::cp_monsno(m).clamp(0, 0xFFFF) as u16, pid, data: Box::new(data) }
        }
        Cmd::TradeCommit { id, idx, expect_pid, data } => {
            let m = game::party_member(game::party(), idx as usize);
            if battling || m.is_null() || game::cp_is_null(m) { return Reply::TradeAck { id, idx, status: ST_NOT_READY, new_pid: 0 }; }
            let cur = game::cp_pid(m);
            if cur != expect_pid { return Reply::TradeAck { id, idx, status: ST_MISMATCH, new_pid: cur }; }
            if !game::cp_deserialize(m, &data) { return Reply::TradeAck { id, idx, status: ST_INVALID, new_pid: cur }; }
            let np = game::cp_pid(m);
            println!("[bdsp_coop] trade {}: party slot {} now pid {:08x}", id, idx, np);
            Reply::TradeAck { id, idx, status: ST_OK, new_pid: np }
        }
        Cmd::Warp { id, zone: z, pos } => {
            if battling { return Reply::WarpAck { id, status: ST_NOT_READY }; }
            if z as i32 != zone { return Reply::WarpAck { id, status: ST_OTHER_ZONE }; }
            if game::is_bike(player) { return Reply::WarpAck { id, status: ST_NOT_READY }; }
            game::set_position_direct(player, V3 { x: pos[0], y: pos[1], z: pos[2] });
            game::wr(player, game::off::MOVE_VECTOR, V3::default());
            println!("[bdsp_coop] warped to brother at {:?}", pos);
            Reply::WarpAck { id, status: ST_OK }
        }
        // ---- v0.4 Shared PC Box (two-phase; the relay backs up the .pb8 before every commit) ----
        Cmd::BoxReq { id, idx, expect_pid } => {
            let mut data = [0u8; FULL_SIZE];
            let fail = |st: u8, pid: u32| Reply::BoxData { id, idx, status: st, species: 0, pid, data: Box::new([0u8; FULL_SIZE]) };
            if battling { return fail(ST_NOT_READY, 0); }
            let p = game::party();
            let m = game::party_member(p, idx as usize);
            if m.is_null() || game::cp_is_null(m) { return fail(ST_INVALID, 0); }
            let pid = game::cp_pid(m);
            if expect_pid != 0 && pid != expect_pid { return fail(ST_MISMATCH, pid); }
            let (entries, count) = read_party();
            let g = deposit_allowed(&entries, count, idx, game::follow_index());
            if g != ST_OK { return fail(g, pid); }
            if !game::cp_serialize(m, &mut data) { return fail(ST_INVALID, pid); }
            Reply::BoxData { id, idx, status: ST_OK, species: game::cp_monsno(m).clamp(0, 0xFFFF) as u16, pid, data: Box::new(data) }
        }
        Cmd::BoxRemove { id, idx, pid } => {
            if battling { return Reply::BoxAck { id, op: 1, status: ST_NOT_READY, pid }; }
            match find_pid(pid) {
                None => Reply::BoxAck { id, op: 1, status: ST_OK, pid }, // already removed (lost ack retry)
                Some(i) if i == idx as usize => {
                    let (entries, count) = read_party();
                    let g = deposit_allowed(&entries, count, idx, game::follow_index());
                    if g != ST_OK { return Reply::BoxAck { id, op: 1, status: g, pid }; }
                    game::party_remove(game::party(), idx as u32);
                    let ok = find_pid(pid).is_none() && game::party_count(game::party()) + 1 == count as u32;
                    println!("[bdsp_coop] box {}: deposited party slot {} pid {:08x} ok={}", id, idx, pid, ok);
                    Reply::BoxAck { id, op: 1, status: if ok { ST_OK } else { ST_INVALID }, pid }
                }
                Some(_) => Reply::BoxAck { id, op: 1, status: ST_MISMATCH, pid },
            }
        }
        // v0.5.0 PvP: read-only snapshot of the live party (same cp_serialize path as Trades / Shared Box). Never modifies anything.
        Cmd::TeamReq { id } => {
            let mut out: Vec<Reply> = Vec::new();
            let p = game::party();
            let count = game::party_count(p).min(6) as u8;
            if battling || p.is_null() || count == 0 {
                return Reply::TeamData { id, idx: 0xFF, status: ST_NOT_READY, count: 0, species: 0, pid: 0, data: Box::new([0u8; FULL_SIZE]) };
            }
            for i in 0..count {
                let m = game::party_member(p, i as usize);
                let mut data = Box::new([0u8; FULL_SIZE]);
                if m.is_null() || game::cp_is_null(m) || game::cp_egg(m) || !game::cp_serialize(m, &mut data) {
                    out.push(Reply::TeamData { id, idx: i, status: ST_INVALID, count, species: 0, pid: 0, data }); continue;
                }
                out.push(Reply::TeamData { id, idx: i, status: ST_OK, count, species: game::cp_monsno(m).clamp(0, 0xFFFF) as u16, pid: game::cp_pid(m), data });
            }
            let last = out.pop().unwrap();
            TEAM_EXTRA.with_vec(out);
            last
        }
        Cmd::BoxAdd { id, pid, data } => {
            if battling { return Reply::BoxAck { id, op: 2, status: ST_NOT_READY, pid }; }
            if find_pid(pid).is_some() { return Reply::BoxAck { id, op: 2, status: ST_OK, pid }; } // idempotent retry
            let p = game::party();
            if game::party_count(p) >= 6 { return Reply::BoxAck { id, op: 2, status: ST_FULL, pid }; }
            let m = game::party_append(p, &data, pid);
            println!("[bdsp_coop] box {}: withdrew pid {:08x} ok={}", id, pid, !m.is_null());
            Reply::BoxAck { id, op: 2, status: if m.is_null() { ST_INVALID } else { ST_OK }, pid }
        }
    }
}

/// Main-thread tick (after the real player's OnUpdate). Never blocks: uses try_lock only.
pub unsafe fn tick(player: game::Ptr, zone: i32) {
    let mut g = match net::SHARED.try_lock() { Ok(g) => g, Err(_) => return };
    let s = match g.as_mut() { Some(s) => s, None => return };
    let battling = game::is_battling();
    // At most 2 commands per frame keeps frame time flat.
    for _ in 0..2 {
        if s.cmds.is_empty() { break; }
        let c = s.cmds.remove(0);
        let r = exec(c, player, zone, battling);
        s.replies.append(&mut TEAM_EXTRA.take());
        s.replies.push(r);
    }
    if !battling { aura_tick(s, player, zone); dex_tick(s); }
    if let Some((slot, code)) = s.hops.pop() { crate::remote::emote(slot, code); }
    let due = LAST_SNAP.map(|t| t.elapsed() >= Duration::from_millis(1000)).unwrap_or(true);
    if due && !battling {
        LAST_SNAP = Some(Instant::now());
        let (party, count) = read_party();
        let pos: V3 = game::rd(player, game::off::POS);
        let fi = game::follow_index();
        s.status = Some(Status { money: game::money().max(0) as u32, badges: game::badges(), sex: game::player_sex() as u8,
                                 fashion: game::fashion().clamp(0, 255) as u8, flags: 1 | if AURA_ON { SF_AURA } else { 0 } | if net::FEAT_FOLLOWER.load(std::sync::atomic::Ordering::Relaxed) { 0 } else { SF_NO_FOLLOWER }, zone: zone as u16, pos: [pos.x, pos.y, pos.z] });
        s.party = Some((party, count, if (0..6).contains(&fi) { fi as u8 } else { 0xFF }));
    }
}

/// Heal amount for one aura pulse (pure; tested in Python mirror): never revives (hp 0 stays 0), never exceeds max.
pub fn aura_heal(hp: u32, max: u32, egg: bool) -> Option<u32> {
    if egg || hp == 0 || hp >= max { None } else { Some((hp + 1).min(max)) }
}

/// v0.4 Proximity Aura: same zone + 3D distance <= AURA_RANGE => +1 HP to every alive, hurt party member every 3 s.
unsafe fn aura_tick(s: &mut net::Shared, player: game::Ptr, zone: i32) {
    use std::sync::atomic::Ordering;
    if !net::FEAT_AURA.load(Ordering::Relaxed) { AURA_ON = false; return; }
    if LAST_AURA.map(|t| t.elapsed() < Duration::from_secs(3)).unwrap_or(false) { return; }
    LAST_AURA = Some(Instant::now());
    let me: V3 = game::rd(player, game::off::POS);
    let near = s.remotes.iter().any(|(sl, (r, t))| {
        *sl != s.my_slot && t.elapsed() < Duration::from_secs(3) && r.zone as i32 == zone && {
            let (dx, dy, dz) = (r.pos[0] - me.x, r.pos[1] - me.y, r.pos[2] - me.z);
            (dx * dx + dy * dy + dz * dz).sqrt() <= AURA_RANGE
        }
    });
    AURA_ON = near;
    if !near { return; }
    let p = game::party();
    for i in 0..6 {
        let m = game::party_member(p, i);
        if m.is_null() || game::cp_is_null(m) { continue; }
        if let Some(v) = aura_heal(game::cp_hp(m), game::cp_maxhp(m), game::cp_egg(m)) { game::cp_set_hp(m, v); }
    }
}

/// v0.4 Shared Pokedex: publish our dex every 10 s when it changed (or every 60 s), and apply the relay's
/// union incrementally (max 16 ZukanWork::SetPoke calls per frame; SetPoke only ever upgrades status).
unsafe fn dex_tick(s: &mut net::Shared) {
    use std::sync::atomic::Ordering;
    if !net::FEAT_DEX.load(Ordering::Relaxed) { return; }
    if let Some(u) = s.dex_in.take() { DEX_APPLY = Some((u, 0)); }
    if let Some((u, pos)) = (*core::ptr::addr_of_mut!(DEX_APPLY)).as_mut() {
        let mut local = [0u8; net::DEX_N];
        if !game::dex_read(&mut local) { DEX_APPLY = None; return; }
        let mut calls = 0;
        while *pos < net::DEX_N && calls < 16 {
            let i = *pos; *pos += 1;
            for (sex, color) in dex_calls(local[i], u[i]) { game::dex_set(i as u32 + 1, (u[i] & 3).max(local[i] & 3), sex, color); calls += 1; }
        }
        if *pos >= net::DEX_N { DEX_APPLY = None; LAST_DEX = None; }
        return;
    }
    if LAST_DEX.map(|t| t.elapsed() < Duration::from_secs(10)).unwrap_or(false) { return; }
    LAST_DEX = Some(Instant::now());
    let mut cur = Box::new([0u8; net::DEX_N]);
    if !game::dex_read(&mut cur) { return; }
    let send = match &*core::ptr::addr_of!(DEX_SENT) { Some((d, t)) => d[..] != cur[..] || t.elapsed() > Duration::from_secs(60), None => true };
    if send { DEX_SENT = Some((cur.clone(), Instant::now())); s.dex_out = Some(cur); }
}

/// Which SetPoke(sex, color) calls bring the local entry up to the union entry for one species (pure; mirrored in Python tests).
pub fn dex_calls(local: u8, union: u8) -> Vec<(u32, bool)> {
    let mut v = Vec::new();
    let (ls, us) = (local & 3, union & 3);
    if us < game::DEX_SEE { return v; }
    if union & game::DXF_MALE != 0 && local & game::DXF_MALE == 0 { v.push((0, false)); }
    if union & game::DXF_FEMALE != 0 && local & game::DXF_FEMALE == 0 { v.push((1, false)); }
    if union & game::DXF_MALE_COLOR != 0 && local & game::DXF_MALE_COLOR == 0 { v.push((0, true)); }
    if union & game::DXF_FEMALE_COLOR != 0 && local & game::DXF_FEMALE_COLOR == 0 { v.push((1, true)); }
    if v.is_empty() && us > ls {
        let sex = if local & game::DXF_FEMALE != 0 && local & game::DXF_MALE == 0 { 1 } else if union & game::DXF_FEMALE != 0 && union & game::DXF_MALE == 0 { 1 } else { 0 };
        v.push((sex, false));
    }
    v
}
