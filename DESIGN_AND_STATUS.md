# BDSP Co-op Mod — Design & Status (now v0.3; v0.1/v0.2 notes kept below)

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


---
# v0.3 update — live party sync, Soul-Link, gifting, built-in trading, warp-to-brother

All RVAs below were looked up in /workspace/bdsp-randomizer/work/dump/dump.cs for Build ID F87FC6075104EC4D9642A4AA6BB22216, and their ABI/field use was confirmed by disassembling main_text.bin (capstone). No il2cpp_* exports are used. Nothing is allocated on the managed heap. Every call runs on the Unity main thread from inside the real player's FieldPlayerEntity::OnUpdate.

## Newly verified RVAs / offsets
| What | RVA / offset | Verified detail |
|---|---|---|
| PlayerWork::get_playerParty() (static) | 0x1BB7340 | returns PlayerWork instance +0x698 (_playerParty) |
| PlayerWork::GetMoney() / SetMoney(int) | 0x1BBA490 / 0x1BBA430 | instance +0xEC = SaveData(+0x18).playerData(+0x90).mystatus(+0x38).gold(+0xC). SetMoney is a plain store with **no clamp**, so the plugin clamps to 0..999999. There is **no AddMoney** in this build. |
| PlayerWork::get_badge() | 0x1BB9F80 | instance +0xF2 = MYSTATUS.badge. It is the badge **count**: Battle.Logic.Setup::GetExpLevelCap does "if badge >= 8 then 100". |
| PlayerWork::get_playerFashion() / get_playerSex() | 0x1BB9230 / 0x1BB9090 | |
| PlayerWork::get_TureWalkMemberIndex() | 0x1BBF960 | party index of the walking (follow) Pokémon, MYSTATUS.turewalkMemberIndex |
| PlayerWork::get_isBattling() | 0x1BB98A0 | gift, trade and warp are refused while it is true |
| ItemWork::AddItem(int itemno, int num) | 0x21016C0 | static: w0, w1, x2 = MethodInfo |
| ItemWork::IsAddItem(int, int) | 0x2101820 | indexes a bounds-checked item list; out of range would throw, so itemno is pre-checked against 1..1822 (ItemNo.DATA_MAX = 1823) |
| ItemWork::SubItem | 0x2101770 | verified, not used (gifts are free) |
| PokeParty fields | m_member +0x10 (PokemonParam[]), m_memberCount +0x18 | GetMemberPointer 0x23B8840 confirms array data at +0x20 and bounds at +0x18 |
| CoreParam fields | m_coreData +0x10, m_calcData +0x18, m_accessor +0x20 | DATASIZE 328; PokemonParam.DATASIZE 344 |
| CoreParam::GetMonsNo / GetFormNo | 0x23A7440 / 0x23A7450 | thin accessor tail calls (x0 = this) |
| CoreParam::GetLevel / GetHp / GetMaxHp | 0x23A7040 / 0x23A6B80 / 0x23A6830 | |
| CoreParam::IsRare / GetItem / IsNull | 0x23AD6D0 / 0x23AC830 / 0x23AFB80 | |
| CoreParam::IsEgg(EggCheckType) | 0x23AC540 | w1 = 2 (BOTH_EGG) |
| CoreParam::GetPersonalRnd() | 0x23AD860 | u32 at core data +0 (unencrypted header). Used as the stable per-Pokémon id (pid). |
| Accessor::Serialize_FullData(void*) | 0x269FC70 | x2 = buf+0x148, then Serialize(core, calc): copies m_pCoreData 0x148 bytes and m_pCalcData 0x10 bytes (encoded form). It ends and restores fast mode itself. |
| Accessor::Deserialize_FullData(void*) | 0x269FD50 | Deserialize: MemCpy 0x148 bytes into m_pCoreData and 0x10 bytes into m_pCalcData, sets isEncoded = 1 and isFastMode = 0, then DecodeAndCheckIllegalWrite + UpdateChecksumAndEncode. This is an **in-place** overwrite of an existing party PokemonParam, so no allocation is needed. |
| Accessor.AccessState | isEncoded +0x20, isFastMode +0x21 | |
| BaseEntity::SetPositionDirect(Vector3) | 0x205AC60 | Transform::set_position(this+0x50, s0..s2), then the read-back is stored in +0x38 and +0x28 (worldPosition) |
Also checked but **not used**: PokeParty::ReplaceMember 0x23B91F0 (needs a new managed PokemonParam, which would mean allocation), PokemonParam::Serialize_Full/Deserialize_Full(byte[]) 0x23B8490/0x23B84B0 (need a managed byte[]), FieldManager::UI_onWazaFly(ZoneID,int) 0x1CE90D0, PlayerWork::SetWarpSorawotobu 0x1BB8EC0 and SetTransitionZone 0x1BB8500 (cross-zone warp candidates).

