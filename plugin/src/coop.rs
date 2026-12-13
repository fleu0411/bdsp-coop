//! v0.3 main-thread co-op features: party/status snapshots, gifts, trades and same-zone warp.
//! Everything here runs ONLY from the real player's FieldPlayerEntity::OnUpdate (field loaded,
//! save loaded, player exists). The network thread queues Cmds; we answer with Replies.
use crate::game::{self, V3, FULL_SIZE};
use crate::net::{self, Cmd, PartyEntry, Reply, Status};
use std::time::{Duration, Instant};

pub const ST_OK: u8 = 0; pub const ST_NOT_READY: u8 = 1; pub const ST_INVALID: u8 = 2;
pub const ST_FULL: u8 = 3; pub const ST_MISMATCH: u8 = 4; pub const ST_OTHER_ZONE: u8 = 5;
pub const PF_PRESENT: u8 = 1; pub const PF_SHINY: u8 = 2; pub const PF_EGG: u8 = 4; pub const PF_FAINTED: u8 = 8;

static mut LAST_SNAP: Option<Instant> = None;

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
        s.replies.push(r);
    }
    let due = LAST_SNAP.map(|t| t.elapsed() >= Duration::from_millis(1000)).unwrap_or(true);
    if due && !battling {
        LAST_SNAP = Some(Instant::now());
        let (party, count) = read_party();
        let pos: V3 = game::rd(player, game::off::POS);
        let fi = game::follow_index();
        s.status = Some(Status { money: game::money().max(0) as u32, badges: game::badges(), sex: game::player_sex() as u8,
                                 fashion: game::fashion().clamp(0, 255) as u8, flags: 1, zone: zone as u16, pos: [pos.x, pos.y, pos.z] });
        s.party = Some((party, count, if (0..6).contains(&fi) { fi as u8 } else { 0xFF }));
    }
}
