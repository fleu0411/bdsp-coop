//! Verified BDSP RVAs/field offsets (Build ID F87FC6075104EC4D9642A4AA6BB22216) and thin,
//! null-guarded AArch64 call wrappers. Every IL2CPP method takes a trailing MethodInfo* which
//! is passed as null (all targets here are non-generic, so IL2CPP never reads it).
#![allow(dead_code)]

pub type Ptr = *mut u8;
const NULL: *const u8 = core::ptr::null();

#[repr(C)]
#[derive(Clone, Copy, Default, Debug, PartialEq)]
pub struct V3 { pub x: f32, pub y: f32, pub z: f32 } // HFA -> passed in s0..s2

pub mod rva {
    // Hooks
    pub const FPE_ON_UPDATE: usize = 0x2160390;      // FieldPlayerEntity::OnUpdate(float)
    pub const FPE_ON_LATE_UPDATE: usize = 0x2160590; // FieldPlayerEntity::OnLateUpdate(float)
    pub const FC_UNLOAD_FIELD: usize = 0x1E74D30;    // FieldConnector::UnloadField() : IEnumerator
    pub const FM_ON_ZONE_CHANGE: usize = 0x1CDE860;  // FieldManager::OnZoneChange(bool walk)
    pub const FM_ON_SCENE_CHANGE: usize = 0x1CE3900; // FieldManager::OnSceneChange() : IEnumerator
    pub const FM_ENCOUNT_START: usize = 0x1CE5690;   // FieldManager::EncountStart(type, tr1, tr2)
    pub const SEQ_UPDATE: usize = 0x1A67B30;         // SmartPoint.AssetAssistant.Sequencer::Update() - Unity per-frame Update of the singleton that drives the whole game loop (v0.4.1 keep-alive only)
    // Calls
    pub const EM_ACTIVE_FIELD_PLAYER: usize = 0x1FF0030; // EntityManager::get_activeFieldPlayer()
    pub const FPE_IS_RUN: usize = 0x21636E0;
    pub const FPE_IS_BIKE: usize = 0x2163670;
    pub const PW_ZONE_ID: usize = 0x1BB9390;        // PlayerWork::get_zoneID()
    pub const PW_SEX: usize = 0x1BB9090;            // PlayerWork::get_playerSex()
    pub const OBJ_INSTANTIATE: usize = 0x27A0F80;   // Object::Instantiate(Object)
    pub const OBJ_DESTROY: usize = 0x27A16E0;       // Object::Destroy(Object)
    pub const OBJ_IMPLICIT: usize = 0x27A0CC0;      // Object::op_Implicit(Object) (native-alive check)
    pub const COMP_GAMEOBJECT: usize = 0x27DCA20;   // Component::get_gameObject()
    pub const COMP_TRANSFORM: usize = 0x27DC9D0;    // Component::get_transform()
    pub const TR_SET_POSITION: usize = 0x29B1DF0;   // Transform::set_position(Vector3)
    pub const TR_SET_EULER: usize = 0x29B20E0;      // Transform::set_eulerAngles(Vector3)
    pub const AP_PLAY: usize = 0x23F6EA0;           // AnimationPlayer::Play(int, float, float)
}

pub mod off {
    pub const YAW: usize = 0x24;            // BaseEntity.yawAngle (degrees)
    pub const POS: usize = 0x28;            // BaseEntity.worldPosition
    pub const SAVED_YAW: usize = 0x34;      // BaseEntity.savedYawAngle (transform euler.y captured in OnEarlyUpdate)
    pub const SAVED_POS: usize = 0x38;      // BaseEntity.savedPosition (transform.position captured in OnEarlyUpdate)
    pub const MOVE_VECTOR: usize = 0x70;    // FieldObjectEntity.moveVector
    pub const IGNORE_PLAYER_COL: usize = 0x98; // FieldObjectEntity.IsIgnorePlayerCollision
    pub const ANIM_PLAYER: usize = 0xE0;    // FieldCharacterEntity._animationPlayer
    pub const AP_PLAYABLES: usize = 0x48;   // AnimationPlayer._playables (AnimationClipPlayable[])
    pub const AP_CURRENT_INDEX: usize = 0x90; // AnimationPlayer.<currentIndex>
    pub const ARRAY_LEN: usize = 0x18;      // Il2CppArray.max_length
}

