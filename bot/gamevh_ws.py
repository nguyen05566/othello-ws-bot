"""gamevh_ws.py — WebSocket client cho gamevh.net (wss://gamevh.net/ws/gameServer).

Tự viết frame protocol (không cần thư viện websocket):
  - client->server frame: FIN+opcode, MASK=1, payload length 7/16/64 bit
  - server->client frame: không mask, có thể nhận text (base64) hoặc binary

Protocol message (xem connection.js của gamevh):
  OutboundMessage(command):
    byte0 = len(command) nếu <0 (extended ascii) else commandId hi
    byte1 = commandId lo
    payload...
  InboundMessage: byte0 = len(command) (signed) hoặc (commandId hi, commandId lo)
    payload: status byte, rồi dữ liệu theo handler.

Dùng:
  python3 gamevh_ws.py probe <cookie_json>
"""
import base64
import json
import os
import socket
import ssl
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gamevh_access import install_dns_patch, make_session  # noqa: E402

CMD = {
    "PING": 301, "LOGIN": 302, "ALERT": 303,
    "GET_NICK_CHANGE_COUNT": 322, "CHANGE_NICK_NAME": 323, "CHANGE_PASSWORD": 324,
    "UPDATE_PROFILE": 325, "GET_CLIENT_MODE": 313,
    "ENTER_PLACE": 401, "LIST_ZONE_TABLE": 411, "LIST_BET_AMT": 413,
    "ENTER_PARENT_PLACE": 403, "ENTER_CHILD_PLACE": 402, "ENTER_SIBLING_PLACE": 404,
    "CREATE_RULE": 405, "QUICK_PLAY": 408, "LOGIN_EX": 601,
}
NAME_BY_ID = {v: k for k, v in CMD.items()}