## Protocol v2
The header is unchanged (16 bytes, ver = 2; the relay still accepts v1). Relay-originated commands use sender slot 0xFE, and the plugin only accepts GIFT, TRADE_REQ, TRADE_COMMIT and WARP from slot 0xFE. Companion clients say HELLO with role byte = 1 and get slots 0x80 and up. The full byte layout is in the relay/relay_server.py docstring:
PARTY(8, 98 B: count, follow_idx, 6×{species u16, form u16, level u8, flags u8 [1 present, 2 shiny, 4 egg, 8 fainted], item u16, hp u16, maxhp u16, pid u32}), STATUS(9, 24 B: money, badges, sex, fashion, flags, zone, xyz), GIFT(10)/GIFT_ACK(11) 12 B, TRADE_REQ(12) 12 B, TRADE_DATA(13) 356 B (12-byte head + 344-byte PokemonParam), TRADE_COMMIT(14) 356 B, TRADE_ACK(15) 12 B, WARP(16) 20 B, WARP_ACK(17) 8 B, JSON(20) (companion ↔ relay only).
Status codes: 0 ok, 1 not ready, 2 invalid, 3 bag full, 4 mismatch, 5 other zone.
The plugin sends PARTY and STATUS when they change, plus every 2 s. They are snapshotted on the main thread every 1 s, and never during battle.

## Features
1. **Live dashboard** (BDSPCoop.exe → Live Co-op): both teams (species, level, HP bar, shiny in gold, fainted in red, held item id), badges, money and zone name (C/T/R zone codes are mapped to friendly names; other zones show their internal code). The **activity feed** reports catches, shinies, hatches, evolutions, faints, badges, zone changes, gifts, trades and warps. Event detection runs in relay/coop_logic.py by diffing pids.
2. **Soul-Link** tab: the first new catch per zone for each player is paired automatically. You can also pair or unpair by hand. Pairs are saved to %USERPROFILE%\BDSPCoop\soul_link.json. When a linked Pokémon faints, the feed shows a "SOUL-LINK BROKEN" alert that names its partner.
3. **Gifts**: money (1–999999, clamped so the total stays at or below 999999) or items (15 common items or any ID from 1 to 1822, quantity 1–999). The relay validates the gift and the receiving plugin checks IsAddItem first, then runs AddItem, or reads and writes money. The receiver answers with GIFT_ACK. Gifts are **free**: nothing is deducted from the sender. They are not retransmitted, so a lost UDP packet shows up as a missing receipt rather than a duplicate gift.
4. **Trading**: each player picks a slot and clicks Lock Offer, then both click Confirm. The relay then:
   1. Sends TRADE_REQ to both games (with the pid it expects). The plugin serializes the slot with Serialize_FullData.
   2. Checks the TRADE_DATA status, pid, species and data[0..4] == pid.
   3. Writes **both 344-byte .pb8 backups plus JSON metadata** to %USERPROFILE%\BDSPCoop\trade_backups (only on the host PC).
   4. Sends TRADE_COMMIT to each game with the peer's bytes. The plugin re-checks that the slot still holds the offered pid, runs Deserialize_FullData and answers TRADE_ACK with the new pid.
   The trade is done once both new pids match. Commits are retried every 2 s, and an "already applied" answer (status 4 with the right pid) counts as an ack. **Rollback:** if a player disconnects or the 20 s timeout passes, any side that already received the peer's Pokémon gets its original bytes written back. If something fails before commit, nothing is changed.
