r"""BDSP Co-op companion (v0.5.1) - setup + live co-op dashboard for Ryujinx.
Tabs: Setup | Live Co-op | Sinnoh Map | Shared Box | Soul-Link | Gift | Trade.
HOST (Connor):  pick a Room Password -> Start Host Server (installs + makes a POKE-... Room Code) -> Copy Invite.
JOIN (brother): paste the Room Code + Password -> Install to Ryujinx. (A raw ip[:port] still works in the Room Code box.)
Installs into %APPDATA%\Ryujinx\mods\contents\0100000011d90000\BDSP_Coop\
    exefs\subsdk9                          (Skyline loader, open source)
    romfs\skyline\plugins\libbdsp_coop.nro (co-op plugin)
    romfs\bdsp_coop.ini                    (settings; plugin reads rom:/bdsp_coop.ini)
and also writes %APPDATA%\Ryujinx\sdcard\bdsp_coop.ini (sd:/bdsp_coop.ini)."""
import json, os, shutil, socket, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "relay")); sys.path.insert(0, HERE)
import relay_server  # noqa: E402  (bundled into the exe by PyInstaller)
import room_invite as RI  # noqa: E402
import coop_logic as L  # noqa: E402
import coop_shared as CS  # noqa: E402

VERSION = "0.5.1"
TABS = ["Setup", "Live Co-op", "Sinnoh Map", "Shared Box", "Soul-Link", "Gift", "Trade"]
FEATURES = [("shared_box", "Shared PC Box"), ("shared_dex", "Shared Pokedex"), ("aura", "Proximity Aura (slow heal near brother)"), ("emotes", "Emotes"),
            ("balloons", "In-game emotion balloons"), ("follower", "Walking Pokemon sync"), ("pvp", "PvP (share my team for Battle)")]
DATA_DIR = os.path.join(os.path.expanduser("~"), "BDSPCoop")

TID = "0100000011d90000"
MOD_NAME = "BDSP_Coop"
PAYLOAD = os.path.join(getattr(sys, "_MEIPASS", HERE), "payload")
RED, RED_DK, BG, CARD, FG, MUTED, OK, ERR = "#d7263d", "#a51c2e", "#1e1f22", "#2b2d31", "#f2f2f4", "#9a9ca3", "#3fbf6f", "#ff5c6c"


def lan_ip():
    """Best-guess LAN IPv4 (no packets are actually sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1)); return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def ryujinx_dir():
    r"""%APPDATA%\Ryujinx, or a portable Ryujinx folder next to this exe if present."""
    portable = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "portable")
    if os.path.isdir(portable): return portable
    return os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Ryujinx")


def ini_text(ip, port, room, name, features=None):
    feats = "".join(f"{k}={0 if features and features.get(k) is False else 1}\n" for k, _ in FEATURES)
    return f"[coop]\nserver_ip={ip}\nserver_port={port}\nroom={room}\nname={name}\nrender=1\ngifts=1\ntrades=1\nwarp=1\n" + feats


def resolve_connection(mode, code_text, password, port, name):
    """Setup-tab inputs -> (ip, port, room, name). Host = this PC; join = decoded from the Room Code (or a raw ip[:port]). Raises ValueError."""
    password = (password or "").strip()
    if mode == "host": ip, port, room = "127.0.0.1", port, RI.room_for(password)
    else: ip, port, room = RI.resolve_join(code_text, password)
    err = validate(ip, port, room, name)
    if err: raise ValueError(err)
    return ip, str(port), room, name


def validate(ip, port, room, name):
    try: socket.inet_aton(ip)
    except OSError: return "Server IP must look like 192.168.1.23"
    if not str(port).isdigit() or not 1 <= int(port) <= 65535: return "Port must be a number (default 27015)"
    if not 1 <= len(room) <= 8: return "Room code must be 1-8 characters (e.g. CONN-01)"
    if not name: return "Enter a player name"
    return None


def install(ip, port, room, name, root=None, features=None):
    root = root or ryujinx_dir()
    mod = os.path.join(root, "mods", "contents", TID, MOD_NAME)
    files = [("subsdk9", ("exefs", "subsdk9")), ("libbdsp_coop.nro", ("romfs", "skyline", "plugins", "libbdsp_coop.nro"))]
    for src_name, rel in files:
        src = os.path.join(PAYLOAD, src_name)
        if not os.path.exists(src): raise FileNotFoundError(f"missing payload file {src_name}")
        dst = os.path.join(mod, *rel); os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.copy2(src, dst)
    text = ini_text(ip, port, room.upper(), name[:16], features)
    for p in (os.path.join(mod, "romfs", "bdsp_coop.ini"), os.path.join(root, "sdcard", "bdsp_coop.ini")):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", newline="\n") as f: f.write(text)
    return mod


def gift_request(to_slot, kind, item_text, amount_text):
    """Validates Gift-tab input -> relay JSON command (or raises ValueError with a friendly message)."""
    try: amount = int(str(amount_text).strip())
    except ValueError: raise ValueError("Amount must be a number")
    if kind == "money":
        if not 1 <= amount <= relay_server.MONEY_MAX: raise ValueError("Pokedollars must be 1-999999")
        return {"op": "gift", "to": to_slot, "kind": "money", "item": 0, "amount": amount}
    named = dict(L.GIFT_ITEMS)
    item_text = str(item_text).strip()
    item = named.get(item_text.split(" (#")[0]) if not item_text.isdigit() else int(item_text)
    if item is None or not 1 <= item <= relay_server.ITEM_MAX: raise ValueError("Pick an item or type an item ID 1-1822")
    if not 1 <= amount <= relay_server.QTY_MAX: raise ValueError("Quantity must be 1-999")
    return {"op": "gift", "to": to_slot, "kind": "item", "item": item, "amount": amount}


def party_rows(dash, slot):
    """Display rows for one player's party: (label, hp_text, hp_fraction, shiny, fainted)."""
    p = dash.live.party.get(slot); rows = []
    for i in range(6):
        m = p["mons"][i] if p else None
        if not m: rows.append((f"{i + 1}. -", "", 0.0, False, False)); continue
        frac = (m["hp"] / m["maxhp"]) if m["maxhp"] else 0.0
        item = f"  @item {m['item']}" if m["item"] else ""
        rows.append((f"{i + 1}. {L.mon_label(m)}{item}", f"{m['hp']}/{m['maxhp']}", max(0.0, min(1.0, frac)), m["shiny"], m["fainted"]))
    return rows