#[inline]
fn text_base() -> usize { unsafe { skyline::hooks::getRegionAddress(skyline::hooks::Region::Text) as usize } }

#[inline]
unsafe fn fp<T: Copy>(rva: usize) -> T { let a = text_base() + rva; core::mem::transmute_copy::<usize, T>(&a) }

pub unsafe fn active_field_player() -> Ptr { fp::<extern "C" fn(*const u8) -> Ptr>(rva::EM_ACTIVE_FIELD_PLAYER)(NULL) }
pub unsafe fn zone_id() -> i32 { fp::<extern "C" fn(*const u8) -> i32>(rva::PW_ZONE_ID)(NULL) }
pub unsafe fn player_sex() -> bool { fp::<extern "C" fn(*const u8) -> bool>(rva::PW_SEX)(NULL) }
pub unsafe fn is_run(p: Ptr) -> bool { !p.is_null() && fp::<extern "C" fn(Ptr, *const u8) -> bool>(rva::FPE_IS_RUN)(p, NULL) }
pub unsafe fn is_bike(p: Ptr) -> bool { !p.is_null() && fp::<extern "C" fn(Ptr, *const u8) -> bool>(rva::FPE_IS_BIKE)(p, NULL) }

/// Unity "fake null" check: false for null pointers and for destroyed native objects.
pub unsafe fn alive(o: Ptr) -> bool { !o.is_null() && fp::<extern "C" fn(Ptr, *const u8) -> bool>(rva::OBJ_IMPLICIT)(o, NULL) }
pub unsafe fn instantiate(o: Ptr) -> Ptr { if !alive(o) { return core::ptr::null_mut(); } fp::<extern "C" fn(Ptr, *const u8) -> Ptr>(rva::OBJ_INSTANTIATE)(o, NULL) }
pub unsafe fn destroy(o: Ptr) { if alive(o) { fp::<extern "C" fn(Ptr, *const u8)>(rva::OBJ_DESTROY)(o, NULL) } }
pub unsafe fn game_object(c: Ptr) -> Ptr { if !alive(c) { return core::ptr::null_mut(); } fp::<extern "C" fn(Ptr, *const u8) -> Ptr>(rva::COMP_GAMEOBJECT)(c, NULL) }
pub unsafe fn transform(c: Ptr) -> Ptr { if !alive(c) { return core::ptr::null_mut(); } fp::<extern "C" fn(Ptr, *const u8) -> Ptr>(rva::COMP_TRANSFORM)(c, NULL) }
pub unsafe fn set_position(t: Ptr, v: V3) { if !t.is_null() { fp::<extern "C" fn(Ptr, V3, *const u8)>(rva::TR_SET_POSITION)(t, v, NULL) } }
pub unsafe fn set_euler(t: Ptr, v: V3) { if !t.is_null() { fp::<extern "C" fn(Ptr, V3, *const u8)>(rva::TR_SET_EULER)(t, v, NULL) } }

pub unsafe fn rd<T: Copy>(p: Ptr, o: usize) -> T { core::ptr::read_unaligned(p.add(o) as *const T) }
pub unsafe fn wr<T: Copy>(p: Ptr, o: usize, v: T) { core::ptr::write_unaligned(p.add(o) as *mut T, v) }

/// Current animation clip index of a FieldCharacterEntity, or -1.
pub unsafe fn anim_index(ent: Ptr) -> i32 {
    if ent.is_null() { return -1; }
    let ap: Ptr = rd(ent, off::ANIM_PLAYER);
    if ap.is_null() { -1 } else { rd::<i32>(ap, off::AP_CURRENT_INDEX) }
}

/// Plays clip idx on an entity's AnimationPlayer, bounds-checked against _playables so the
/// managed IndexOutOfRange path can never be hit.
pub unsafe fn anim_play(ent: Ptr, idx: i32, blend: f32) {
    if ent.is_null() || idx < 0 { return; }
    let ap: Ptr = rd(ent, off::ANIM_PLAYER);
    if ap.is_null() { return; }
    let arr: Ptr = rd(ap, off::AP_PLAYABLES);
    if arr.is_null() { return; }
    let len: usize = rd(arr, off::ARRAY_LEN);
    if (idx as usize) >= len || rd::<i32>(ap, off::AP_CURRENT_INDEX) == idx { return; }
    fp::<extern "C" fn(Ptr, i32, f32, f32, *const u8)>(rva::AP_PLAY)(ap, idx, blend, 0.0, NULL)
}