5. **Warp to brother**: a **same-zone** teleport only, using BaseEntity::SetPositionDirect to the brother's last STATE position. The plugin refuses it in another zone (status 5), in battle, or on the bike. **Cross-zone warp is not shipped.** The only verified entry points (FieldManager::UI_onWazaFly and PlayerWork::SetWarpSorawotobu/SetTransitionZone) depend on fly-menu and zone-transition state that has not been boot-tested, so calling them blindly could soft-lock or crash.
6. **Follow Pokémon and appearance**: STATUS carries sex and fashion, and PARTY carries follow_idx (get_TureWalkMemberIndex), which the dashboard shows. **Not rendered in-world.** The follow Pokémon is a FieldPokemonEntity whose model is loaded asynchronously per species, and per-player trainer models also need async asset loads with managed strings and delegates. That is impossible without the unexported il2cpp API. So the remote avatar still uses your own model (as in v0.2).
ini switches (all default 1): render, gifts, trades, warp.

## Live co-op battles
Not started (planned after v0.3 is boot-tested).

## Status: what is tested and how
- cargo skyline build --release: **0 errors, 0 warnings**. libbdsp_coop.nro is 249,856 bytes (NRO0) and is copied to helper/payload/.
- pytest: **28/28 pass** under xvfb. That covers relay v2 (hello and companion slots, v1 compatibility, state, party and status forwarding, late-companion snapshot, gift send/validate/ack, warp, spoof rejection), trading (atomic handshake with backups, rollback on disconnect, mismatch abort, commit retry, timeout rollback, offer validation), feed logic (catch, shiny, faint, badge, zone), Soul-Link (auto-pair, persistence, faint alert, manual pair and unpair), a real-UDP loopback companion client, and headless GUI tests (gift validation, party rows, summary, plus tabs and widget layout with a live refresh).
- **Not boot-tested on Ryujinx yet.** In particular these need a real run: party getters on the field thread, Deserialize_FullData on a live party slot (watch for a "bad egg" result, and check the summary screen after a trade), AddItem with the bag UI closed, and SetPositionDirect on the local player (grid and collision re-sync). Trade evolutions do not fire (no evolve-demo trigger), and the Pokédex is not updated for received Pokémon.


---
# v0.3.1 hotfix — boot crash in the Skyline loader (subsdk9)