def player_summary(dash, slot):
    st = dash.live.status.get(slot)
    if not st: return f"{dash.live.name(slot)} - waiting for game data"
    return f"{dash.live.name(slot)}  |  {st['badges']} badges  |  P{st['money']:,}  |  {L.zone_name(st['zone'])}"


def box_rows(dash):
    """30 Shared Box cells: (text, shiny, locked)."""
    out = []
    locked = set(dash.box.get("locked", []))
    for i, e in enumerate(dash.box.get("slots", [None] * CS.BOX_SLOTS)[:CS.BOX_SLOTS]):
        if not e: out.append((f"{i + 1}\n-", False, i in locked)); continue
        out.append((f"{i + 1}  {'* ' if e.get('shiny') else ''}{L.species_name(e.get('species', 0))}\nLv{e.get('level', '?')}  by {e.get('depositor', '?')}", bool(e.get("shiny")), i in locked or bool(e.get("pending"))))
    return out


def aura_text(dash, a, b):
    if a is None or b is None: return ""
    active, d = dash.aura(a, b)
    if active: return f"Proximity Aura ACTIVE - {d:.1f}m apart (slow heal for non-fainted Pokemon)"
    return f"Same area - {d:.1f}m apart (aura at {CS.AURA_RANGE:.0f}m)" if d is not None else "Different areas - aura off"


def dex_text(dash):
    d = dash.dex
    return f"Shared Pokedex {'ON' if d.get('enabled', True) else 'OFF'}: Seen {d.get('seen', 0)}/{CS.DEX_N}   Caught {d.get('caught', 0)}/{CS.DEX_N}"


MAP_W, MAP_H = 700, 490


def map_xy(x, y):
    return x * MAP_W / 1000.0, y * MAP_H / 700.0