// ---------------- v0.3: party / money / items / trade / warp (all verified in dump.cs + disassembly) ----------------
pub mod rva3 {
    pub const PW_GET_PARTY: usize = 0x1BB7340;      // PlayerWork::get_playerParty() : PokeParty  (static)
    pub const PW_GET_MONEY: usize = 0x1BBA490;      // PlayerWork::GetMoney() : int  (reads instance+0xEC = MYSTATUS.gold)
    pub const PW_SET_MONEY: usize = 0x1BBA430;      // PlayerWork::SetMoney(int)     (plain store, no clamp -> we clamp)
    pub const PW_GET_BADGE: usize = 0x1BB9F80;      // PlayerWork::get_badge() : byte (MYSTATUS.badge = badge COUNT, see GetExpLevelCap)
    pub const PW_FASHION: usize = 0x1BB9230;        // PlayerWork::get_playerFashion() : int
    pub const PW_TUREWALK_IDX: usize = 0x1BBF960;   // PlayerWork::get_TureWalkMemberIndex() : int (follow-Pokemon party index)
    pub const PW_IS_BATTLING: usize = 0x1BB98A0;    // PlayerWork::get_isBattling() : bool
    pub const ITEM_ADD: usize = 0x21016C0;          // ItemWork::AddItem(int itemno, int num) : int
    pub const ITEM_IS_ADD: usize = 0x2101820;       // ItemWork::IsAddItem(int itemno, int num) : bool (bounds-checked list -> we pre-check 1..=1822)
    pub const CP_MONSNO: usize = 0x23A7440;         // CoreParam::GetMonsNo()
    pub const CP_FORMNO: usize = 0x23A7450;         // CoreParam::GetFormNo() : ushort
    pub const CP_LEVEL: usize = 0x23A7040;          // CoreParam::GetLevel() : uint
    pub const CP_HP: usize = 0x23A6B80;             // CoreParam::GetHp() : uint
    pub const CP_MAXHP: usize = 0x23A6830;          // CoreParam::GetMaxHp() : uint
    pub const CP_IS_RARE: usize = 0x23AD6D0;        // CoreParam::IsRare() : bool
    pub const CP_ITEM: usize = 0x23AC830;           // CoreParam::GetItem() : ushort
    pub const CP_IS_EGG: usize = 0x23AC540;         // CoreParam::IsEgg(EggCheckType) : bool  (BOTH_EGG = 2)
    pub const CP_IS_NULL: usize = 0x23AFB80;        // CoreParam::IsNull() : bool
    pub const CP_PERSONAL_RND: usize = 0x23AD860;   // CoreParam::GetPersonalRnd() : uint (core data u32 @0, unencrypted)
    pub const ACC_SERIALIZE_FULL: usize = 0x269FC70;   // Accessor::Serialize_FullData(void* buffer)   (344 bytes, encoded form)
    pub const ACC_DESERIALIZE_FULL: usize = 0x269FD50; // Accessor::Deserialize_FullData(void* data)  (344 bytes, re-validates + re-encodes)
    pub const BE_SET_POSITION_DIRECT: usize = 0x205AC60; // BaseEntity::SetPositionDirect(Vector3)
}
pub mod off3 {
    pub const PARTY_MEMBERS: usize = 0x10; // PokeParty.m_member : PokemonParam[]
    pub const PARTY_COUNT: usize = 0x18;   // PokeParty.m_memberCount : uint
    pub const CP_ACCESSOR: usize = 0x20;   // CoreParam.m_accessor
    pub const ARRAY_DATA: usize = 0x20;    // Il2CppArray first element
}
pub const FULL_SIZE: usize = 344; // Accessor.FULL_SERIALIZE_DATA_SIZE / PokemonParam.DATASIZE
pub const MONEY_MAX: i32 = 999_999;
pub const ITEM_MAX: i32 = 1822;   // ItemNo.DATA_MAX = 1823

