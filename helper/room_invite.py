"""Room Invite Codes for BDSP Co-op: POKE-XXXX-XXXX-XXXX-XXXX holds host IP + port, masked with the room password.
A wrong password (or a typo) is detected immediately. Also: public-IP lookup and a best-effort UPnP port forward.
The Switch plugin only knows an 8-letter room name, so the name is derived from the password (room_for) and the host relay
only accepts that room (see Relay.allowed_room) - no plugin change is needed."""
import hashlib, hmac, ipaddress, os, re, socket, struct, urllib.parse, urllib.request

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"   # Crockford base32 (no I, L, O, U)
VERSION = 1
ERROR = "Wrong password or invalid invite code"
LEGACY_ROOM = "CONN-01"   # room used when the password is left blank (old behaviour)
DEFAULT_PORT = 27015


def _b32(data):
    n = int.from_bytes(data, "big"); out = ""
    for i in range((len(data) * 8 + 4) // 5): out = ALPHABET[(n >> (5 * i)) & 31] + out
    return out


def _unb32(s, nbytes):
    n = 0
    for ch in s: n = n * 32 + ALPHABET.index(ch)
    return n.to_bytes(nbytes, "big")


def _key(pw, salt): return hashlib.sha256(b"BDSPCoop-invite|" + salt + pw.encode("utf-8")).digest()
def _tag(pw, salt, plain): return hmac.new(hashlib.sha256(pw.encode("utf-8")).digest(), salt + plain, hashlib.sha256).digest()[:2]


def encode(ip, port, password="", salt=None):
    """-> 'POKE-XXXX-XXXX-XXXX-XXXX'. Blank password is allowed (code then only protects against typos)."""
    salt = salt if salt is not None else os.urandom(1)
    plain = bytes([VERSION << 4]) + ipaddress.IPv4Address(ip).packed + struct.pack(">H", int(port))
    masked = bytes(a ^ b for a, b in zip(plain, _key(password, salt)))
    s = _b32(salt + masked + _tag(password, salt, plain))
    return "POKE-" + "-".join(s[i:i + 4] for i in range(0, 16, 4))


def normalize(code):
    s = (code or "").upper().replace(" ", "").replace("-", "")
    if s.startswith("POKE"): s = s[4:]
    return s.translate(str.maketrans("OIL", "011"))


def decode(code, password=""):
    """-> (ip, port); raises ValueError(ERROR) on a wrong password or a bad code."""
    s = normalize(code)
    if len(s) != 16 or any(c not in ALPHABET for c in s): raise ValueError(ERROR)
    raw = _unb32(s, 10); salt, masked, tag = raw[:1], raw[1:8], raw[8:]
    plain = bytes(a ^ b for a, b in zip(masked, _key(password, salt)))
    if not hmac.compare_digest(tag, _tag(password, salt, plain)) or plain[0] >> 4 != VERSION: raise ValueError(ERROR)
    return str(ipaddress.IPv4Address(plain[1:5])), struct.unpack(">H", plain[5:7])[0]


def room_for(password):
    """8-letter-max room name both players get from the password; blank password -> the old default room."""
    if not password: return LEGACY_ROOM
    return "P" + _b32(hashlib.sha256(b"BDSPCoop-room|" + password.encode("utf-8")).digest()[:4])[:6]


def parse_pasted(text):
    """Pulls (code, password) out of pasted text like the Copy Invite output. Either may be '' if absent."""
    m = re.search(r"POKE(?:-?[0-9A-Za-z]{4}){4}", text or "", re.I)
    p = re.search(r"pass(?:word)?\s*[:=]\s*(\S.*?)\s*$", text or "", re.I | re.M)
    return (m.group(0) if m else ""), (p.group(1) if p else "")


def parse_host(text):
    """'1.2.3.4' or '1.2.3.4:27016' -> (ip, port) or None (raw fallback for people who paste an address)."""
    m = re.fullmatch(r"\s*(\d{1,3}(?:\.\d{1,3}){3})(?::(\d{1,5}))?\s*", text or "")
    if not m: return None
    try: ipaddress.IPv4Address(m.group(1))
    except ValueError: return None
    port = int(m.group(2) or DEFAULT_PORT)
    return (m.group(1), port) if 1 <= port <= 65535 else None


def resolve_join(text, password=""):
    """Join box content + password -> (ip, port, room). Accepts a POKE- code (or the whole pasted invite) or a raw ip[:port]."""
    code, pw = parse_pasted(text)
    password = password or pw
    if code:
        ip, port = decode(code, password); return ip, port, room_for(password)
    raw = parse_host(text)
    if raw: return raw[0], raw[1], room_for(password)
    raise ValueError("Paste the Room Code (POKE-...) your host sent you.")


def invite_text(code, password):
    return f"BDSP Co-op Room Code: {code}\nPassword: {password}" if password else f"BDSP Co-op Room Code: {code}"


def random_password():
    """Easy-to-read-aloud default password, e.g. 'K7M2QX'."""
    import secrets
    return "".join(secrets.choice("23456789ABCDEFGHJKMNPQRSTVWXYZ") for _ in range(6))


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try: s.connect(("10.255.255.255", 1)); return s.getsockname()[0]
    except OSError: return "127.0.0.1"
    finally: s.close()


def public_ip(timeout=3, fetch=None):
    """Your internet IP (ipify, then ifconfig.me); None when offline."""
    fetch = fetch or (lambda u: urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "BDSPCoop"}), timeout=timeout).read().decode().strip())
    for url in ("https://api.ipify.org", "https://ifconfig.me/ip"):
        try:
            ip = fetch(url); ipaddress.IPv4Address(ip); return ip
        except Exception: continue
    return None