class WS:
    def __init__(self, host, path, cookie_header, timeout=30, origin=None):
        self.host = host
        self.path = path
        self.origin = origin
        self.buf = b""
        # Khoá gửi: rx thread gửi PONG (phản hồi PING server) đồng thời với
        # main thread gửi lệnh → hai frame có thể ghi đè nhau trên socket,
        # server coi là frame hỏng và đóng kết nối (SSLEOFError) hoặc bơ lệnh
        # (ENTER_PLACE timeout). Phải khoá mọi send.
        self._send_lock = threading.Lock()
        self.last_rx = time.time()
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        raw = socket.create_connection((host, 443), timeout=timeout)
        self.sock = ctx.wrap_socket(raw, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        origin_line = f"Origin: {origin}\r\n" if origin != "NONE" else ""
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            f"Cookie: {cookie_header}\r\n"
            + origin_line +
            "User-Agent: Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 Chrome/158 Mobile Safari/537.36\r\n"
            "\r\n"
        )
        self.sock.sendall(req.encode())
        # đọc header HTTP
        while b"\r\n\r\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("closed during handshake")
            self.buf += chunk
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        self.handshake = head.decode(errors="replace")
        if "101" not in self.handshake.split("\r\n")[0]:
            raise RuntimeError("handshake failed: " + self.handshake.split("\r\n")[0])

    def _recv_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("socket closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, payload: bytes, opcode=2):
        with self._send_lock:
            b0 = 0x80 | opcode
            mask = os.urandom(4)
            n = len(payload)
            if n < 126:
                hdr = struct.pack("!BB", b0, 0x80 | n)
            elif n < 65536:
                hdr = struct.pack("!BBH", b0, 0x80 | 126, n)
            else:
                hdr = struct.pack("!BBQ", b0, 0x80 | 127, n)
            masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            self.sock.sendall(hdr + mask + masked)

    def close(self):
        with self._send_lock:
            try:
                self.sock.close()
            except Exception:
                pass

    def recv_frame(self, timeout=15):
        self.sock.settimeout(timeout)
        h = self._recv_exact(2)
        b0, b1 = h[0], h[1]
        opcode = b0 & 0x0F
        masked = b1 & 0x80
        ln = b1 & 0x7F
        if ln == 126:
            ln = struct.unpack("!H", self._recv_exact(2))[0]
        elif ln == 127:
            ln = struct.unpack("!Q", self._recv_exact(8))[0]
        mk = self._recv_exact(4) if masked else None
        data = self._recv_exact(ln) if ln else b""
        if mk:
            data = bytes(b ^ mk[i % 4] for i, b in enumerate(data))
        self.last_rx = time.time()
        return opcode, data


# ---------- protocol encode/decode ----------
def write_byte(v):
    return struct.pack("!b", v)


def write_short(v):
    return struct.pack("!h", v)


def write_int(v):
    return struct.pack("!i", v)


def write_string(s):
    b = s.encode("utf-16-be")
    return struct.pack("!h", len(s)) + b


def write_ascii(s):
    b = s.encode("latin-1", "replace")
    return write_byte(len(b) & 0xFF) + b


def out_msg(command, payload=b""):
    cid = CMD[command]
    if cid > 255:
        head = struct.pack("!BB", cid >> 8, cid & 0xFF)
    else:
        head = write_byte(cid)
    return head + payload


def decode_inbound(data: bytes):
    """Trả về (command_name, status, payload_bytes)."""
    if not data:
        return None, None, b""
    b0 = data[0]
    if b0 > 127:  # command name dạng ascii có dấu
        length = b0 - 256
        cmd = data[1:1 + length].decode("latin-1")
        rest = data[1 + length:]
    else:
        cid = (b0 << 8) | data[1]
        cmd = NAME_BY_ID.get(cid, f"id{cid}")
        rest = data[2:]
    status = None
    if rest:
        status = rest[0] - 256 if rest[0] > 127 else rest[0]
        rest = rest[1:]
    return cmd, status, rest


def read_string(buf):
    if len(buf) < 2:
        return "", buf
    n = struct.unpack("!h", buf[:2])[0]
    if n < 0 or len(buf) < 2 + n * 2:
        return "", buf
    s = buf[2:2 + n * 2].decode("utf-16-be", "replace")
    return s, buf[2 + n * 2:]


def read_ascii(buf):
    """Đọc chuỗi ascii (length byte + bytes)."""
    if not buf:
        return "", buf
    n = buf[0] - 256 if buf[0] > 127 else buf[0]
    if len(buf) < 1 + n:
        return "", buf
    return buf[1:1 + n].decode("latin-1", "replace"), buf[1 + n:]


def decode_error(payload):
    """Server trả status != 0 kèm message; thử string (utf16) rồi ascii."""
    if not payload:
        return ""
    s, rest = read_string(payload)
    if s:
        return s
    s, _ = read_ascii(payload)
    return s or payload.hex()


def cookie_header(cookie_json_path):
    with open(cookie_json_path) as f:
        d = json.load(f)
    cd = d.get("cookies_dict") or {c["name"]: c["value"] for c in d.get("cookies", [])}
    return "; ".join(f"{k}={v}" for k, v in cd.items())


def main():
    cookie_json = sys.argv[1] if len(sys.argv) > 1 else "gamevh_session.json"
    ip = install_dns_patch()
    ch = cookie_header(cookie_json)
    print(f"[ws] connecting gamevh.net ({ip}) with {len(ch.split(';'))} cookies")

    # Lấy token/nick từ trang game (server cấp token cho WS login)
    s = make_session()
    with open(cookie_json) as f:
        d = json.load(f)
    for c in d.get("cookies", []):
        s.cookies.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
    page = s.get("https://gamevh.net/play/othello", timeout=30).text
    import re
    m_nick = re.search(r"currentPlayerNickName\s*=\s*'([^']*)'", page)
    m_token = re.search(r"var token\s*=\s*(-?\d+)", page)
    m_game = re.search(r"var gameId\s*=\s*'([^']*)'", page)
    nick = m_nick.group(1) if m_nick else "nguyen066"
    token = int(m_token.group(1)) if m_token else 0
    game_id = m_game.group(1) if m_game else "othello"
    print(f"[page] nick={nick} token={token} gameId={game_id}")

    ws = WS("gamevh.net", "/ws/gameServer", ch)
    print("[ws] handshake:", ws.handshake.split("\r\n")[0])

    def pump(seconds=3.0, label=""):
        end = time.time() + seconds
        out = []
        while time.time() < end:
            try:
                op, data = ws.recv_frame(timeout=max(0.3, end - time.time()))
            except socket.timeout:
                break
            except Exception as e:
                print(f"[ws] recv error: {e}")
                break
            if op == 8:
                print("[ws] close frame")
                break
            if op == 9:
                continue
            if op == 1:  # text -> base64 như connection.js làm
                try:
                    data = base64.b64decode(data)
                except Exception:
                    pass
            cmd, status, payload = decode_inbound(data)
            info = f"[rx] {label} cmd={cmd} status={status} len={len(payload)}"
            if status not in (None, 0) and payload:
                info += f" msg={decode_error(payload)!r}"
            print(info)
            out.append((cmd, status, payload))
        return out

    # 1. LOGIN theo đúng game41.js: ascii(nick) + int(token) + ascii(version) + ascii(cookie) + ascii(gameId) + byte(1)
    login_payload = (write_ascii(nick) + write_int(token) + write_ascii("5.0.2")
                     + write_ascii("") + write_ascii(game_id) + write_byte(1))
    ws.send(out_msg("LOGIN", login_payload))
    res = pump(4.0, "after-LOGIN")
    logged_in = any(c == "LOGIN" and st == 0 for c, st, _ in res)
    print(f"[login] ws login {'OK' if logged_in else 'FAILED'}")

    # 2. GET_NICK_CHANGE_COUNT
    ws.send(out_msg("GET_NICK_CHANGE_COUNT"))
    pump(2.0, "after-NICK-COUNT")

    # 3. CHANGE_NICK_NAME — thử đổi tên
    new_nick = "nguyen066t"
    ws.send(out_msg("CHANGE_NICK_NAME", write_ascii(new_nick)))
    pump(3.0, f"after-CHANGE_NICK({new_nick})")

    # 4. CHANGE_PASSWORD — thử đổi mật khẩu
    pwd = "nhat123456"
    new_pwd = "nhat123456x"
    ws.send(out_msg("CHANGE_PASSWORD", write_ascii(pwd) + write_ascii(new_pwd)))
    pump(4.0, "after-CHANGE_PASSWORD")

    ws.close()


if __name__ == "__main__":
    main()