type S0<R> = extern "C" fn(*const u8) -> R;
type I0<R> = extern "C" fn(Ptr, *const u8) -> R;
pub unsafe fn party() -> Ptr { fp::<S0<Ptr>>(rva3::PW_GET_PARTY)(NULL) }
pub unsafe fn money() -> i32 { fp::<S0<i32>>(rva3::PW_GET_MONEY)(NULL) }
pub unsafe fn set_money(v: i32) { fp::<extern "C" fn(i32, *const u8)>(rva3::PW_SET_MONEY)(v.clamp(0, MONEY_MAX), NULL) }
pub unsafe fn badges() -> u8 { fp::<S0<u8>>(rva3::PW_GET_BADGE)(NULL) }
pub unsafe fn fashion() -> i32 { fp::<S0<i32>>(rva3::PW_FASHION)(NULL) }
pub unsafe fn follow_index() -> i32 { fp::<S0<i32>>(rva3::PW_TUREWALK_IDX)(NULL) }
pub unsafe fn is_battling() -> bool { fp::<S0<bool>>(rva3::PW_IS_BATTLING)(NULL) }
pub unsafe fn item_can_add(item: i32, num: i32) -> bool {
    (1..=ITEM_MAX).contains(&item) && num > 0 && fp::<extern "C" fn(i32, i32, *const u8) -> bool>(rva3::ITEM_IS_ADD)(item, num, NULL)
}
pub unsafe fn item_add(item: i32, num: i32) -> i32 { fp::<extern "C" fn(i32, i32, *const u8) -> i32>(rva3::ITEM_ADD)(item, num, NULL) }

/// PokemonParam* at party index, or null (bounds-checked against m_memberCount and the array length).
pub unsafe fn party_member(party: Ptr, idx: usize) -> Ptr {
    if party.is_null() || idx >= 6 { return core::ptr::null_mut(); }
    let count: u32 = rd(party, off3::PARTY_COUNT);
    let arr: Ptr = rd(party, off3::PARTY_MEMBERS);
    if arr.is_null() || idx as u32 >= count { return core::ptr::null_mut(); }
    let len: usize = rd(arr, off::ARRAY_LEN);
    if idx >= len { return core::ptr::null_mut(); }
    rd::<Ptr>(arr, off3::ARRAY_DATA + idx * 8)
}
pub unsafe fn cp_is_null(p: Ptr) -> bool { p.is_null() || rd::<Ptr>(p, off3::CP_ACCESSOR).is_null() || fp::<I0<bool>>(rva3::CP_IS_NULL)(p, NULL) }
pub unsafe fn cp_monsno(p: Ptr) -> i32 { fp::<I0<i32>>(rva3::CP_MONSNO)(p, NULL) }
pub unsafe fn cp_formno(p: Ptr) -> u16 { fp::<I0<u16>>(rva3::CP_FORMNO)(p, NULL) }
pub unsafe fn cp_level(p: Ptr) -> u32 { fp::<I0<u32>>(rva3::CP_LEVEL)(p, NULL) }
pub unsafe fn cp_hp(p: Ptr) -> u32 { fp::<I0<u32>>(rva3::CP_HP)(p, NULL) }
pub unsafe fn cp_maxhp(p: Ptr) -> u32 { fp::<I0<u32>>(rva3::CP_MAXHP)(p, NULL) }
pub unsafe fn cp_rare(p: Ptr) -> bool { fp::<I0<bool>>(rva3::CP_IS_RARE)(p, NULL) }
pub unsafe fn cp_item(p: Ptr) -> u16 { fp::<I0<u16>>(rva3::CP_ITEM)(p, NULL) }
pub unsafe fn cp_egg(p: Ptr) -> bool { fp::<extern "C" fn(Ptr, i32, *const u8) -> bool>(rva3::CP_IS_EGG)(p, 2, NULL) }
pub unsafe fn cp_pid(p: Ptr) -> u32 { fp::<I0<u32>>(rva3::CP_PERSONAL_RND)(p, NULL) }
/// Copies the 344-byte encoded party form (core 328 + calc 16) into buf. Does not allocate.
pub unsafe fn cp_serialize(p: Ptr, buf: &mut [u8; FULL_SIZE]) -> bool {
    let acc: Ptr = rd(p, off3::CP_ACCESSOR);
    if acc.is_null() { return false; }
    fp::<extern "C" fn(Ptr, *mut u8, *const u8)>(rva3::ACC_SERIALIZE_FULL)(acc, buf.as_mut_ptr(), NULL); true
}
/// Overwrites the Pokemon in place from a 344-byte encoded buffer (same managed object, no allocation).
pub unsafe fn cp_deserialize(p: Ptr, buf: &[u8; FULL_SIZE]) -> bool {
    let acc: Ptr = rd(p, off3::CP_ACCESSOR);
    if acc.is_null() { return false; }
    fp::<extern "C" fn(Ptr, *const u8, *const u8)>(rva3::ACC_DESERIALIZE_FULL)(acc, buf.as_ptr(), NULL); true
}
pub unsafe fn set_position_direct(ent: Ptr, v: V3) { if alive(ent) { fp::<extern "C" fn(Ptr, V3, *const u8)>(rva3::BE_SET_POSITION_DIRECT)(ent, v, NULL) } }