class App:
    def __init__(self):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.server = None; self.client = None
        self.dash = L.Dashboard(os.path.join(DATA_DIR, "soul_link.json"))
        w = self.w = tk.Tk(); w.title(f"BDSP Co-op {VERSION}"); w.configure(bg=BG); w.geometry("820x760")
        st = ttk.Style(w); st.theme_use("clam")
        st.configure("TNotebook", background=BG, borderwidth=0); st.configure("TNotebook.Tab", background=CARD, foreground=FG, padding=(12, 5))
        st.map("TNotebook.Tab", background=[("selected", RED)], foreground=[("selected", "white")])
        tk.Label(w, text="BDSP Co-op", bg=RED, fg="white", font=("Segoe UI", 16, "bold"), anchor="w", padx=14, pady=8).pack(fill="x")
        nb = self.nb = ttk.Notebook(w); nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.tabs = {}
        for name in TABS:
            fr = tk.Frame(nb, bg=BG); nb.add(fr, text=name); self.tabs[name] = fr
        self.build_setup(self.tabs["Setup"]); self.build_live(self.tabs["Live Co-op"]); self.build_soul(self.tabs["Soul-Link"])
        self.build_gift(self.tabs["Gift"]); self.build_trade(self.tabs["Trade"])
        self.build_map(self.tabs["Sinnoh Map"]); self.build_box(self.tabs["Shared Box"])
        self.on_mode(); w.protocol("WM_DELETE_WINDOW", self.quit); self.tick()

    # ---------------- Setup (unchanged 1-click flow) ----------------
    def build_setup(self, w):
        tk = self.tk; f = ("Segoe UI", 10); fb = ("Segoe UI", 11, "bold")
        card = tk.Frame(w, bg=CARD, padx=14, pady=10); card.pack(fill="x", padx=12, pady=(12, 6))
        self.mode = tk.StringVar(value="host")
        mrow = tk.Frame(card, bg=CARD); mrow.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        for val, txt in (("host", "I'm hosting (Connor)"), ("join", "I'm joining (brother)")):
            tk.Radiobutton(mrow, text=txt, value=val, variable=self.mode, command=self.on_mode, bg=CARD, fg=FG, selectcolor=BG,
                           activebackground=CARD, activeforeground=FG, font=fb).pack(side="left", padx=(0, 14))
        self.vars = {}
        self.lbls = {}
        rows = [("Room Code", "code", ""), ("Room Password", "pw", RI.random_password()), ("Your name", "name", "Connor"), ("Port", "port", str(RI.DEFAULT_PORT))]
        for i, (lbl, key, d) in enumerate(rows, start=1):
            self.lbls[key] = tk.Label(card, text=lbl, bg=CARD, fg=FG, font=f); self.lbls[key].grid(row=i, column=0, sticky="e", padx=(0, 8), pady=3)
            v = tk.StringVar(value=d); self.vars[key] = v
            e = tk.Entry(card, textvariable=v, width=34, bg=BG, fg=FG, insertbackground=FG, relief="flat", font=f)
            e.grid(row=i, column=1, sticky="w", pady=3)
            if key == "code": self.code_entry = e
        self.hint = tk.Label(card, text="", bg=CARD, fg=MUTED, font=f, justify="left", anchor="w", wraplength=620); self.hint.grid(row=5, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.lan = lan_ip()
        frow = tk.Frame(card, bg=CARD); frow.grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.feat = {}
        for k, txt in FEATURES:
            v = tk.BooleanVar(value=True); self.feat[k] = v
            tk.Checkbutton(frow, text=txt, variable=v, bg=CARD, fg=FG, selectcolor=BG, activebackground=CARD, activeforeground=FG).pack(side="left", padx=(0, 8))
        host = tk.Frame(w, bg=CARD, padx=14, pady=10); host.pack(fill="x", padx=12, pady=6); self.host_frame = host
        self.host_btn = tk.Button(host, text="Start Host Server", command=self.toggle_server, bg="#3a3c42", fg=FG, activebackground="#4a4c52", relief="flat", font=fb, padx=12, pady=4)
        self.host_btn.pack(anchor="w")
        self.inv_row = tk.Frame(host, bg=CARD)
        self.inv_var = tk.StringVar()
        tk.Entry(self.inv_row, textvariable=self.inv_var, state="readonly", readonlybackground=BG, fg=OK, relief="flat", font=("Consolas", 13, "bold"), width=28).pack(side="left")
        tk.Button(self.inv_row, text="Copy Invite", command=self.copy_invite, bg=RED, fg="white", activebackground=RED_DK, relief="flat", font=fb, padx=10).pack(side="left", padx=8)
        self.inv_note = tk.Label(host, text="", bg=CARD, fg=MUTED, font=f, justify="left", anchor="w", wraplength=620)
        self.host_status = tk.Label(host, text="Server stopped", bg=CARD, fg=MUTED, font=f, justify="left", anchor="w"); self.host_status.pack(anchor="w", pady=(6, 0))
        bot = tk.Frame(w, bg=BG, padx=12, pady=8); bot.pack(fill="x"); self.bot = bot
        tk.Button(bot, text="Install to Ryujinx", command=self.do_install, bg=RED, fg="white", activebackground=RED_DK, activeforeground="white",
                  relief="flat", font=("Segoe UI", 13, "bold"), padx=24, pady=8).pack(fill="x")
        self.msg = tk.Label(bot, text=f"Ryujinx folder: {ryujinx_dir()}", bg=BG, fg=MUTED, font=f, wraplength=640, justify="left"); self.msg.pack(anchor="w", pady=(8, 0))
        self._pub = None; self.invite = ""

    def connection(self):
        """-> (ip, port, room, name); shows the problem and returns None on bad input."""
        v = {k: x.get().strip() for k, x in self.vars.items()}
        try: return resolve_connection(self.mode.get(), v["code"], v["pw"], v["port"], v["name"])
        except ValueError as e:
            self.msg.configure(text=str(e), fg=ERR); self.conn_lbl_set(str(e)); return None

    def conn_lbl_set(self, text):
        if hasattr(self, "conn_lbl"): self.conn_lbl.configure(text=text, fg=ERR)

    def copy_invite(self):
        if not self.invite: return
        self.w.clipboard_clear(); self.w.clipboard_append(RI.invite_text(self.invite, self.vars["pw"].get().strip()))
        self.msg.configure(text="Invite copied (Room Code + Password) - send it to your brother!", fg=OK)

    # ---------------- Live Co-op ----------------
    def build_live(self, w):
        tk = self.tk
        top = tk.Frame(w, bg=BG); top.pack(fill="x", padx=10, pady=6)
        self.conn_btn = tk.Button(top, text="Connect dashboard", command=self.toggle_client, bg=RED, fg="white", relief="flat", font=("Segoe UI", 10, "bold"), padx=10)
        self.conn_btn.pack(side="left")
        self.warp_btn = tk.Button(top, text="Warp to brother (same area)", command=self.do_warp, bg="#3a3c42", fg=FG, relief="flat", padx=10); self.warp_btn.pack(side="left", padx=8)
        self.conn_lbl = tk.Label(top, text="Not connected (uses the Setup tab's IP / port / room / name)", bg=BG, fg=MUTED); self.conn_lbl.pack(side="left")
        self.aura_lbl = tk.Label(w, text="", bg=BG, fg=OK, font=("Segoe UI", 10, "bold"), anchor="w"); self.aura_lbl.pack(fill="x", padx=12)
        self.banner_lbl = tk.Label(w, text="", bg=BG, fg="#ffd84a", font=("Segoe UI", 12, "bold"), anchor="w"); self.banner_lbl.pack(fill="x", padx=12)
        erow = tk.Frame(w, bg=BG); erow.pack(fill="x", padx=10, pady=2)
        for key in CS.EMOTE_ORDER:
            code, icon, label = CS.EMOTES[key]
            tk.Button(erow, text=f"{icon} {label}", command=lambda k=key: self.send({"op": "emote", "emote": k}), bg="#3a3c42", fg=FG, relief="flat", padx=6).pack(side="left", padx=2)
        crow = tk.Frame(w, bg=BG); crow.pack(fill="x", padx=10, pady=2)
        tk.Label(crow, text="Callouts:", bg=BG, fg=MUTED).pack(side="left")
        for key in CS.CALLOUT_ORDER[:8]:
            code, icon, label = CS.EMOTES[key]
            tk.Button(crow, text=f"{icon} {label}", command=lambda k=key: self.send({"op": "emote", "emote": k}), bg="#3a3c42", fg=FG, relief="flat", padx=4).pack(side="left", padx=1)
        brow = tk.Frame(w, bg=BG); brow.pack(fill="x", padx=10, pady=2)
        tk.Button(brow, text="\u2694 Battle Brother's Team", command=self.do_pvp, bg=RED, fg="white", relief="flat", padx=8).pack(side="left")
        tk.Label(brow, text="  Brother is:", bg=BG, fg=MUTED).pack(side="left")
        self.brother_pick = tk.StringVar(value="auto")
        self.pick_menu = tk.OptionMenu(brow, self.brother_pick, "auto"); self.pick_menu.configure(bg="#3a3c42", fg=FG, relief="flat", highlightthickness=0); self.pick_menu.pack(side="left", padx=4)
        self.name_lbl = tk.Label(brow, text="", bg=BG, fg=ERR, wraplength=420, justify="left"); self.name_lbl.pack(side="left", padx=6)
        self.follow_lbl = tk.Label(w, text="", bg=BG, fg=MUTED, anchor="w"); self.follow_lbl.pack(fill="x", padx=12)
        drow = tk.Frame(w, bg=BG); drow.pack(fill="x", padx=10, pady=2)
        self.dex_on = tk.BooleanVar(value=True)
        tk.Checkbutton(drow, text="Shared Pokedex", variable=self.dex_on, command=lambda: self.send({"op": "dex_toggle", "on": self.dex_on.get()}),
                       bg=BG, fg=FG, selectcolor=CARD, activebackground=BG, activeforeground=FG).pack(side="left")
        self.dex_cv = tk.Canvas(drow, width=200, height=12, bg="#444", highlightthickness=0); self.dex_cv.pack(side="left", padx=6)
        self.dex_lbl = tk.Label(drow, text="", bg=BG, fg=MUTED); self.dex_lbl.pack(side="left")
        cols = tk.Frame(w, bg=BG); cols.pack(fill="x", padx=10)
        self.panels = []
        for i in range(2):
            fr = tk.Frame(cols, bg=CARD, padx=8, pady=6); fr.grid(row=0, column=i, sticky="nsew", padx=4); cols.columnconfigure(i, weight=1)
            head = tk.Label(fr, text=f"Player {i + 1}", bg=CARD, fg=FG, font=("Segoe UI", 10, "bold"), anchor="w", justify="left", wraplength=340); head.pack(fill="x")
            rows = []
            for r in range(6):
                rf = tk.Frame(fr, bg=CARD); rf.pack(fill="x", pady=1)
                lbl = tk.Label(rf, text="-", bg=CARD, fg=FG, anchor="w", width=30); lbl.pack(side="left")
                cv = tk.Canvas(rf, width=90, height=10, bg="#444", highlightthickness=0); cv.pack(side="left", padx=4)
                hp = tk.Label(rf, text="", bg=CARD, fg=MUTED, width=8); hp.pack(side="left")
                rows.append((lbl, cv, hp))
            self.panels.append((head, rows))
        tk.Label(w, text="Live Activity Feed", bg=BG, fg=FG, font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x", padx=12, pady=(8, 0))
        self.feed = tk.Listbox(w, bg=CARD, fg=FG, height=10, relief="flat", font=("Consolas", 9)); self.feed.pack(fill="both", expand=True, padx=12, pady=(2, 10))

    # ---------------- Soul-Link ----------------
    def build_soul(self, w):
        tk = self.tk
        self.soul_on = tk.BooleanVar(value=self.dash.soul.enabled)
        tk.Checkbutton(w, text="Auto Soul-Link (pair the first catch per route; alert when a linked Pokemon faints)", variable=self.soul_on,
                       command=self.soul_toggle, bg=BG, fg=FG, selectcolor=CARD, activebackground=BG, activeforeground=FG).pack(anchor="w", padx=12, pady=8)
        self.soul_list = tk.Listbox(w, bg=CARD, fg=FG, height=12, relief="flat"); self.soul_list.pack(fill="both", expand=True, padx=12)
        row = tk.Frame(w, bg=BG); row.pack(fill="x", padx=12, pady=8)
        tk.Label(row, text="Manual pair: P1 slot", bg=BG, fg=FG).pack(side="left")
        self.sl_a = tk.Spinbox(row, from_=1, to=6, width=3); self.sl_a.pack(side="left", padx=4)
        tk.Label(row, text="with P2 slot", bg=BG, fg=FG).pack(side="left")
        self.sl_b = tk.Spinbox(row, from_=1, to=6, width=3); self.sl_b.pack(side="left", padx=4)
        tk.Button(row, text="Pair", command=self.soul_pair).pack(side="left", padx=4)
        tk.Button(row, text="Unpair selected", command=self.soul_unpair).pack(side="left", padx=4)
        tk.Label(w, text=f"Saved to {self.dash.soul.path}", bg=BG, fg=MUTED).pack(anchor="w", padx=12, pady=(0, 8))

    # ---------------- Gift ----------------
    def build_gift(self, w):
        tk, ttk = self.tk, self.ttk
        card = tk.Frame(w, bg=CARD, padx=14, pady=12); card.pack(fill="x", padx=12, pady=12)
        self.gift_kind = tk.StringVar(value="item")
        for val, txt in (("item", "Item"), ("money", "Pokedollars")):
            tk.Radiobutton(card, text=txt, value=val, variable=self.gift_kind, bg=CARD, fg=FG, selectcolor=BG, activebackground=CARD).grid(row=0, column=val == "money", sticky="w")
        tk.Label(card, text="Item (or item ID)", bg=CARD, fg=FG).grid(row=1, column=0, sticky="e", pady=4)
        self.gift_item = ttk.Combobox(card, values=[f"{n} (#{i})" for n, i in L.GIFT_ITEMS], width=28); self.gift_item.set("Poke Ball (#4)"); self.gift_item.grid(row=1, column=1, sticky="w")
        tk.Label(card, text="Amount / quantity", bg=CARD, fg=FG).grid(row=2, column=0, sticky="e", pady=4)
        self.gift_amt = tk.Entry(card, width=12); self.gift_amt.insert(0, "10"); self.gift_amt.grid(row=2, column=1, sticky="w")
        tk.Button(card, text="Send gift to brother", command=self.do_gift, bg=RED, fg="white", relief="flat", padx=12).grid(row=3, column=1, sticky="w", pady=8)
        self.gift_msg = tk.Label(w, text="Gifts are free co-op gifts (nothing is taken from your bag). Receiver must be in the overworld.", bg=BG, fg=MUTED, wraplength=640, justify="left")
        self.gift_msg.pack(anchor="w", padx=12)

    # ---------------- Trade ----------------
    def build_trade(self, w):
        tk = self.tk
        cols = tk.Frame(w, bg=BG); cols.pack(fill="both", expand=True, padx=10, pady=8)
        self.trade_lists = []
        for i, title in enumerate(("Your party", "Brother's party")):
            fr = tk.Frame(cols, bg=CARD, padx=8, pady=6); fr.grid(row=0, column=i, sticky="nsew", padx=4); cols.columnconfigure(i, weight=1)
            tk.Label(fr, text=title, bg=CARD, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w")
            lb = tk.Listbox(fr, bg=BG, fg=FG, height=6, exportselection=False, relief="flat"); lb.pack(fill="both", expand=True); self.trade_lists.append(lb)
        row = tk.Frame(w, bg=BG); row.pack(fill="x", padx=12)
        tk.Button(row, text="Lock Offer", command=self.trade_lock, bg="#3a3c42", fg=FG, relief="flat", padx=10).pack(side="left")
        tk.Button(row, text="Confirm Trade", command=lambda: self.send({"op": "trade_confirm"}), bg=RED, fg="white", relief="flat", padx=10).pack(side="left", padx=8)
        tk.Button(row, text="Cancel", command=lambda: self.send({"op": "trade_cancel"}), relief="flat", padx=10).pack(side="left")
        self.trade_lbl = tk.Label(w, text="Pick a Pokemon in your party -> Lock Offer. When both offers show, both click Confirm Trade.", bg=BG, fg=MUTED, wraplength=700, justify="left")
        self.trade_lbl.pack(anchor="w", padx=12, pady=8)

    # ---------------- Sinnoh Map ----------------
    def build_map(self, w):
        tk = self.tk
        top = tk.Frame(w, bg=BG); top.pack(fill="x", padx=10, pady=4)
        self.map_warp = tk.Button(top, text="Warp to brother", command=self.do_warp, bg=RED, fg="white", relief="flat", padx=10, state="disabled"); self.map_warp.pack(side="left")
        self.map_lbl = tk.Label(top, text="", bg=BG, fg=FG, anchor="w", justify="left"); self.map_lbl.pack(side="left", padx=8)
        cv = self.map_cv = tk.Canvas(w, width=MAP_W, height=MAP_H, bg="#20425e", highlightthickness=0); cv.pack(padx=10, pady=4)
        cv.create_polygon(*[c for p in ((60, 60), (640, 30), (680, 300), (600, 470), (120, 460), (40, 300)) for c in p], fill="#3d6b3a", outline="#2a4a28", smooth=True)
        cv.create_line(*map_xy(560, 120), *map_xy(600, 480), fill="#8a7a66", width=12, capstyle="round")  # Mt. Coronet ridge
        cv.create_text(*map_xy(625, 300), text="Mt. Coronet", fill="#e8dcc8", font=("Segoe UI", 8))
        for code, (x, y, name) in CS.MAP_POINTS.items():
            if code.startswith(("UG", "UNION", "D")): continue
            px, py = map_xy(x, y)
            if code[0] in "CT": cv.create_rectangle(px - 5, py - 5, px + 5, py + 5, fill="#f2f2f4", outline=""); cv.create_text(px, py + 11, text=name, fill="#f2f2f4", font=("Segoe UI", 7))
            elif code[0] == "L": cv.create_oval(px - 7, py - 5, px + 7, py + 5, fill="#5aa0d8", outline=""); cv.create_text(px, py + 11, text=name, fill="#cfe6ff", font=("Segoe UI", 7))
            else: cv.create_oval(px - 2, py - 2, px + 2, py + 2, fill="#c8b98a", outline="")

    def draw_map(self):
        cv = self.map_cv; cv.delete("marker")
        me, b = self.my_slot(), self.brother_slot()
        lines = []
        for slot, color in ((me, "#4aa3ff"), (b, RED)):
            if slot is None: continue
            mk = self.dash.map_marker(slot)
            if not mk: continue
            px, py = map_xy(mk["x"], mk["y"])
            if slot == b: px, py = px + 8, py  # keep both visible in the same town
            cv.create_oval(px - 7, py - 7, px + 7, py + 7, fill=color, outline="white", width=2, tags="marker")
            cv.create_text(px, py - 14, text=mk["name"], fill="white", font=("Segoe UI", 8, "bold"), tags="marker")
            if mk["emote"]: cv.create_text(px, py - 28, text=mk["emote"], font=("Segoe UI Emoji", 14), tags="marker")
            lines.append(f"{mk['name']}: {mk['area']}  (x {mk['pos'][0]:.0f}, z {mk['pos'][2]:.0f})")
        active, d = self.dash.aura(me, b) if me is not None and b is not None else (False, None)
        if active:
            mk = self.dash.map_marker(me)
            if mk:
                px, py = map_xy(mk["x"], mk["y"]); cv.create_oval(px - 18, py - 18, px + 26, py + 18, outline=OK, width=2, dash=(4, 2), tags="marker")
        if d is not None: lines.append(f"Same area - {d:.1f}m apart")
        self.map_lbl.configure(text="\n".join(lines) or "Waiting for positions (connect the dashboard on Live Co-op)")
        self.map_warp.configure(state="normal" if d is not None else "disabled")

    # ---------------- Shared Box ----------------
    def build_box(self, w):
        tk = self.tk
        row = tk.Frame(w, bg=BG); row.pack(fill="x", padx=10, pady=6)
        tk.Label(row, text="Party slot", bg=BG, fg=FG).pack(side="left")
        self.box_party = tk.Spinbox(row, from_=1, to=6, width=3); self.box_party.pack(side="left", padx=4)
        tk.Button(row, text="Deposit from Party", command=self.box_deposit, bg=RED, fg="white", relief="flat", padx=10).pack(side="left", padx=6)
        tk.Button(row, text="Withdraw to Party", command=self.box_withdraw, bg="#3a3c42", fg=FG, relief="flat", padx=10).pack(side="left")
        grid = tk.Frame(w, bg=BG); grid.pack(padx=10, pady=4)
        self.box_cells = []; self.box_sel = None
        for i in range(CS.BOX_SLOTS):
            b = tk.Button(grid, text=f"{i + 1}", width=16, height=3, bg=CARD, fg=FG, relief="flat", font=("Segoe UI", 8), command=lambda i=i: self.box_pick(i))
            b.grid(row=i // 6, column=i % 6, padx=2, pady=2); self.box_cells.append(b)
        self.box_lbl = tk.Label(w, text="Shared Box lives on the host PC (~/BDSPCoop/shared_box.json, .pb8 backups before every move).", bg=BG, fg=MUTED, wraplength=700, justify="left")
        self.box_lbl.pack(anchor="w", padx=12)

    def box_pick(self, i):
        self.box_sel = i

    def box_deposit(self):
        msg = {"op": "box_deposit", "idx": int(self.box_party.get()) - 1}
        if self.box_sel is not None and not self.dash.box["slots"][self.box_sel]: msg["box_slot"] = self.box_sel
        self.send(msg)

    def box_withdraw(self):
        if self.box_sel is None: self.box_lbl.configure(text="Click a Pokemon in the grid first", fg=ERR); return
        self.send({"op": "box_withdraw", "box_slot": self.box_sel})

    # ---------------- actions ----------------
    def my_slot(self):
        return L.resolve_me_brother(self.dash.live.names, self.vars["name"].get(), self.pick_slot())[0]

    def pick_slot(self):
        v = getattr(self, "brother_pick", None)
        if v is None: return None
        s = v.get().split(":", 1)[0].strip()
        return int(s) - 1 if s.isdigit() else None

    def brother_slot(self):
        """v0.5.0: never resolves to my own slot; with colliding/mismatched names it uses the explicit pick or returns None."""
        me, b, warn = L.resolve_me_brother(self.dash.live.names, self.vars["name"].get(), self.pick_slot())
        self.name_warning = warn
        return b

    def do_pvp(self):
        b = self.brother_slot()
        if b is None: self.dash.add([{"text": "Battle: pick your brother first (names collide or don't match)" if getattr(self, "name_warning", None) else "Battle: brother not connected"}]); return
        msg = {"op": "pvp_challenge", "to": b}
        me = self.my_slot()
        if me is not None: msg["me"] = me
        self.send(msg)

    def send(self, obj):
        if not self.client or not self.client.send(obj):
            self.dash.add([{"text": "Not connected - click Connect dashboard on the Live Co-op tab"}]); return False
        return True

    def toggle_client(self):
        if self.client:
            self.client.stop(); self.client = None; self.conn_btn.configure(text="Connect dashboard"); return
        c = self.connection()
        if not c: return
        self.client = L.CompanionClient(*c).start(); self.conn_btn.configure(text="Disconnect")

    def do_warp(self):
        b = self.brother_slot()
        if b is None: self.dash.add([{"text": "Warp: brother not connected"}]); return
        self.send({"op": "warp", "to": b})

    def do_gift(self):
        b = self.brother_slot()
        if b is None: self.gift_msg.configure(text="Brother is not connected", fg=ERR); return
        try: req = gift_request(b, self.gift_kind.get(), self.gift_item.get(), self.gift_amt.get())
        except ValueError as e: self.gift_msg.configure(text=str(e), fg=ERR); return
        if self.send(req): self.gift_msg.configure(text="Gift sent - watch the Live Activity Feed for the receipt.", fg=OK)

    def trade_lock(self):
        sel = self.trade_lists[0].curselection()
        if not sel: self.trade_lbl.configure(text="Select one of your Pokemon first", fg=ERR); return
        self.send({"op": "trade_offer", "idx": sel[0]})

    def soul_toggle(self):
        self.dash.soul.enabled = self.soul_on.get(); self.dash.soul.save()

    def soul_pair(self):
        me, b = self.my_slot(), self.brother_slot()
        if me is None or b is None: return
        a_i, b_i = int(self.sl_a.get()) - 1, int(self.sl_b.get()) - 1
        pa, pb = self.dash.live.party.get(min(me, b)), self.dash.live.party.get(max(me, b))
        ma = pa["mons"][a_i] if pa else None; mb = pb["mons"][b_i] if pb else None
        if ma and mb: self.dash.soul.pair([min(me, b), ma["pid"], ma["species"]], [max(me, b), mb["pid"], mb["species"]])

    def soul_unpair(self):
        sel = self.soul_list.curselection()
        if sel and sel[0] < len(self.dash.soul.pairs):
            a = self.dash.soul.pairs[sel[0]]["a"]; self.dash.soul.unpair(a[0], a[1])

    def on_mode(self):
        host = self.mode.get() == "host"
        if host and getattr(self, "_host_pw", None): self.vars["pw"].set(self._host_pw)
        if not host:
            self._host_pw = self.vars["pw"].get(); self.vars["pw"].set("")
        self.lbls["code"].configure(text="Room Code" if not host else "Room Code (auto)")
        self.code_entry.configure(state="disabled" if host else "normal")
        self.hint.configure(text=("Pick a Room Password (or keep the random one), click Start Host Server, then Copy Invite and send it to your brother. "
                                  "Leave the password blank for an open room." if host else
                                  "Paste the whole invite your host sent you into Room Code (POKE-...), type the Room Password, then Install. No IP needed."))
        if host: self.host_frame.pack(fill="x", padx=12, pady=6, before=self.bot)
        elif self.server is None: self.host_frame.pack_forget()

    def toggle_server(self):
        if self.server:
            self.server.stop(); self.server = None; self.host_btn.configure(text="Start Host Server")
            self.inv_row.pack_forget(); self.inv_note.pack_forget(); self.invite = ""; return
        c = self.connection()
        if not c: return
        ip, port, room, name = c
        try:
            self.server = relay_server.RelayThread(port=int(port), backup_dir=os.path.join(DATA_DIR, "trade_backups"),
                                                   allowed_room=room if self.vars["pw"].get().strip() else None).start()
        except (OSError, ValueError) as e:
            self.host_status.configure(text=f"Could not start server: {e}", fg=ERR); return
        self.host_btn.configure(text="Stop Host Server"); pw = self.vars["pw"].get().strip()
        self.invite = RI.encode(self.lan, port, pw); self.inv_var.set(self.invite)
        self.inv_row.pack(anchor="w", pady=(8, 0), after=self.host_btn); self.inv_note.pack(anchor="w", after=self.inv_row)
        self.inv_note.configure(text="Same Wi-Fi invite ready. Getting your internet invite...", fg=MUTED)
        self._pub = None
        def work():
            pub = RI.public_ip(); ok, m = RI.open_port(int(port), self.lan, ("UDP",)); self._pub = (pub, ok, m)
        import threading; threading.Thread(target=work, daemon=True).start()
        self.do_install()  # one click: the host's own game is set up too

    def poll_public(self):
        if not self._pub or not self.server: return
        pub, ok, m = self._pub; self._pub = None
        pw, port = self.vars["pw"].get().strip(), self.server.port
        if pub:
            self.invite = RI.encode(pub, port, pw); self.inv_var.set(self.invite)
            self.inv_note.configure(fg=OK, text=f"Works over the internet. {m}." + ("" if ok else f" If your brother can't join, forward UDP port {port} on your router."))
        else: self.inv_note.configure(fg=MUTED, text="Offline - this invite works on the same Wi-Fi.")

    def refresh(self):
        if self.client:
            for t, slot, body in self.client.drain(): self.dash.process(t, slot, body)
            self.conn_lbl.configure(text=f"Connected as companion slot {self.client.slot}" if self.client.slot is not None else "Connecting...", fg=OK if self.client.slot is not None else MUTED)
        slots = sorted(self.dash.live.names)[:2]
        for i, (head, rows) in enumerate(self.panels):
            if i >= len(slots): head.configure(text=f"Player {i + 1} - not connected"); continue
            head.configure(text=player_summary(self.dash, slots[i]))
            for (lbl, cv, hp), (text, hpt, frac, shiny, fainted) in zip(rows, party_rows(self.dash, slots[i])):
                lbl.configure(text=text, fg=("#ffd84a" if shiny else ERR if fainted else FG))
                cv.delete("all"); cv.create_rectangle(0, 0, int(90 * frac), 10, fill=(OK if frac > 0.5 else "#e0b030" if frac > 0.2 else ERR), width=0)
                hp.configure(text=hpt)
        if list(self.feed.get(0, "end")) != self.dash.feed[-200:]:
            self.feed.delete(0, "end")
            for line in self.dash.feed[-200:]: self.feed.insert("end", line)
            self.feed.see("end")
        self.soul_list.delete(0, "end")
        for p in self.dash.soul.pairs:
            self.soul_list.insert("end", f"{L.species_name(p['a'][2])} (P{p['a'][0] + 1})  <->  {L.species_name(p['b'][2])} (P{p['b'][0] + 1})   {L.zone_name(p['zone']) if p.get('zone') is not None else 'manual'}")
        me, b = self.my_slot(), self.brother_slot()
        for lb, s in zip(self.trade_lists, (me, b)):
            sel = lb.curselection(); lb.delete(0, "end")
            for text, *_ in party_rows(self.dash, s) if s is not None else []: lb.insert("end", text)
            if sel: lb.selection_set(sel[0])
        a_txt = aura_text(self.dash, me, b); self.aura_lbl.configure(text=a_txt, fg=OK if "ACTIVE" in a_txt else MUTED)
        bn = self.dash.banner; self.banner_lbl.configure(text=bn["text"] if bn and time.time() < bn["until"] else "")
        d = self.dash.dex; self.dex_lbl.configure(text=dex_text(self.dash))
        self.dex_cv.delete("all")
        self.dex_cv.create_rectangle(0, 0, int(200 * d.get("seen", 0) / CS.DEX_N), 12, fill="#5aa0d8", width=0)
        self.dex_cv.create_rectangle(0, 3, int(200 * d.get("caught", 0) / CS.DEX_N), 9, fill=RED, width=0)
        for cell, (text, shiny, locked), i in zip(self.box_cells, box_rows(self.dash), range(CS.BOX_SLOTS)):
            cell.configure(text=text, fg=("#ffd84a" if shiny else FG), bg=(RED_DK if i == self.box_sel else "#555" if locked else CARD))
        if self.dash.box.get("note"): self.box_lbl.configure(text=self.dash.box["note"], fg=FG)
        self.draw_map()
        t = self.dash.trade; offers = t.get("offers", {})
        desc = []
        for s, idx in offers.items():
            p = self.dash.live.party.get(int(s)); m = p["mons"][idx] if p else None
            desc.append(f"{self.dash.live.name(int(s))} offers {L.mon_label(m)}{' @item ' + str(m['item']) if m and m['item'] else ''}{' (confirmed)' if int(s) in t.get('confirm', []) else ''}")
        self.trade_lbl.configure(text=f"Trade: {t.get('phase', 'idle')}  " + "  |  ".join(desc) + (f"\n{t['note']}" if t.get("note") else ""), fg=FG)

    def refresh_v05(self):
        """Brother picker, name warning and walking-Pokemon line (v0.5.0)."""
        if not hasattr(self, "pick_menu"): return
        names = self.dash.live.names
        opts = ["auto"] + [f"{s + 1}: {n}" for s, n in sorted(names.items())]
        menu = self.pick_menu["menu"]
        if getattr(self, "_pick_opts", None) != opts:
            menu.delete(0, "end")
            for o in opts: menu.add_command(label=o, command=lambda o=o: self.brother_pick.set(o))
            if self.brother_pick.get() not in opts: self.brother_pick.set("auto")
            self._pick_opts = opts
        self.brother_slot()
        self.name_lbl.configure(text=getattr(self, "name_warning", None) or "")
        parts = []
        for s, p in sorted(getattr(self.dash.live, "players", {}).items()):
            f = p.get("follower")
            if f: parts.append(f"{p['name']}'s walking partner: {'shiny ' if f['shiny'] else ''}{L.species_name(f['species'])} Lv{f['level']}")
        self.follow_lbl.configure(text="   ".join(parts))

    def tick(self):
        try: self.poll_public()
        except Exception: pass
        try: self.refresh_v05()
        except Exception: pass
        if self.server:
            ps = self.server.players()
            names = ", ".join(f"{n} ({r})" for r, s, n in ps) or "nobody yet"
            self.host_status.configure(fg=OK, text=f"Server running on {self.lan}:{self.server.port}  -  keep this window open!\nConnected players: {len(ps)}  -  {names}")
        elif not self.host_status.cget("text").startswith("Could not"):
            self.host_status.configure(text="Server stopped", fg=MUTED)
        try: self.refresh()
        except Exception as e:  # noqa: BLE001 - never kill the UI loop
            self.conn_lbl.configure(text=f"UI error: {e}", fg=ERR)
        self.w.after(500, self.tick)

    def do_install(self):
        c = self.connection()
        if not c: return
        try:
            mod = install(*c, features={k: x.get() for k, x in self.feat.items()})
        except Exception as e:  # noqa: BLE001 - show any failure to the user
            self.msg.configure(text=f"Install failed: {e}", fg=ERR); return
        extra = "  Now click Start Host Server too (if you haven't)." if self.mode.get() == "host" and not self.server else ""
        self.msg.configure(fg=OK, text=f"Installed! Just enable {MOD_NAME} in Ryujinx > right-click Brilliant Diamond > Manage Mods, and launch!{extra}\n{mod}")

    def quit(self):
        if self.client: self.client.stop()
        if self.server: self.server.stop()
        self.w.destroy()


def main():
    if sys.platform == "win32":
        try:
            import ctypes; ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception: pass
    if "--relay" in sys.argv:  # headless host: BDSPCoop.exe --relay [port]
        port = int(sys.argv[sys.argv.index("--relay") + 1]) if len(sys.argv) > sys.argv.index("--relay") + 1 else 27015
        relay_server.serve("0.0.0.0", port); return
    App().w.mainloop()


if __name__ == "__main__":
    main()
