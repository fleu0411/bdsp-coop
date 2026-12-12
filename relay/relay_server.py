#!/usr/bin/env python3
"""BDSP Co-op relay server (UDP). Room-code based, 2+ players per room.

Packet header (little-endian, 16 bytes):
  magic  4s  b"BDCO"
  ver    u8  1
  type   u8  1=HELLO 2=WELCOME 3=STATE 4=BYE 5=PEER_LEFT 6=PING 7=FULL
  slot   u8  sender slot (server-assigned; clients send 0xFF before WELCOME)
  _pad   u8
  room   8s  ASCII room code, NUL padded (e.g. b"CONN-01\0")
Bodies:
  HELLO     : name 16s, avatar u8, sex u8                       (18 bytes)
  WELCOME   : slot u8, max u8                                    (2 bytes)
  STATE     : seq u32, zone u16, anim u8, flags u8, x f32, y f32, z f32, yaw f32 (24 bytes)
              flags bit0=run bit1=bike bit2=surf
  PEER_LEFT : slot u8
Run:  python relay_server.py --port 27015
"""
import argparse, socket, struct, time, select

MAGIC = b"BDCO"; VER = 1
HELLO, WELCOME, STATE, BYE, PEER_LEFT, PING, FULL = 1, 2, 3, 4, 5, 6, 7
HDR = struct.Struct("<4sBBBx8s")
HELLO_B = struct.Struct("<16sBB")
WELCOME_B = struct.Struct("<BB")
STATE_B = struct.Struct("<IHBBffff")
TIMEOUT = 10.0
MAX_PER_ROOM = 4


def pack(ptype, slot, room, body=b""):
    return HDR.pack(MAGIC, VER, ptype, slot, room.encode()[:8].ljust(8, b"\0")) + body


def unpack(data):
    if len(data) < HDR.size:
        return None
    magic, ver, ptype, slot, room = HDR.unpack_from(data)
    if magic != MAGIC or ver != VER:
        return None
    return ptype, slot, room.rstrip(b"\0").decode("ascii", "replace"), data[HDR.size:]


class Relay:
    def __init__(self, timeout=TIMEOUT, clock=time.monotonic):
        self.rooms = {}   # room -> {slot: {"addr","last","name","avatar","sex","state"}}
        self.timeout = timeout
        self.clock = clock

    def handle(self, data, addr):
        """Returns list of (bytes, addr) to send."""
        p = unpack(data)
        if not p:
            return []
        ptype, slot, room, body = p
        now = self.clock()
        members = self.rooms.setdefault(room, {})
        out = []
        if ptype == HELLO and len(body) >= HELLO_B.size:
            name, avatar, sex = HELLO_B.unpack_from(body)
            mine = next((s for s, m in members.items() if m["addr"] == addr), None)
            if mine is None:
                free = [s for s in range(MAX_PER_ROOM) if s not in members]
                if not free:
                    return [(pack(FULL, 0xFF, room), addr)]
                mine = free[0]
            members[mine] = {"addr": addr, "last": now, "name": name.rstrip(b"\0").decode(errors="replace"),
                             "avatar": avatar, "sex": sex, "state": None}
            out.append((pack(WELCOME, mine, room, WELCOME_B.pack(mine, MAX_PER_ROOM)), addr))
            # send newcomer the latest states of existing peers
            for s, m in members.items():
                if s != mine and m["state"]:
                    out.append((pack(STATE, s, room, m["state"]), addr))
            return out
        m = members.get(slot)
        if m is None or m["addr"] != addr:
            return []  # unknown sender: must HELLO first
        m["last"] = now
        if ptype == STATE and len(body) >= STATE_B.size:
            m["state"] = body[:STATE_B.size]
            pkt = pack(STATE, slot, room, m["state"])
            out += [(pkt, o["addr"]) for s, o in members.items() if s != slot]
        elif ptype == BYE:
            out += self._drop(room, slot)
        elif ptype == PING:
            out.append((pack(PING, slot, room), addr))
        return out

    def _drop(self, room, slot):
        members = self.rooms.get(room, {})
        members.pop(slot, None)
        pkt = pack(PEER_LEFT, slot, room, bytes([slot]))
        out = [(pkt, o["addr"]) for o in members.values()]
        if not members:
            self.rooms.pop(room, None)
        return out

    def sweep(self):
        now = self.clock(); out = []
        for room in list(self.rooms):
            for slot, m in list(self.rooms.get(room, {}).items()):
                if now - m["last"] > self.timeout:
                    out += self._drop(room, slot)
        return out


def serve(host, port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((host, port))
    relay = Relay(); last_sweep = time.monotonic()
    print(f"BDSP co-op relay listening on udp://{host}:{port}")
    while True:
        r, _, _ = select.select([sock], [], [], 1.0)
        out = []
        if r:
            data, addr = sock.recvfrom(512)
            out = relay.handle(data, addr)
        if time.monotonic() - last_sweep > 1.0:
            out += relay.sweep(); last_sweep = time.monotonic()
        for pkt, a in out:
            sock.sendto(pkt, a)


class RelayThread:
    """Runs the relay in a background thread (used by the BDSPCoop.exe 'Start Host Server' button)."""
    def __init__(self, host="0.0.0.0", port=27015):
        import threading
        self.host, self.port = host, port
        self.relay = Relay()
        self._stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((host, port))  # raises OSError if the port is busy
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self.thread.start(); return self

    def players(self):
        """[(room, slot, name)] snapshot of connected players."""
        return [(room, s, m["name"]) for room, mem in list(self.relay.rooms.items()) for s, m in list(mem.items())]

    def _loop(self):
        last_sweep = time.monotonic()
        while not self._stop.is_set():
            r, _, _ = select.select([self.sock], [], [], 0.25)
            out = []
            if r:
                try:
                    data, addr = self.sock.recvfrom(512)
                    out = self.relay.handle(data, addr)
                except (ConnectionResetError, OSError):
                    pass  # Windows reports ICMP port-unreachable as recv errors; ignore
            if time.monotonic() - last_sweep > 1.0:
                out += self.relay.sweep(); last_sweep = time.monotonic()
            for pkt, a in out:
                try: self.sock.sendto(pkt, a)
                except OSError: pass

    def stop(self):
        self._stop.set(); self.thread.join(2); self.sock.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=27015)
    a = ap.parse_args()
    serve(a.host, a.port)