// ---------------- v0.4: shared box / shared dex / aura (all verified in dump.cs + disassembly) ----------------
pub mod rva4 {
    /// PokeParty::RemoveMember(uint idx): idx<=5 && count>0 && member MonsNo!=0, then Accessor::ClearData,
    /// scootOver() (shifts members down), m_memberCount-- and marking-index fix-up. Game-owned removal.
    pub const PARTY_REMOVE_MEMBER: usize = 0x23B94E0;
    /// CoreParam::SetHp(uint): min(value, accessor max HP) then accessor setter (never above max).
    pub const CP_SET_HP: usize = 0x23A6C00;
    /// ZukanWork::get_work() : ZUKAN_WORK, a 0x108-byte struct returned via x8 (tail-calls PlayerWork::get_zukan,
    /// which memcpys 0x108 bytes from PlayerWork+0x130).
    pub const ZUKAN_GET_WORK: usize = 0x1C756E0;
    /// ZukanWork::SetPoke(uint monsno, GET_STATUS get, Sex sex, int form, bool color): monsno 1..=493,
    /// get_status[monsno-1] = max(old, get); sets male/female(_color) flag by sex/color; form flags.
    pub const ZUKAN_SET_POKE: usize = 0x1C73FF0;
}
pub mod off4 {
    pub const ZK_STATUS: usize = 0;       // ZUKAN_WORK.get_status : GET_STATUS[] (int)
    pub const ZK_MALE_COLOR: usize = 1;   // .male_color_flag : bool[]   (index in usize words)
    pub const ZK_FEMALE_COLOR: usize = 2; // .female_color_flag
    pub const ZK_MALE: usize = 3;         // .male_flag
    pub const ZK_FEMALE: usize = 4;       // .female_flag
}
pub const DEX_MAX: usize = 493; // SetPoke bounds check: monsno-1 <= 0x1EC
pub const DEX_SEE: u8 = 2; pub const DEX_GET: u8 = 3; // GET_STATUS
pub const DXF_MALE: u8 = 4; pub const DXF_FEMALE: u8 = 8; pub const DXF_MALE_COLOR: u8 = 16; pub const DXF_FEMALE_COLOR: u8 = 32;
#[repr(C)] #[derive(Clone, Copy)]
pub struct ZukanRaw { pub w: [usize; 33] } // 33 * 8 = 0x108

pub unsafe fn party_count(party: Ptr) -> u32 { if party.is_null() { 0 } else { rd(party, off3::PARTY_COUNT) } }
pub unsafe fn party_remove(party: Ptr, idx: u32) {
    if party.is_null() || idx >= 6 { return; }
    fp::<extern "C" fn(Ptr, u32, *const u8)>(rva4::PARTY_REMOVE_MEMBER)(party, idx, NULL)
}
/// Withdraw = PokeParty::AddMember (0x23B90F0) minus its static managed buffer: deserialize into the
/// preallocated m_member[count] (PokeParty::.ctor builds all 6 PokemonParam objects), verify, then count+1.
/// Returns the member or null (count unchanged on any failure).
pub unsafe fn party_append(party: Ptr, buf: &[u8; FULL_SIZE], expect_pid: u32) -> Ptr {
    if party.is_null() { return core::ptr::null_mut(); }
    let count: u32 = rd(party, off3::PARTY_COUNT);
    let arr: Ptr = rd(party, off3::PARTY_MEMBERS);
    if count >= 6 || arr.is_null() { return core::ptr::null_mut(); }
    let len: usize = rd(arr, off::ARRAY_LEN);
    if count as usize >= len { return core::ptr::null_mut(); }
    let m: Ptr = rd(arr, off3::ARRAY_DATA + count as usize * 8);
    if m.is_null() || rd::<Ptr>(m, off3::CP_ACCESSOR).is_null() { return core::ptr::null_mut(); }
    if !cp_deserialize(m, buf) { return core::ptr::null_mut(); }
    if cp_is_null(m) || cp_monsno(m) <= 0 || cp_pid(m) != expect_pid { return core::ptr::null_mut(); }
    wr::<u32>(party, off3::PARTY_COUNT, count + 1);
    m
}
pub unsafe fn cp_set_hp(p: Ptr, v: u32) { fp::<extern "C" fn(Ptr, u32, *const u8)>(rva4::CP_SET_HP)(p, v, NULL) }

