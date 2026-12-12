# BDSP Co-op Mod — Design & Status (v0.1 prototype)

Target: Pokémon Brilliant Diamond, exefs/main Build ID F87FC6075104EC4D9642A4AA6BB22216 (Ryujinx log reports display version 1.0.0 for Connor's install; all RVAs below are tied to this Build ID, not the version label). Title ID 0100000011D90000.

## 1. RVAs verified in /workspace/bdsp-randomizer/work/dump/dump.cs (IL2CPP dump of this exact binary)

### Local player state
| What | RVA / offset |
|---|---|
| EntityManager.get_activeFieldPlayer() | 0x1FF0030 (static backing field at EntityManager static+0x10) |
| FieldPlayerEntity::OnUpdate(float) — **hooked** | 0x2160390 |
| FieldPlayerEntity::OnLateUpdate(float) | 0x2160590 |
| FieldPlayerEntity::IsRun() / IsRideBicycle() | 0x21636E0 / 0x2163670 |
| FieldPlayerEntity::PlayNaminoriStart/Loop/End (surf) | 0x216AE00 / 0x216AF80 / 0x216AEC0 |
| BaseEntity.yawAngle / worldPosition (Vector3) | +0x24 / +0x28 |
| FieldObjectEntity.moveVector | +0x70 |
| FieldCharacterEntity._animationPlayer | +0xE0 |
| FieldPlayerEntity.InputMoveVector / FormType / currentForm / DashFlag | +0x208 / +0x228 / +0x294 / +0x1F1 |
| PlayerWork::get_zoneID() | 0x1BB9390 |
| PlayerWork::get_playerSex() / get_playerFashion() | 0x1BB9090 / 0x1BB9230 |
| FieldManager::get_Instance() / get_zoneID() / OnZoneChange(bool) | 0x1CDCD70 / 0x1CDD250 / 0x1CDE860 |
| FieldManager::OnSceneChange() / OnDestroy() | 0x1CE3900 / 0x1CDF4E0 |
| FieldConnector::UnloadField() (scene unload) | 0x1E74D30 |
| EntityManager::Add(BaseEntity) / Remove(BaseEntity) | 0x1FF11B0 / 0x1FF1500 |

### BDSP's own remote-player ("Opc" = Online Player Character) system — used by Union Room & Grand Underground
| What | RVA |
|---|---|
| OpcManager (abstract; _OpcControllers list +0x10) — CreateCharaData | 0x22052C0 |
| OpcManager::OpLoadCharacter(path, cb) (loads "persons/field/<asset>") | 0x2205540 |
| OpcManager::AddPosition(int idx, Vector2 pos, float rotY) | 0x2205B80 |
| OpcManager::RemoveCharacter(stationIndex) / RemoveAllCharacter() | 0x2205600 / 0x2205850 |
| UgOpcManager::CreateCharacter(INetData) (Underground) | 0x1E60110 |
| UnionOpcManager::CreateCharacter(INetData) (Union Room) | 0x1FD0E00 |
| OpcController::AddNextPosition(Vector2, float) / SetRotationY / MyUpdate / GetEntity | 0x2203DB0 / 0x2203E40 / 0x2204090 / 0x2204640 |
| OpcCharacterMove::SetEntity / Move(dt, Vector2) / SetRotY / Stop | 0x2203A60 / 0x2203AA0 / 0x2203BF0 / 0x2203BD0 |
| Utils::CreateNPC(Vector2Int grid, string assetPath, Action<FieldObjectEntity>) | 0x1D0BE90 |
| Utils::LoadAsset(path, Action<Object>, bool) | 0x1D06900 |
| UgFieldManager::CreateNPC(ZoneID) | 0x1C5D0B0 |
Data: OpcManager.CharaData {stationIndex,int assetName(string),colorId,avatarId,sexId}; JoinData {byte avatarId, byte colorId, Vector3 InitPos}; PosData {Vector3 pos, short rotY}; UnionCharacterTable.SheetSheet1 {int ID, string AssetName}; UgPlayerInfo {name,id,langID,sex,avatorID}. Note: Opc positions are **2D (x,z) + rotY** — the game itself syncs remote players that way.

### 60 FPS side check (randomizer)
- QualitySettings.set_vSyncCount has **no managed wrapper and no managed caller** in this binary (only the native icall name string "UnityEngine.QualitySettings::set_vSyncCount" at image 0x389113A). So vSyncCount comes from the QualitySettings asset (globalgamemanagers), not code. There is **no RVA/instruction to patch** for it in exefs/main.
- QualitySettings.get_vSyncCount = 0x27A85C0; called only by Dpr.UI.UIManager::Fps (0x1D73910: returns 60 / vSyncCount).
- Application.set_targetFrameRate = 0x27D4D40; single caller Sequencer.Awake: 0x1A662B8 "mov w0,#0x1e" (IPS offset 0x1A663B8) — this is what the randomizer's 60 FPS patch edits.
- ⚠ The randomizer v0.1.1 notes said a "vSyncCount 2→1" ExeFS patch was added; per this dump there is no managed vSyncCount setter to patch, so that change should be re-checked. A real fix would be either editing vSyncCount in the RomFS QualitySettings asset or calling the icall from a Skyline plugin (il2cpp_resolve_icall). Connor currently uses Ryujinx VSync-off instead, which works.

## 2. Architecture
Ryujinx (game) ←→ Skyline plugin libbdsp_coop.nro ←UDP→ relay_server.py ←UDP→ brother's Ryujinx.
- **Loader:** Skyline (exefs/subsdk9 from skyline-dev/skyline beta release) + plugin at romfs/skyline/plugins/. Ryujinx loads exefs subsdk replacements from mod folders. Smash's main.npdm from skyline.zip is deliberately **not** shipped (wrong title).
- **Protocol** (little-endian): 16-byte header "BDCO", ver, type, slot, pad, room[8]; HELLO(name16, avatar, sex) → WELCOME(slot,max); STATE(seq u32, zone u16, anim u8, flags u8 [run/bike/surf], x,y,z,yaw f32) at ~15 Hz; PING every 3 s; BYE; PEER_LEFT; FULL. Server drops a peer after 10 s silence and sends late joiners a snapshot.
- **Plugin:** hooks FieldPlayerEntity::OnUpdate, reads pos/yaw/form, calls IsRun/IsRideBicycle and PlayerWork.get_zoneID, and puts that in shared state; a network thread (std::net::UdpSocket on the Skyline std) sends it and keeps a table of remote players, dropping anyone with no update for 10 s. Config: sd:/bdsp_coop.ini, falling back to rom:/bdsp_coop.ini.

## 3. What compiled and was tested
- Rust + rustup + cargo-skyline 3.5.0 + skyline-v3 toolchain installed on the box (cargo skyline update-std run without prompts).
- **plugin/target/aarch64-skyline-switch/release/libbdsp_coop.nro — real build, 100 KB, NRO0 magic checks out.** It has not been boot-tested on Ryujinx yet.
- relay/relay_server.py: 6/6 tests pass (slot assignment, forwarding across zone changes, late-join snapshot, room isolation and spoof rejection, heartbeat timeout and BYE, room full, plus a real two-client UDP loopback with 20 moves).
- helper/bdsp_coop_setup.py (Tk: Server IP / Port / Room / Name → Save): installs into %APPDATA%\Ryujinx\mods\contents\0100000011d90000\BDSP_Coop\ and writes sdcard\bdsp_coop.ini. Install-layout test passes. A Windows exe is not built yet (use PyInstaller or the repo CI).

## 4. Not done yet (honest status)
- **The remote avatar is not spawned yet.** v0.1 syncs state end to end but does not draw your brother. Planned spawn path (v0.2): when a remote player's zone matches yours, call Utils.CreateNPC(grid, "persons/field/<UnionCharacterTable AssetName for avatar/sex>", cb) as a coroutine on FieldManager. That needs il2cpp_string_new and a delegate built through the il2cpp API exports. Then drive the entity each frame with OpcCharacterMove (SetEntity, Move(dt, Vector2(x,z)), SetRotY(yaw)) or write worldPosition/yaw directly. On zone change or UnloadField, destroy it and call EntityManager.Remove. A fallback is to reuse UgOpcManager.CreateCharacter with a synthetic ANetData<JoinData>.
- Not yet confirmed: whether the stock skyline subsdk9 boots BDSP on Ryujinx 1.4.0 without a BDSP-specific main.npdm, and whether guest sockets reach the relay through Ryujinx's BSD service.

## 5. What Connor should test (v0.1 smoke test)
1. On one PC: python relay/relay_server.py --port 27015 (open or forward UDP 27015 if the brother is remote; otherwise use LAN IPs).
2. Put helper/payload (subsdk9 + libbdsp_coop.nro) next to bdsp_coop_setup.py, run it, enter server IP, 27015, CONN-01, name, and click Save. Enable BDSP_Coop in Manage Mods. The randomizer mod can stay on.
3. Boot the game with Ryujinx logging on (Guest + Info). Success looks like: the game boots, and the log has "[bdsp_coop] loading" and "joined room CONN-01 as slot 0". The relay console stays quiet while it is working; you can add prints if needed.
4. If the game crashes at boot, send the log. Most likely cause: Skyline needs a BDSP main.npdm. Fix: use Connor's own main.npdm (we have his dump).

## Files
relay/relay_server.py, relay/tests/ · plugin/ (Cargo.toml, src/lib.rs, built .nro) · helper/bdsp_coop_setup.py, helper/payload/ · bdsp_coop.ini.example · build.log


---
# v0.2 update — remote player rendering

## Spawn mechanism (no delegates, no string allocation, no async loads)
The IL2CPP API (il2cpp_object_new / il2cpp_string_new / gchandles) is **not exported** by this exefs/main (verified: no il2cpp_* dynsym strings), so Utils.CreateNPC (needs a managed Action + string) was rejected as fragile.
Instead each remote avatar is a **synchronous clone of the local FieldPlayerEntity** via Object::Instantiate(Object) (0x27A0F80), made on the main thread from inside the real player's OnUpdate.
Verified lifecycle of the clone (disassembly):
- FieldPlayerEntity::Awake (0x215FBF0) → BaseEntity::Awake (0x205A420): GetComponent<ABSAnimationComponent>, cache transform, EntityManager::Add (0x1FF11B0). Add only sets activeFieldPlayer if it is **null** (op_Equality check on static+0x10), so the real player stays active.
- BaseEntity::OnEnable registers Sequencer tick delegates (game-owned); FieldPlayerEntity::OnEnable sets up materials and context-menu items.
- Our hooks on FieldPlayerEntity::OnUpdate (0x2160390) and OnLateUpdate (0x2160590) **return immediately for clones**, so clones never read input, move or touch the camera. The real player is still confirmed each frame with this == EntityManager::get_activeFieldPlayer() (0x1FF0030).
- Despawn: Object::Destroy(Component::get_gameObject(clone)) → BaseEntity::OnDestroy → EntityManager::Remove (clean).

## Per-frame driving (main thread)
Set clone worldPosition +0x28, yawAngle +0x24 and moveVector +0x70 = 0. Then Transform::set_position (0x29B1DF0, Vector3 in s0–s2) and set_eulerAngles (0x29B20E0) (both ABI-checked by disassembly). Positions are smoothed (12/s lerp, snap if more than 5 units away, shortest-path yaw).
Animation: the sender transmits its AnimationPlayer.currentIndex (_animationPlayer +0xE0 → +0x90). The receiver calls AnimationPlayer::Play(int, float, float) (0x23F6EA0; w1, s0, s1 checked), bounds-checked against _playables (+0x48, Il2CppArray length +0x18), so walk, run and idle clips mirror the peer exactly.

## Safety guards
- Spawning happens only inside the real player's OnUpdate (field loaded, player exists), only when the peer's zone_id == local zone_id, only 1.5 s after any zone, scene or battle transition, and only while the local player is not on a bike (so no bike mesh is cloned). Spawn retry cooldown is 3 s.
- Every Unity object is checked with Object::op_Implicit (0x27A0CC0) before use. Destroyed clones are dropped.
- All remotes are despawned **before** FieldConnector::UnloadField (0x1E74D30), FieldManager::OnSceneChange (0x1CE3900), OnZoneChange (0x1CDE860) and EncountStart (0x1CE5690, battles). This means no dangling pointers survive scene unloads.
- The main thread only uses try_lock on shared network state and never blocks. Bad packets (NaN or huge coordinates) are dropped. Peers time out after 10 s. The client rejoins if the relay is silent for 12 s.
- Kill switch: render=0 in bdsp_coop.ini.

## Known limitations
- Your brother appears with **your** trainer model and outfit (the clone copies the local model). Per-sex models need async asset loading (v0.3).
- Bike and surf are shown as walking poses.
- Not yet boot-tested on real Ryujinx.

## Build/test
cargo skyline build --release: 0 warnings, 0 errors. libbdsp_coop.nro is 221 KB (NRO0). Python: 9/9 tests (relay + GUI install/validation + threaded host server).
