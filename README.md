# BDSP Co-op (Ryujinx) — v0.3.4

See each other walking around Sinnoh in **Pokémon Brilliant Diamond** (exefs build ID F87FC6075104EC4D9642A4AA6BB22216) on Ryujinx. Also: watch both teams live, Soul-Link, send gifts, trade Pokémon and warp to your brother.
Contains **no game files**: just our Rust Skyline plugin source + build, the open-source Skyline loader (subsdk9), a UDP relay server and the BDSPCoop companion app.

## 3 steps (Setup tab)
1. **Connor (host):** run BDSPCoop.exe → keep "I'm hosting" → **Start Host Server** → **Install to Ryujinx**. Read the green "Your LAN IP" to your brother. Keep the window open while playing.
2. **Brother:** run BDSPCoop.exe → "I'm joining" → type Connor's LAN IP, the same room code (CONN-01) and your name → **Install to Ryujinx**.
3. Both: Ryujinx → right-click Brilliant Diamond → Manage Mods → enable **BDSP_Coop** (the randomizer mod can stay on) → launch.

Not on the same Wi-Fi? Connor forwards **UDP 27015** on his router and the brother uses Connor's public IP.

## Companion tabs (v0.3)
- **Live Co-op:** click **Connect dashboard**. It uses the Setup tab's IP, port, room and name, and the name must match your in-game co-op name. You get both teams with HP bars, shiny and fainted markers, badges, money and area, plus the live activity feed. **Warp to brother** teleports you to him when you're both in the same area.
- **Soul-Link:** auto-pairs the first catch on each route and shouts when a linked Pokémon faints. Pairs are saved to %USERPROFILE%\BDSPCoop\soul_link.json.
- **Gift:** send Pokédollars or items (Poké/Great/Ultra/Master Balls, Potions, Revives, Rare Candy, Repels, or any item ID). Gifts are free. The receiver has to be in the overworld (not in a battle).
- **Trade:** select a party Pokémon → **Lock Offer**. When both offers show, both click **Confirm Trade**. Both Pokémon are backed up first on the host PC, in %USERPROFILE%\BDSPCoop\trade_backups (.pb8 files that PKHeX can open). If anything fails mid-trade, it is rolled back.

Logs (Ryujinx → Options → Settings → Logging → enable Guest): look for '[bdsp_coop] v0.3 loading', 'joined room CONN-01 as slot 0', 'gift:', 'trade N:' and 'warped to brother'.
Turn features off in %APPDATA%\Ryujinx\sdcard\bdsp_coop.ini: render=0 / gifts=0 / trades=0 / warp=0.

**v0.3.3:** fixes the third boot crash (InvalidCoreId: Skyline started its plugin-loader thread on core 3, but Brilliant Diamond only allows cores 0-2). The plugin also no longer starts its own threads. Guest log should show "[bdsp_coop] v0.3.3 loading".

**v0.3.2:** fixes the second boot crash (ResultFsDefaultAllocatorAlreadyUsed: the loader mounted the SD card before the game set up its file system; the plugin now mounts it later). Guest log should show "[bdsp_coop] v0.3.2 loading" and "config loaded from sd:/bdsp_coop.ini".

**v0.3.1:** fixes the crash on game launch (the bundled Skyline loader initialised sockets too early; see DESIGN_AND_STATUS.md). In the Ryujinx Guest log you should now see "[bdsp_coop] v0.3.1 loading" and "nn::socket initialized by plugin".

**Status:** everything compiles, and 28 automated tests pass. The v0.3 in-game features (party read, gifts, trades, warp) have **not been boot-tested on Ryujinx yet**, so do a test trade with throwaway Pokémon first. Cross-zone warp, in-world follow Pokémon and per-player trainer models are not in this version (see DESIGN_AND_STATUS.md).

## Layout
- plugin/: Rust Skyline plugin (cargo skyline build --release)
- relay/relay_server.py: UDP relay, protocol v2 (python relay_server.py --port 27015, or BDSPCoop.exe --relay)
- relay/coop_logic.py, relay/coop_data.py: companion logic (feed, Soul-Link, client) and species/zone tables
- helper/: BDSPCoop companion GUI + payload/ (subsdk9, libbdsp_coop.nro)
- DESIGN_AND_STATUS.md: reverse-engineering notes, RVAs and packet layout

Skyline loader: https://github.com/skyline-dev/skyline (MIT). skyline-rs: https://github.com/ultimate-research/skyline-rs (MIT).
