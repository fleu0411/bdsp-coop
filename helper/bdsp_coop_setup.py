"""BDSP Co-op - one-window setup for Ryujinx.
HOST (Connor):  Start Host Server -> Install to Ryujinx (uses 127.0.0.1 automatically).
JOIN (brother): type the host's LAN IP + same room code -> Install to Ryujinx.
Installs into %APPDATA%\Ryujinx\mods\contents\0100000011d90000\BDSP_Coop\
    exefs\subsdk9                          (Skyline loader, open source)
    romfs\skyline\plugins\libbdsp_coop.nro (co-op plugin)
    romfs\bdsp_coop.ini                    (settings; plugin reads rom:/bdsp_coop.ini)
and also writes %APPDATA%\Ryujinx\sdcard\bdsp_coop.ini (sd:/bdsp_coop.ini)."""
import os, shutil, socket, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "relay")); sys.path.insert(0, HERE)
import relay_server  # noqa: E402  (bundled into the exe by PyInstaller)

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
    """%APPDATA%\Ryujinx, or a portable Ryujinx folder next to this exe if present."""
    portable = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "portable")
    if os.path.isdir(portable): return portable
    return os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Ryujinx")


def ini_text(ip, port, room, name):
    return f"[coop]\nserver_ip={ip}\nserver_port={port}\nroom={room}\nname={name}\nrender=1\n"


def validate(ip, port, room, name):
    try: socket.inet_aton(ip)
    except OSError: return "Server IP must look like 192.168.1.23"
    if not str(port).isdigit() or not 1 <= int(port) <= 65535: return "Port must be a number (default 27015)"
    if not 1 <= len(room) <= 8: return "Room code must be 1-8 characters (e.g. CONN-01)"
    if not name: return "Enter a player name"
    return None


def install(ip, port, room, name, root=None):
    root = root or ryujinx_dir()
    mod = os.path.join(root, "mods", "contents", TID, MOD_NAME)
    files = [("subsdk9", ("exefs", "subsdk9")), ("libbdsp_coop.nro", ("romfs", "skyline", "plugins", "libbdsp_coop.nro"))]
    for src_name, rel in files:
        src = os.path.join(PAYLOAD, src_name)
        if not os.path.exists(src): raise FileNotFoundError(f"missing payload file {src_name}")
        dst = os.path.join(mod, *rel); os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.copy2(src, dst)
    text = ini_text(ip, port, room.upper(), name[:16])
    for p in (os.path.join(mod, "romfs", "bdsp_coop.ini"), os.path.join(root, "sdcard", "bdsp_coop.ini")):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", newline="\n") as f: f.write(text)
    return mod