/// One byte per species (index monsno-1): bits0-1 GET_STATUS, then DXF_* flags.
pub unsafe fn dex_read(out: &mut [u8; DEX_MAX]) -> bool {
    let z: ZukanRaw = fp::<extern "C" fn(*const u8) -> ZukanRaw>(rva4::ZUKAN_GET_WORK)(NULL);
    let st = z.w[off4::ZK_STATUS] as Ptr;
    if st.is_null() || rd::<usize>(st, off::ARRAY_LEN) < DEX_MAX { return false; }
    let arr = |k: usize| -> Ptr { let a = z.w[k] as Ptr; if !a.is_null() && rd::<usize>(a, off::ARRAY_LEN) >= DEX_MAX { a } else { core::ptr::null_mut() } };
    let (mc, fc, m, f) = (arr(off4::ZK_MALE_COLOR), arr(off4::ZK_FEMALE_COLOR), arr(off4::ZK_MALE), arr(off4::ZK_FEMALE));
    let flag = |a: Ptr, i: usize| -> bool { !a.is_null() && rd::<u8>(a, off3::ARRAY_DATA + i) != 0 };
    for i in 0..DEX_MAX {
        let s = rd::<i32>(st, off3::ARRAY_DATA + i * 4).clamp(0, 3) as u8;
        let mut b = s;
        if flag(m, i) { b |= DXF_MALE; } if flag(f, i) { b |= DXF_FEMALE; }
        if flag(mc, i) { b |= DXF_MALE_COLOR; } if flag(fc, i) { b |= DXF_FEMALE_COLOR; }
        out[i] = b;
    }
    true
}
pub unsafe fn dex_set(monsno: u32, status: u8, sex: u32, color: bool) {
    if !(1..=DEX_MAX as u32).contains(&monsno) || !(DEX_SEE..=DEX_GET).contains(&status) || sex > 1 { return; }
    fp::<extern "C" fn(u32, i32, u32, i32, bool, *const u8)>(rva4::ZUKAN_SET_POKE)(monsno, status as i32, sex, 0, color, NULL)
}


// ---------------- v0.5.0: native overworld emotion balloons (verified, see balloon.rs header) ----------------
pub mod rva5 {
    pub const FC_SET_BALLOON: usize = 0x1E66A90;    // FieldCanvas::SetBalloon(int type, Transform target) : Balloon (static)
    pub const FC_DELETE_BALLOON: usize = 0x1E66B50; // FieldCanvas::DeleteBalloon(Balloon) (static)
}
pub mod off5 {
    pub const BALLOON_TARGET: usize = 0x20;         // Balloon.Target : Transform
}
/// Returns the pooled Balloon or null (no FieldCanvas / pool full). type must come from balloon::balloon_type.
pub unsafe fn set_balloon(ty: i32, target: Ptr) -> Ptr {
    if !(0..=crate::balloon::MAX_VERIFIED_TYPE).contains(&ty) || !alive(target) { return core::ptr::null_mut(); }
    fp::<extern "C" fn(i32, Ptr, *const u8) -> Ptr>(rva5::FC_SET_BALLOON)(ty, target, NULL)
}
pub unsafe fn delete_balloon(b: Ptr) { if !b.is_null() { fp::<extern "C" fn(Ptr, *const u8)>(rva5::FC_DELETE_BALLOON)(b, NULL) } }