**Symptom (from Connor's Ryujinx 1.4.0 logs):** BDSP 1.0.0 crashed on every launch while BDSP_Coop was enabled. The guest stack ran nn::init::Start → nnrtld+0x864 → **subsdk9+0x5194** → nn::socket::Initialize → detail::Initialize → InitializeCommon → CreateClientMonitorByHipc, and ended in nn::lmem::AllocateFromExpHeap with a **NULL heap head** (X0 = 0), which is an invalid read at address 0.

**Root cause, confirmed by disassembling the decompressed subsdk9 NSO** (the official skyline-dev/skyline 'beta' release from 2026-04-12, sha256 9959ecb1…7e29280, which matches skyline.zip byte for byte):
- Module init is \_\_custom_init at 0xC55C, which calls skyline_init and then skyline_main at text **0x7BC**. That code runs inside nnrtld's initializer pass in nn::init::Start, before the SDK runtime and heap are fully set up.
- At 0x7CC skyline_main calls **skyline_socket_init (0x5164)**: memalign(0x4000, 0x600000), then nn::socket::Initialize(pool, 0x600000, 0x20000, 14) at **0x5190**. The return address of that bl is **0x5194**, exactly the frame in the crash.
- Upstream's April 2026 commit "Fix unreliable logging happening on latest HOS" moved socket init into skyline_main, so it now happens at load time for every game. 0x7D0 (setup_socket_hooks at 0x5254) then stubs the game's Initialize×2/Finalize, and 0x834 (start_listen_thread at 0x51B4) starts the TCP logger on port 6969.
- **Our plugin was not the cause.** At the time of the crash, libbdsp_coop.nro had not even been loaded. Skyline loads plugins later, from its nn::fs::MountRom hook.

**Fix:**
1. helper/payload/subsdk9 is the upstream build with exactly **three instructions changed to NOP**: 0x7CC (skyline_socket_init), 0x7D0 (setup_socket_hooks) and 0x834 (start_listen_thread). The NSO is repacked with LZ4 and the segment SHA-256s are recomputed. tools/patch_subsdk9.py checks the original build's module id and the exact original bytes before patching (the original is kept in tools/orig/). The Skyline logger still writes to the Ryujinx Guest log through svcOutputDebugString. Its TCP send path is guarded by g_loggerInit, which is now never set.
2. libbdsp_coop.nro (plugin/src/sockinit.rs) now brings up sockets itself in #[skyline::main]. By then the MountRom hook has fired and the SDK heap exists. It calls nn::socket::Initialize(own 6 MB pool, 0x20000, 14), the same values upstream uses. If that succeeds, it stubs the game's nn::socket::Initialize(pool), Initialize(Config) and Finalize, found through nn::ro::LookupSymbol + A64HookFunction, exactly like upstream Skyline does. If the game had already initialised sockets, the call fails and the plugin keeps using the game's sockets. Networking only starts after this step.
- BDSP's main does import both nn::socket::Initialize overloads, so the game initialises sockets on its own later. That is why the stubs are needed.
- "KernelSvc ControlCodeMemory() = InvalidEnumValue" in the logs comes from Skyline's libnx JIT/virtmem probe in skyline_init. It is non-fatal: execution carried on past it into A64HookInit and the socket call. Skyline hooks are widely used on Ryujinx (e.g. Smash), but this is still the first real BDSP boot, so check the Guest log for '[bdsp_coop] v0.3.1 loading' and 'nn::socket initialized by plugin'.
- Tests: 31/31 pass, including new checks that the payload subsdk9 differs from upstream only by those three NOPs, that its hashes are valid, and that the nro is v0.3.1.



---
# v0.3.2 hotfix — ResultFsDefaultAllocatorAlreadyUsed at boot

**Symptom (Connor's v0.3.1 run on Ryujinx 1.4.0):** the socket fix worked. Skyline now logs "[skyline_main] Beginning initialization", installs its two inline hooks and logs "[DualLogger] Logger initialized". Then "ServiceAm SetTerminateResult: 0x00327602 = ResultFsDefaultAllocatorAlreadyUsed (2002-6459)" appears, and the abort's stack goes nn::fs::detail::Allocate ← SwitchPlayer.nss nnMain+0x98 ← nn::init::Start.

**Root cause (disassembly of the upstream subsdk9 text):** skyline_main (0x7BC) runs before nnMain. At **0x7DC** it calls **nn::fs::MountSdCardForDebug("sd")** (x0 = rodata 0x11128 "sd"; upstream source: nn::fs::MountSdCardForDebug("sd") right before new DualLogger()). That is the first nn::fs use in the process, so nn::fs locks in its default allocator. Unity's nnMain then calls nn::fs::SetAllocator, and nn::fs aborts with 2002-6459. Every other nn::fs call in subsdk9 (OpenFile/GetFileSize/ReadFile/OpenDirectory… at 0x70C8–0xAD48) belongs to the plugin manager (0x6FC0, 0xA9BC, 0xAC90). That code is only reached from the after-romfs task (0x4E8), which Skyline's nn::fs::MountRom hook runs after the game has installed its allocator. So 0x7DC is the **only** pre-nnMain nn::fs call. The two hooks in the log, 0xDB6F100 (nnSdk+0x1EE100) and 0xDCE4110 (nnSdk+0x363110), are skyline_main's A64HookFunction(nn::fs::MountRom) and A64HookFunction(nn::ro::Initialize) calls (0x870, 0x88C). Neither of them touches fs at boot.

**Fix:**
- subsdk9 now has **4 NOPs** relative to upstream: 0x7CC, 0x7D0 and 0x834 (the sockets fix from v0.3.1) plus **0x7DC (MountSdCardForDebug)**. tools/patch_subsdk9.py regenerates it from the pristine upstream file and checks the exact original bytes.
- libbdsp_coop.nro (plugin/src/sdmount.rs) mounts "sd" itself at the start of #[skyline::main]. That runs from the MountRom hook, after SetAllocator, so it is safe. It then reads sd:/bdsp_coop.ini and falls back to rom:/bdsp_coop.ini, which the installer always writes into the mod's romfs folder with identical contents. If the mount fails, the plugin logs the error code and still runs. The Guest log now shows "[bdsp_coop] v0.3.2 loading" and "[bdsp_coop] config loaded from sd:/bdsp_coop.ini" (or rom:).
- Nothing else in subsdk9 runs fs or socket code before nnMain. In plugin main, the code runs in this order: sd mount → install_hooks (fixed RVAs) → load_config (returns None instead of panicking if neither ini exists) → sockinit → network thread.



---
# v0.3.3 hotfix — InvalidCoreId when Skyline starts its plugin-loader thread

**Symptom (Connor's v0.3.2 run):** boot now reaches nnMain (sockets and the nn::fs allocator are fine). Then "KernelSvc CreateThread = **InvalidCoreId**" and ResultErrApplicationAborted (2162-0001). The stack goes nn::os::CreateThread ← **subsdk9+0xBF7C** ← nn::init::Start.

**Cause (disassembly):** 0xBF7C is the return address of the nn::os::CreateThread call at 0xBF78. That call is inside SafeTaskQueue::startThread(prio w1, core w2, stack x3) at 0xBF10, which passes w2 straight through as the ideal core (w6). Its only caller is Skyline's nn::fs::MountRom hook, at 0x590. It runs "mov x3,#0x10000; mov w2,#3; mov w1,#0x14" at 0x580..0x588, i.e. **ideal core 3**. Upstream Skyline is written for Smash-like titles that have core 3. BDSP's main.npdm only grants cores **0-2**, so the svc rejects core 3. The task-queue thread is the one that runs the plugin loader, and it is created right when the game mounts romfs. The thread's work is what Skyline waits for with WaitEvent.

**Fix:** subsdk9 patch (tools/patch_subsdk9.py, REPLACE table): the instruction at text 0x584 changes from "mov w2,#3" (62008052) to "mov w2,#2" (42008052), so the loader thread runs on core 2. The patch checks the original bytes. subsdk9 now differs from upstream by 4 NOPs plus this one word.

**CreateThread audit (all 3 call sites in subsdk9):** 0x5208 in start_listen_thread, core 0 (the call at 0x834 is NOPed anyway); 0x54A8 in Logger::StartThread, core 0 (valid; it ran fine in v0.3.2: "[DualLogger] Logger initialized"); 0xBF78 as described above (fixed). There are no SetThreadCoreMask or SetThreadIdealCore calls.

**Plugin load path:** Skyline's MountRom hook records g_RomMountStr = path + ":/" and the plugin manager (0x6FC0) builds <g_RomMountStr>"skyline/plugins" → **rom:/skyline/plugins**. It calls nn::ro::Initialize, then enumerates and reads each .nro with nn::fs (OpenDirectory, OpenFile and so on). The only other subsdk9 strings with a mount name are "rom:/" (initial value) and ":/" (suffix); there is no "sd:" use. So loading libbdsp_coop.nro needs **no SD mount and no main.npdm change**; the installer puts the .nro at romfs/skyline/plugins/. "sd:" matters only for our optional ini, which falls back to rom:.

**std::thread::spawn:** in this toolchain, std threads go through pthread_create in the game's own libc (nnSdk). That layer's default ideal core can't be verified here because we don't have the nnSdk binary. To rule out a repeat of InvalidCoreId, **the plugin no longer creates any threads**. net.rs is now a non-blocking UDP client that net::pump() drives from the real player's OnUpdate (after coop::tick) on the Unity main thread. The built .nro no longer imports pthread_create or nn::os::CreateThread (a test checks this). Trade-off: network traffic only flows while the field player is updating. During battles or other scenes the client stops pinging for a while, and the relay may time the player out after 10 s. The plugin re-joins on its own (12 s relay-silence rule), and gifts, trades and warps are refused in battle anyway.



---
# v0.3.4 hotfix: ResultFsNotMounted when reading sd:/bdsp_coop.ini

**Symptom (Connor's v0.3.3 run):** Skyline fully booted, loaded rom:/skyline/plugins/libbdsp_coop.nro, and the plugin ran main and installed all 6 hooks. It then logged "[bdsp_coop] sd: mount returned 0x320002; using rom:/bdsp_coop.ini", followed by "SetTerminateResult 0x0035f202 = ResultFsNotMounted (2002-6905)" with a stack inside libbdsp_coop.nro.
(0x320002 decodes as module 2 (fs), description 6400. That is not success; the mount did fail.)

**Cause:** even though the sd: mount failed, net::load_config still tried std::fs::read_to_string("sd:/bdsp_coop.ini") first. On nn::fs, opening a path on a mount point that is not mounted aborts the whole game with ResultFsNotMounted instead of returning an error. My v0.3.2 note assumed that a failed open would just fall back to rom:. That was wrong.

**Fix:** sdmount remembers whether the mount returned 0 (sdmount::ok()). load_config only opens sd:/bdsp_coop.ini when ok() is true. Otherwise it reads only rom:/bdsp_coop.ini, which the installer always writes to <mod>/romfs/bdsp_coop.ini with the same contents.
**Audit:** the only "sd:" path string in plugin/src is in net.rs load_config, and it is now guarded. Nothing else uses std::fs. The sdmount.rs and lib.rs mentions of "sd:" are log or comment text only.
**What runs after load_config:** sockinit::init(), which allocates a 6 MB pool (null-checked) and calls nn::socket::Initialize. If that succeeds, it looks up the three nn::socket symbols with nn::ro::LookupSymbol, and a symbol it can't find is skipped. Then net::start binds a non-blocking UDP socket and returns false if the bind fails. None of these steps abort on failure. Not yet exercised on Ryujinx.



## v0.4.0 (verified RVAs, build F87FC6075104EC4D9642A4AA6BB22216)
Each RVA below was checked in dump.cs and by disassembly:
- **PokeParty::RemoveMember(uint) 0x23B94E0**: checks idx<=5, count>0 and MonsNo!=0, then does Accessor::ClearData, scootOver 0x23B9780, m_memberCount-- and the marking fix-up.
- **PokeParty::AddMember 0x23B90F0** (the reference for withdraw): it requires count<=5, serializes the source, Deserialize_FullData into m_member[count] (all 6 objects are preallocated by .ctor 0x23B8E60), then count++. The plugin does the same with Deserialize_FullData(void*) 0x269FD50 and only increments after verifying the pid.
- **CoreParam::SetHp(uint) 0x23A6C00**: min(value, max HP), then the accessor setter.
- **ZukanWork::get_work() 0x1C756E0**: returns a 0x108-byte ZUKAN_WORK through x8 (copied from PlayerWork+0x130). Fields: get_status int[] at 0x0, male_color 0x8, female_color 0x10, male 0x18, female 0x20.
- **ZukanWork::SetPoke(uint monsno, GET_STATUS, Sex, int form, bool color) 0x1C73FF0**: bounds monsno-1<=0x1EC, sets status = max(old, new), and sets the gender/shiny flag by sex/color. GET_STATUS: NONE 0, UWASA 1, SEE 2, GET 3. Sex: MALE 0, FEMALE 1, UNKNOWN 2.
- **BaseEntity::OnEarlyUpdate 0x205AB50 / OnPostLateUpdate 0x205A790**: early sets world=saved=transform.pos and yaw=savedYaw=euler.y. Post-late does transform += world − saved and euler.y += yaw − savedYaw. BaseEntity.savedYawAngle is at 0x34 and savedPosition at 0x38. Root cause of the v0.3 flicker: x(n+1) = 2·target − x(n).
- Protocol v2 gained new types 18,19,21–26 (see relay_server.py). v0.3 clients ignore them.
- Boot fixes are unchanged: patched subsdk9, guarded sd: read, sockinit, and zero thread spawns (main-thread pump).
- Emotes use no new game RVA, only the existing clone position writes (a 250 ms Y hop).
- STATE packets now drop out-of-order sequence numbers.



## v0.4.1
- Remote avatar smoothing (plugin/src/smooth.rs, host-tested): animation gating, velocity-aware dead-reckoning (cap 20 u/s, <=100 ms, snap > 5 units), 1 - exp(-18 dt) smoothing. STATE send: 20 ms while changing, 100 ms idle heartbeat; party/status/dex/replies stay on 50 ms, PING 3 s.
- Keep-alive: hook on Sequencer::Update (dump.cs RVA 0x1A67B30, first four instructions are not PC-relative) calls net::pump_light() after the original: recv + HELLO/timeout + PING only, only after the first overworld frame. Relay TIMEOUT 10 s -> 45 s, client rejoin 12 s -> 50 s. Supersedes the 10 s / 12 s numbers above.

## v0.5.0 (2026-12-13)
### 1. In-game emotion balloons — verified in exefs/main disassembly (Build ID F87FC607...)
| What | RVA / offset |
|---|---|
| FieldCanvas::SetBalloon(int type, Transform target) : Balloon (static; returns null if FieldCanvas._instance == null via Object::op_Equality 0x279E610) | 0x1E66A90 |
| FieldCanvas::_setBalloon — takes a free Balloon from the preallocated pool _balloonArray (+0x30, BALLOON_MAX 10), Target(+0x20)=target, SetActive, PlayAnimation; pool full => null | 0x1E705B0 |
| FieldCanvas::DeleteBalloon(Balloon) (static, same null-instance guard) -> _deleteBalloon (null check, Index bounds check, 0.1 s fade) | 0x1E66B50 / 0x1E706E0 |
| FieldCanvas::MyUpdate skips balloons whose Target == null (destroyed clone is safe) | 0x1E70110 |
| Balloon::PlayAnimation(type, atlas): IconName[type] bounds-checked (27 entries), tween jump table @0x3BA0592 | 0x20563F0 |
Types (IconName from .cctor 0x2058B10): 0 exclamation, 1 exclamation x2, 2 heart, 3 note, 4 note x2, 5 notice, 6 panic, 7 question, 8 sad, 9 silent, 10 sleepy, 11 sparkle, 12 stress, 13 battle. Only 0..13 are ever passed (plugin/src/balloon.rs, mirrored in coop_shared.BALLOON_OF_CODE).
Lifecycle: balloon deleted after 2 s, before the clone is destroyed (peer left / zone change / battle), and pointers are just forgotten (never dereferenced) on scene change / field unload. The 250 ms hop always plays too (fallback when no FieldCanvas / pool full / balloons=0).
### 2. Walking Pokémon sync
Synced: species/form/shiny/level of party[PlayerWork.get_TureWalkMemberIndex 0x1BBF960] via the existing PARTY packet; shown in roster + app. follower=0 sets STATUS flag 4.
NOT rendered in-game in v0.5.0: BDSP's partner is a WalkingCharacterController created by FieldWalkingManager (LoadMD 0x20B82F0 -> Utils::LoadAsset 0x1D06900 "fieldwalking" bundle with an Action<object> callback; CreatePartner 0x20B8920 is a coroutine). Loading another species' model needs an async asset-bundle load + managed delegate from native code, which is not verified safe, so it is not shipped.
### 3. PvP vs brother's live team
Relay: pvp_challenge -> TEAM_REQ(27) to brother's game -> TEAM_DATA(28) per party slot (read-only cp_serialize, Accessor::Serialize_FullData 0x269FC70, out of battle) -> exact .pb8 files saved in ~/BDSPCoop/pvp_teams/ and listed in the app.
NOT done in v0.5.0: launching the in-game trainer battle (BATTLE_SETUP_PARAM / enemy PokeParty build) — not verified in disassembly, so not shipped.
### 4. Duplicate-name safeguard
Relay renames a second same-name player "Name (2)", warns companions, resolves the companion's own player by explicit slot > unique name > same host IP, and rejects warp/gift/PvP to yourself. App: resolve_me_brother() never returns me as brother, warns on mismatch/collision, and has a "Brother is:" picker.


## v0.5.1 (2026-12-13) - Room Code + Password (no IP typing)
BDSPCoop.exe Setup tab: host picks a Room Password (random by default) -> Start Host Server (also installs) -> shows a POKE-XXXX-XXXX-XXXX-XXXX Room Code (LAN first, then public IP via ipify + UPnP UDP port-forward) and Copy Invite (code + password). Joiner pastes the invite (or just the code) + password; wrong password is caught instantly (code is XOR-masked + HMAC-tagged, helper/room_invite.py). A raw ip[:port] still works. The Switch plugin is unchanged: the 8-letter room name is derived from the password (room_for) and the host relay only serves that room (Relay.allowed_room), answering others with a "Wrong room code or password" error that the dashboard shows. Blank password = old open CONN-01 behaviour. No gameplay/plugin changes.