# ---------------- UPnP (best effort, never raises) ----------------
SSDP = ("239.255.255.250", 1900)
SEARCH = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
          "ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n").encode()
SERVICES = ("urn:schemas-upnp-org:service:WANIPConnection:1", "urn:schemas-upnp-org:service:WANIPConnection:2", "urn:schemas-upnp-org:service:WANPPPConnection:1")
UPNP_OK, UPNP_NEED = "UPnP opened the port", "Router did not allow auto port-forward"


def parse_location(resp):
    m = re.search(rb"(?im)^location:\s*(\S+)", resp); return m.group(1).decode() if m else None


def parse_control(xml, base):
    for svc in re.findall(r"<service>(.*?)</service>", xml, re.S):
        st = re.search(r"<serviceType>(.*?)</serviceType>", svc); cu = re.search(r"<controlURL>(.*?)</controlURL>", svc)
        if st and cu and st.group(1).strip() in SERVICES: return urllib.parse.urljoin(base, cu.group(1).strip()), st.group(1).strip()
    return None


def soap_add(port, proto, lan, service, desc="BDSP Co-op"):
    return ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            f'<s:Body><u:AddPortMapping xmlns:u="{service}"><NewRemoteHost></NewRemoteHost><NewExternalPort>{port}</NewExternalPort>'
            f'<NewProtocol>{proto}</NewProtocol><NewInternalPort>{port}</NewInternalPort><NewInternalClient>{lan}</NewInternalClient>'
            f'<NewEnabled>1</NewEnabled><NewPortMappingDescription>{desc}</NewPortMappingDescription><NewLeaseDuration>0</NewLeaseDuration>'
            '</u:AddPortMapping></s:Body></s:Envelope>')


def open_port(port, lan, protos=("UDP",), timeout=2.0):
    """-> (ok, message)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(timeout); s.sendto(SEARCH, SSDP)
        loc = parse_location(s.recvfrom(4096)[0]); s.close()
        if not loc: return False, UPNP_NEED
        ctl = parse_control(urllib.request.urlopen(loc, timeout=timeout).read().decode("utf-8", "replace"), loc)
        if not ctl: return False, UPNP_NEED
        for proto in protos:
            req = urllib.request.Request(ctl[0], data=soap_add(port, proto, lan, ctl[1]).encode(), method="POST",
                                         headers={"Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{ctl[1]}#AddPortMapping"'})
            urllib.request.urlopen(req, timeout=timeout).read()
        return True, UPNP_OK
    except Exception:
        return False, UPNP_NEED