class App:
    def __init__(self):
        import tkinter as tk
        self.tk = tk
        self.server = None
        w = self.w = tk.Tk(); w.title("BDSP Co-op"); w.configure(bg=BG); w.resizable(False, False)
        f = ("Segoe UI", 10); fb = ("Segoe UI", 11, "bold")
        tk.Label(w, text="BDSP Co-op", bg=RED, fg="white", font=("Segoe UI", 16, "bold"), anchor="w", padx=14, pady=8).pack(fill="x")
        card = tk.Frame(w, bg=CARD, padx=14, pady=10); card.pack(fill="x", padx=12, pady=(12, 6))
        self.mode = tk.StringVar(value="host")
        mrow = tk.Frame(card, bg=CARD); mrow.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        for val, txt in (("host", "I'm hosting (Connor)"), ("join", "I'm joining (brother)")):
            tk.Radiobutton(mrow, text=txt, value=val, variable=self.mode, command=self.on_mode, bg=CARD, fg=FG, selectcolor=BG,
                           activebackground=CARD, activeforeground=FG, font=fb).pack(side="left", padx=(0, 14))
        self.vars = {}
        rows = [("Host's IP", "ip", "127.0.0.1"), ("Port", "port", "27015"), ("Room code", "room", "CONN-01"), ("Your name", "name", "Connor")]
        for i, (lbl, key, d) in enumerate(rows, start=1):
            tk.Label(card, text=lbl, bg=CARD, fg=FG, font=f).grid(row=i, column=0, sticky="e", padx=(0, 8), pady=3)
            v = tk.StringVar(value=d); self.vars[key] = v
            e = tk.Entry(card, textvariable=v, width=26, bg=BG, fg=FG, insertbackground=FG, relief="flat", font=f)
            e.grid(row=i, column=1, sticky="w", pady=3)
            if key == "ip": self.ip_entry = e
        self.lan = lan_ip()
        tk.Label(card, text=f"Your LAN IP: {self.lan}   (read this to your brother)", bg=CARD, fg=OK, font=fb).grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 0))

        host = tk.Frame(w, bg=CARD, padx=14, pady=10); host.pack(fill="x", padx=12, pady=6); self.host_frame = host
        self.host_btn = tk.Button(host, text="Start Host Server", command=self.toggle_server, bg="#3a3c42", fg=FG, activebackground="#4a4c52",
                                  relief="flat", font=fb, padx=12, pady=4)
        self.host_btn.pack(anchor="w")
        self.host_status = tk.Label(host, text="Server stopped", bg=CARD, fg=MUTED, font=f, justify="left", anchor="w")
        self.host_status.pack(anchor="w", pady=(6, 0))

        bot = tk.Frame(w, bg=BG, padx=12, pady=8); bot.pack(fill="x")
        tk.Button(bot, text="Install to Ryujinx", command=self.do_install, bg=RED, fg="white", activebackground=RED_DK, activeforeground="white",
                  relief="flat", font=("Segoe UI", 13, "bold"), padx=24, pady=8).pack(fill="x")
        self.msg = tk.Label(bot, text=f"Ryujinx folder: {ryujinx_dir()}", bg=BG, fg=MUTED, font=f, wraplength=420, justify="left")
        self.msg.pack(anchor="w", pady=(8, 0))
        self.on_mode(); w.protocol("WM_DELETE_WINDOW", self.quit); self.tick()

    def on_mode(self):
        if self.mode.get() == "host":
            self.vars["ip"].set("127.0.0.1"); self.ip_entry.configure(state="disabled"); self.host_frame.pack(fill="x", padx=12, pady=6, before=self.msg.master)
        else:
            self.ip_entry.configure(state="normal")
            if self.vars["ip"].get() == "127.0.0.1": self.vars["ip"].set("")
            if self.server is None: self.host_frame.pack_forget()

    def toggle_server(self):
        if self.server:
            self.server.stop(); self.server = None; self.host_btn.configure(text="Start Host Server"); return
        try:
            self.server = relay_server.RelayThread(port=int(self.vars["port"].get())).start()
            self.host_btn.configure(text="Stop Host Server")
        except (OSError, ValueError) as e:
            self.host_status.configure(text=f"Could not start server: {e}", fg=ERR)

    def tick(self):
        if self.server:
            ps = self.server.players()
            names = ", ".join(f"{n} ({r})" for r, s, n in ps) or "nobody yet"
            self.host_status.configure(fg=OK, text=f"Server running on {self.lan}:{self.server.port}  -  keep this window open!\nConnected players: {len(ps)}  -  {names}")
        elif not self.host_status.cget("text").startswith("Could not"):
            self.host_status.configure(text="Server stopped", fg=MUTED)
        self.w.after(1000, self.tick)

    def do_install(self):
        v = {k: x.get().strip() for k, x in self.vars.items()}
        err = validate(v["ip"], v["port"], v["room"], v["name"])
        if err: self.msg.configure(text=err, fg=ERR); return
        try:
            mod = install(v["ip"], v["port"], v["room"], v["name"])
        except Exception as e:  # noqa: BLE001 - show any failure to the user
            self.msg.configure(text=f"Install failed: {e}", fg=ERR); return
        extra = "  Now click Start Host Server too (if you haven't)." if self.mode.get() == "host" and not self.server else ""
        self.msg.configure(fg=OK, text=f"Installed! Just enable {MOD_NAME} in Ryujinx > right-click Brilliant Diamond > Manage Mods, and launch!{extra}\n{mod}")

    def quit(self):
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
