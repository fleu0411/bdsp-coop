//! v0.5.0 pure emote -> BDSP balloon mapping (no game / skyline deps; host-tested with
//! rustc --edition 2018 --test plugin/src/balloon.rs). Mirrored by relay/coop_shared.py EMOTES.
//!
//! Verified in exefs/main (Build ID F87FC607...) disassembly:
//!  * FieldCanvas::SetBalloon(int type, Transform target) static, RVA 0x1E66A90: returns null if FieldCanvas._instance
//!    == null (UnityEngine.Object::op_Equality 0x279E610), else tail-calls _setBalloon 0x1E705B0, which takes a FREE
//!    Balloon from the preallocated pool FieldCanvas._balloonArray (+0x30, BALLOON_MAX = 10; free = Target == null),
//!    sets Target(+0x20), Time = 0, UpdateBalloonPos, GameObject.SetActive(true), Balloon::PlayAnimation(type, atlas +0x50).
//!    Pool exhausted => returns null. No asset loads, no coroutines.
//!  * Balloon::PlayAnimation 0x20563F0 indexes Balloon.IconName[type] (27 entries, bounds-checked -> managed
//!    IndexOutOfRange throw), so only the verified types below are ever passed.
//!  * IconName (.cctor 0x2058B10 string literals) + tween switch (jump table @0x3BA0592):
//!    0 exclamation_01 Exclamation, 1 exclamation_02 ExclamationDouble, 2 heart Heart, 3 note_02 MusicalNote,
//!    4 note_03 MusicalNoteDouble, 5 notice Notice, 6 panic Panic, 7 question Question, 8 sad Sad, 9 silent Silent,
//!    10 sleepy Sleepy, 11 sparkle Sparkle, 12 stress Stress, 13 battle (Kutibue tween).
//!  * FieldCanvas::DeleteBalloon(Balloon) static 0x1E66B50: same null-instance guard, then _deleteBalloon 0x1E706E0
//!    (null-checks the balloon, bounds-checks Balloon.Index, 0.1 s fade, clears Target).
//!  * FieldCanvas::MyUpdate 0x1E70110 skips balloons whose Target == null (Unity fake-null), so a destroyed clone never
//!    makes the canvas touch a dead Transform.

pub const MAX_VERIFIED_TYPE: i32 = 13;
pub const BALLOON_SECS: f32 = 2.0;
pub const T_EXCLAIM: i32 = 0; pub const T_EXCLAIM2: i32 = 1; pub const T_HEART: i32 = 2; pub const T_NOTE: i32 = 3;
pub const T_NOTE2: i32 = 4; pub const T_NOTICE: i32 = 5; pub const T_PANIC: i32 = 6; pub const T_QUESTION: i32 = 7;
pub const T_SAD: i32 = 8; pub const T_SILENT: i32 = 9; pub const T_SLEEPY: i32 = 10; pub const T_SPARKLE: i32 = 11;
pub const T_STRESS: i32 = 12; pub const T_BATTLE: i32 = 13;

/// Relay emote code (EMOTE packet byte 1) -> verified BDSP balloon type. None = hop only.
pub fn balloon_type(code: u8) -> Option<i32> {
    let t = match code {
        1 => T_NOTICE,      // wave
        2 => T_HEART,       // heart
        3 => T_SPARKLE,     // shiny!
        4 => T_SILENT,      // wait!  ("...")
        5 => T_NOTE,        // heal
        6 => T_QUESTION,    // trade?
        7 => T_NOTE2,       // gg
        8 => T_EXCLAIM,     // !
        9 => T_QUESTION,    // ?
        10 => T_NOTE,       // music
        11 => T_PANIC,      // sweat
        12 => T_SLEEPY,     // sleep / zzz
        13 => T_SAD,        // sad
        14 => T_STRESS,     // angry
        15 => T_EXCLAIM2,   // follow me!
        16 => T_BATTLE,     // battle?
        _ => return None,
    };
    if (0..=MAX_VERIFIED_TYPE).contains(&t) { Some(t) } else { None }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn all_codes_map_inside_verified_range() {
        for c in 1..=16u8 { let t = balloon_type(c).expect("mapped"); assert!((0..=MAX_VERIFIED_TYPE).contains(&t)); }
    }
    #[test]
    fn unknown_codes_hop_only() {
        for c in [0u8, 17, 99, 255] { assert_eq!(balloon_type(c), None); }
    }
    #[test]
    fn specific_mapping() {
        assert_eq!(balloon_type(2), Some(T_HEART)); assert_eq!(balloon_type(3), Some(T_SPARKLE));
        assert_eq!(balloon_type(8), Some(0)); assert_eq!(balloon_type(16), Some(13)); assert_eq!(balloon_type(12), Some(10));
    }
}
