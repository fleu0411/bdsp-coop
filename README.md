# BDSP Co-op (Ryujinx)

See each other walking around Sinnoh in **Pokémon Brilliant Diamond** (exefs build ID F87FC6075104EC4D9642A4AA6BB22216) on Ryujinx.
Contains **no game files**: just our Rust Skyline plugin source + build, the open-source Skyline loader (subsdk9), a UDP relay server and a setup GUI.

## 3 steps
1. **Connor (host):** run BDSPCoop.exe → keep "I'm hosting" → **Start Host Server** → **Install to Ryujinx**. Read the green "Your LAN IP" to your brother. Keep the window open while playing.
2. **Brother:** run BDSPCoop.exe → "I'm joining" → type Connor's LAN IP, the same room code (CONN-01) and your name → **Install to Ryujinx**.
3. Both: Ryujinx → right-click Brilliant Diamond → Manage Mods → enable **BDSP_Coop** (the randomizer mod can stay on) → launch. Walk into the same area and you'll see each other.

Not on the same Wi-Fi? Connor forwards **UDP 27015** on his router and the brother uses Connor's public IP.

Logs (Ryujinx → Options → Settings → Logging → enable Guest): look for '[bdsp_coop] joined room CONN-01 as slot 0', '[bdsp_coop] peer slot 1 online' and '[bdsp_coop] spawned slot 1 in zone …'.
Turn rendering off without uninstalling: set render=0 in %APPDATA%\Ryujinx\sdcard\bdsp_coop.ini.

## Layout
- plugin/: Rust Skyline plugin (cargo skyline build --release)
- relay/relay_server.py: UDP relay (python relay_server.py --port 27015, or BDSPCoop.exe --relay)
- helper/: BDSPCoop GUI + payload/ (subsdk9, libbdsp_coop.nro)
- DESIGN_AND_STATUS.md: reverse-engineering notes and RVAs

Skyline loader: https://github.com/skyline-dev/skyline (MIT). skyline-rs: https://github.com/ultimate-research/skyline-rs (MIT).
