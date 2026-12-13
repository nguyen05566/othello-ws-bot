"""gamevh_othello_bot.py — bot Othello headless cho gamevh.net (không cần browser).

Engine: EDAX thuần (không còn negamax fallback).
  python3 gamevh_othello_bot.py                 # betAmtId 3 = 300 xu, edax 2s/nước
  python3 gamevh_othello_bot.py --bet 5         # betAmtId 5 = 1000 xu
  python3 gamevh_othello_bot.py --time 4000     # ms mỗi nước
  python3 gamevh_othello_bot.py --edax edax/lEdax

Flow (protocol trích từ wc41/js/connection.js + engine/handler.js + wc41/othello/index.js):
  HTTP login -> GET /play/othello (token, nick) -> WS wss://gamevh.net/ws/gameServer
  LOGIN(302) -> ENTER_PLACE(401) "Lobby.othello" -> CREATE_RULE(405)
  -> GET_TABLE_DATA_EX(433) -> SET_CLIENT_MODE(314, 1)
  -> chờ SET_TURN(420)/START_MATCH(417) -> edax genmove -> PLAY(502, writeShort(pos))

Bàn cờ: pos = y*8 + x. Cell 2 bit: 0=trắng('w'), 1=đen('b'), 2/3=trống.
Slot 0 cầm trắng, slot 1 cầm đen; đen đi trước (chuẩn Othello).
"""
import argparse
import json
import os
import re
import signal
import socket
import ssl
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gamevh_access import install_dns_patch, login, make_session  # noqa: E402
import gamevh_ws  # noqa: E402
from gamevh_ws import WS, out_msg, write_ascii, write_byte, write_int, write_short, write_string  # noqa: E402

# mở rộng bảng lệnh của gamevh_ws cho đủ tên khi log
gamevh_ws.CMD.update({
    "PONG": 300, "START_MATCH": 417, "GAMEOVER": 418, "SET_TURN": 420,
    "SET_PLAYER_STATUS": 421, "SET_PLAYER_POINT": 422, "TABLE_IN_ROOM_CHANGED": 415,
    "SLOT_IN_TABLE_CHANGED": 416, "GET_TABLE_DATA_EX": 433, "SET_CLIENT_MODE": 314,
    "PLAYER_ENTERED": 406, "PLAYER_EXITED": 407, "PLAY": 502, "MOVE": 529,
    "SURRENDER": 534, "RETREAT": 535,
    "BALANCE_CHANGED": 431, "OWNER_CHANGED": 432, "CLIENT_MODE_CHANGED": 345,
    "LIST_ZONE_ROOM": 412,
})
gamevh_ws.NAME_BY_ID = {v: k for k, v in gamevh_ws.CMD.items()}
NAME_BY_ID = gamevh_ws.NAME_BY_ID
LOG = True


def log(*a):
    if LOG:
        print(time.strftime("[%H:%M:%S]"), *a, flush=True)


class Reader:
    """Đọc tuần tự payload nhị phân theo đúng format InboundMessage của connection.js."""

    def __init__(self, buf):
        self.buf = buf
        self.off = 0

    def need(self, n):
        if self.off + n > len(self.buf):
            raise ValueError(f"read overflow: off={self.off} need={n} len={len(self.buf)}")

    def ubyte(self):
        self.need(1)
        v = self.buf[self.off]
        self.off += 1
        return v

    def byte(self):
        v = self.ubyte()
        return v - 256 if v > 127 else v

    def short(self):
        self.need(2)
        v = struct.unpack("!h", self.buf[self.off:self.off + 2])[0]
        self.off += 2
        return v

    def int(self):
        self.need(4)
        v = struct.unpack("!i", self.buf[self.off:self.off + 4])[0]
        self.off += 4
        return v

    def long(self):
        self.need(8)
        v = struct.unpack("!q", self.buf[self.off:self.off + 8])[0]
        self.off += 8
        return v

    def ascii(self):
        n = self.byte()
        self.need(n)
        s = self.buf[self.off:self.off + n].decode("latin-1", "replace")
        self.off += n
        return s

    def string(self):
        n = self.short()
        self.need(n * 2)
        s = self.buf[self.off:self.off + n * 2].decode("utf-16-be", "replace")
        self.off += n * 2
        return s

    def raw(self, n):
        self.need(n)
        b = self.buf[self.off:self.off + n]
        self.off += n
        return bytes(b)

    def rest(self):
        return self.buf[self.off:]


# ---------------- Othello rules ----------------
EMPTY, WHITE, BLACK = 0, 1, 2
SYMBOL = {0: WHITE, 1: BLACK}  # byte từ server: 0='w', 1='b'
DIRS = (-9, -8, -7, -1, 1, 7, 8, 9)

NEIGHBORS = []  # các ô kề trực tiếp — dùng lọc ứng viên trong valid_moves
for pos in range(64):
    x, y = pos % 8, pos // 8
    ns = []
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            nx, ny = x + dx, y + dy
            if 0 <= nx < 8 and 0 <= ny < 8:
                ns.append(ny * 8 + nx)
    NEIGHBORS.append(ns)

RAYS = []  # RAYS[pos] = [(dir, các ô đi được theo dir), ...]
for pos in range(64):
    x, y = pos % 8, pos // 8
    rays = []
    for d in DIRS:
        dx, dy = d % 8, d // 8
        # hướng ảo vì d âm: dx,dy suy từ endpoint — tính lại bằng toạ độ
        ray = []
        px, py = x, y
        # x/d không phải đơn vị thật; dùng bảng vector:
        ray_dirs = {(-9): (-1, -1), (-8): (0, -1), (-7): (1, -1), (-1): (-1, 0),
                    1: (1, 0), 7: (-1, 1), 8: (0, 1), 9: (1, 1)}
        dx, dy = ray_dirs[d]
        px, py = x + dx, y + dy
        while 0 <= px < 8 and 0 <= py < 8:
            ray.append(py * 8 + px)
            px += dx
            py += dy
        if ray:
            rays.append(ray)
    RAYS.append(rays)


def flips_for(board, pos, color):
    """Trả list ô bị lật nếu color đặt vào pos (không đụng board)."""
    opp = 3 - color
    if board[pos] != EMPTY:
        return None
    out = []
    for ray in RAYS[pos]:
        opps = []
        for p in ray:
            v = board[p]
            if v == opp:
                opps.append(p)
            elif v == color:
                if opps:
                    out.extend(opps)
                break
            else:
                break
    return out


def valid_moves(board, color):
    res = {}
    for pos in range(64):
        if board[pos] == EMPTY and any(board[q] for q in NEIGHBORS[pos]):
            f = flips_for(board, pos, color)
            if f:
                res[pos] = f
    return res


def apply_move(board, pos, color, flips):
    board[pos] = color
    for p in flips:
        board[p] = color


class EdaxEngine:
    """Engine Edax (abulmo/edax-reversi 4.6, đã patch setboard vào GTP).

    Chạy nền như subprocess, giao tiếp qua GTP (có fflush sau mỗi câu trả lời).
    setboard <64 ký tự + bên đi> rồi genmove b|w -> '= e3' | '= pass'.
    """

    def __init__(self, path, move_time_ms=2000, threads=4, workdir=None,
                 max_level=13):
        self.path = path
        self.move_time_ms = move_time_ms
        self.threads = threads
        self.max_level = max_level
        self.workdir = workdir or os.path.dirname(path)
        self.proc = None
        self.ok = False

    def start(self):
        import subprocess
        self.proc = subprocess.Popen(
            [self.path, "-gtp", "-n", str(self.threads),
             "-l", str(self.max_level), "-book-usage", "off"],
            cwd=self.workdir,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1)
        # thời gian mỗi nước: time_settings <main_s> <byo_s> <byo_stones>
        # byo_stones > 0 -> chế độ thời gian mỗi nước; budget dùng main_time
        t = max(1, self.move_time_ms // 1000)
        self._cmd("time_settings %d %d 1" % (t, t))
        self.ok = True
        log(f"[edax] start pid={self.proc.pid} threads={self.threads} "
            f"time={self.move_time_ms}ms level={self.max_level}")

    def _readline(self, timeout=30.0):
        import select
        fd = self.proc.stdout.fileno()
        end = time.time() + timeout
        while time.time() < end:
            r, _, _ = select.select([fd], [], [], 1.0)
            if r:
                line = self.proc.stdout.readline()
                if line == "":
                    raise RuntimeError("edax stdout closed")
                return line
        raise TimeoutError("edax timeout")

    def _cmd(self, line, timeout=30.0):
        """Gửi 1 lệnh GTP, trả phần response sau '=' (hoặc None nếu rỗng)."""
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()
        while True:
            ln = self._readline(timeout).rstrip("\n")
            if ln.startswith("="):
                body = ln[1:].strip()
                if body:
                    return body
                return None
            if ln.startswith("?"):
                raise RuntimeError(f"gtp fail: {ln}")
            # dòng khác (log) — bỏ qua

    def stop(self):
        try:
            if self.proc:
                self.proc.stdin.write("quit\n")
                self.proc.stdin.flush()
                self.proc.wait(timeout=5)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        self.proc = None
        self.ok = False

    def best_move(self, board, color):
        chars = "".join("-" if v == EMPTY else ("O" if v == WHITE else "*")
                        for v in board)
        side = "*" if color == BLACK else "O"
        gcolor = "b" if color == BLACK else "w"
        try:
            if self.proc is None or self.proc.poll() is not None:
                self.stop()
                self.start()
            self._cmd(f"setboard {chars}{side}", timeout=15)
            mv = self._cmd(f"genmove {gcolor}",
                           timeout=max(60, self.move_time_ms / 1000 * 10))
        except (TimeoutError, RuntimeError, OSError) as e:
            log(f"[edax] lỗi: {e} — dừng edax (fallback nếu có)")
            self.stop()
            return None
        if mv is None or mv.lower() == "pass":
            return None
        col = ord(mv[0]) - ord("a")
        row = int(mv[1]) - 1
        pos = row * 8 + col
        if not (0 <= pos < 64):
            log(f"[edax] nước lạ: {mv!r}")
            return None
        log(f"[edax] nước {mv} -> pos={pos} (x={pos % 8},y={pos // 8})")
        return pos


# ---------------- Bot ----------------
class OthelloBot:
    def __init__(self, user, password, bet_amt_id=3, time_ms=800, edax_path=None,
                 session_file=None, join_id=None, throw=False, threads=4):
        self.user = user
        self.password = password
        self.bet_amt_id = bet_amt_id
        self.session_file = session_file
        self.join_id = str(join_id) if join_id else None
        self.throw = throw
        self.my_slot = -1
        self.room_id = None            # None = tự chọn phòng đông nhất; số = room cụ thể
        self.close_after_game = False
        self.idle = False
        self.one_shot = False
        self.surrendered = False
        self.recreate_after_game = False
        self.game_end_event = threading.Event()
        self.games_played = 0
        self.session_over = False
        self.owner_name = None
        self.entrance = 0
        self.players = []
        if not edax_path or not os.path.exists(edax_path):
            log(f"[warn] không có Edax ({edax_path!r}) — chế độ không đánh (engine=None)")
            self.engine = None
        else:
            self.engine = EdaxEngine(edax_path, move_time_ms=max(100, time_ms),
                                     threads=threads)
            self.engine.start()
        self.board = bytearray(64)
        self.my_color = None          # WHITE/BLACK
        self.turn_color = None        # màu tới lượt
        self.playing = False
        self.table_id = None
        self.balance = None
        self.stop_flag = False
        self.ws = None
        self.pending = {}             # command -> queue các (status, Reader)
        self.lock = threading.Lock()
        self.turn_event = threading.Event()
        self.started = threading.Event()

    # ----- session / login HTTP -----
    def http_login(self):
        install_dns_patch()
        s = make_session()
        if self.session_file and os.path.exists(self.session_file):
            data = json.load(open(self.session_file))
            for c in data.get("cookies", []):
                s.cookies.set(c["name"], c["value"],
                              domain=c.get("domain") or ".gamevh.net",
                              path=c.get("path", "/"))
            log(f"[http] dùng session file {self.session_file} (nick={data.get('nick', '?')})")
        else:
            s, _ = login(self.user, self.password,
                         os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                      "gamevh_session.json"))
        page = s.get("https://gamevh.net/play/othello", timeout=30).text
        m_tok = re.search(r"var token\s*=\s*(-?\d+)", page)
        m_nick = re.search(r"currentPlayerNickName\s*=\s*'([^']*)'", page)
        if not m_tok:
            raise RuntimeError("không lấy được token từ /play/othello (login fail?)")
        self.token = int(m_tok.group(1))
        self.nick = m_nick.group(1) if m_nick else self.user
        self.game_id = "othello"
        # chế độ GAMEVH: chặn phiên guest ẩn danh (login sai vẫn được cấp nick 'g...')
        gv_user = os.environ.get("GAMEVH_USER", "").strip()
        if gv_user:
            if os.environ.get("GAMEVH_STRICT_NICK", "1") != "0":
                if (self.nick or "").strip().lower() != gv_user.strip().lower():
                    raise RuntimeError(
                        f"phiên nick {self.nick!r} != tài khoản {gv_user!r} "
                        f"(guest ẩn danh / sai tài khoản) — bỏ")
            elif self.token < 0:
                raise RuntimeError(f"token {self.token} < 0 — phiên guest ẩn danh — bỏ")
        cookies = s.cookies.get_dict()
        self.cookie_header = "; ".join(f"{k}={v}" for k, v in cookies.items())
        log(f"[http] login OK nick={self.nick} token={self.token}")

    # ----- WS plumbing -----
    def ws_connect(self):
        self.ws = WS("gamevh.net", "/ws/gameServer", self.cookie_header)
        log("[ws] connected")

    def send(self, command, payload=b"", wait_cmd=None, timeout=8.0):
        """Gửi lệnh; nếu wait_cmd thì trả (status, Reader|None, msg|None)."""
        if wait_cmd is None:
            wait_cmd = command
        with self.lock:
            self.pending.setdefault(wait_cmd, [])
        self.ws.send(out_msg(command, payload))
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self.lock:
                q = self.pending.get(wait_cmd)
                if q:
                    return q.pop(0)
            time.sleep(0.02)
        raise TimeoutError(f"timeout chờ phản hồi {wait_cmd} cho {command}")

    def _decode_cmd(self, data):
        b0 = data[0]
        if b0 > 127:
            length = b0 - 256
            return data[1:1 + length].decode("latin-1"), data[1 + length:]
        cid = (b0 << 8) | data[1]
        return NAME_BY_ID.get(cid, f"id{cid}"), data[2:]

    def rx_loop(self):
        """Nhận frame, chia response/broadcast, đẩy vào pending hoặc xử lý broadcast."""
        try:
            self._rx_loop()
        finally:
            self.session_over = True
            self.turn_event.set()

    def _rx_loop(self):
        while True:
            try:
                op, data = self.ws.recv_frame(timeout=20)
            except (socket.timeout, TimeoutError):
                self.ws.send(out_msg("PING"))
                continue
            except Exception:
                break
            if op == 8:
                log("[ws] server close frame")
                break
            if op == 9:
                self.ws.send(b"", opcode=10)  # pong websocket
                continue
            if op == 1:
                import base64
                try:
                    data = base64.b64decode(data)
                except Exception:
                    pass
            if not data:
                continue
            cmd, rest = self._decode_cmd(data)
            if cmd in ("PING",):
                self.ws.send(out_msg("PONG"))
                continue
            if cmd == "PONG":
                continue
            is_request = cmd in ("LOGIN", "ENTER_PLACE", "ENTER_CHILD_PLACE",
                                 "ENTER_PARENT_PLACE", "CREATE_RULE",
                                 "GET_TABLE_DATA_EX", "SET_CLIENT_MODE", "PLAY",
                                 "LIST_BET_AMT", "LIST_ZONE_ROOM")
            if is_request:
                r = Reader(rest)
                status = r.byte()
                if status != 0:
                    try:
                        msg = r.string()
                    except Exception:
                        msg = r.rest().decode("latin-1", "replace")
                    log(f"[rx] {cmd} ERROR status={status} msg={msg!r}")
                    with self.lock:
                        self.pending.setdefault(cmd, []).append((status, None, msg))
                    continue
                with self.lock:
                    self.pending.setdefault(cmd, []).append((0, r, None))
            else:
                try:
                    self.handle_broadcast(cmd, rest)
                except Exception as e:
                    log(f"[rx] {cmd} parse lỗi: {e} data={rest.hex()[:120]}")

    # ----- broadcast handlers -----
    def handle_broadcast(self, cmd, payload):
        r = Reader(payload)
        if cmd == "START_MATCH":
            n = r.byte()
            for _ in range(n):
                sid = r.byte()
                r.int()
            hc = r.byte()
            vc = r.byte()
            dl = r.short()
            data = r.raw(dl)
            turn = r.byte()
            self.board = bytearray(64)
            pos = 0
            b = Reader(data)
            while pos < min(64, hc * vc):
                v = b.ubyte()
                for shift in (6, 4, 2, 0):
                    if pos >= 64:
                        break
                    cell = (v >> shift) & 3
                    if cell in (0, 1):
                        self.board[pos] = SYMBOL[cell]
                    pos += 1
            self.turn_color = SYMBOL.get(turn, WHITE)
            self.playing = True
            self.surrendered = False
            self.started.set()
            self.turn_event.set()
            log(f"[match] START {hc}x{vc} turn={'w' if self.turn_color==WHITE else 'b'} "
                f"myColor={'w' if self.my_color==WHITE else 'b'}")
            if self.idle:
                # gift mode: đầu hàng ngay khi match bắt đầu, không đợi tới lượt
                self.surrendered = True
                time.sleep(0.5)
                try:
                    self.ws.send(out_msg("SURRENDER"))
                    log("[surrender] gửi đầu hàng ngay khi START_MATCH")
                except Exception as e:
                    log(f"[surrender] gửi lỗi: {e}")
        elif cmd == "SET_TURN":
            slot_id = r.byte()
            turn_timeout = r.short()
            if slot_id == -2:
                log(f"[turn] countdown ({turn_timeout}s) — chuẩn bị")
                return
            player_remain = r.short()
            if slot_id in (0, 1):
                self.turn_color = WHITE if slot_id == 0 else BLACK
                log(f"[turn] slot={slot_id} ({'w' if self.turn_color==WHITE else 'b'}) "
                    f"timeout={turn_timeout}s mine={self.turn_color == self.my_color}")
                self.turn_event.set()
            else:
                log(f"[turn] slot={slot_id} timeout={turn_timeout}s")
        elif cmd == "MOVE":
            pos = r.short()
            sym = r.ubyte()
            color = SYMBOL.get(sym)
            if color and 0 <= pos < 64:
                f = flips_for(self.board, pos, color)
                if f is None:
                    log(f"[move] server đặt {pos} — board lệch, bỏ qua apply")
                else:
                    apply_move(self.board, pos, color, f)
                log(f"[move] {'w' if color==WHITE else 'b'} -> {pos} "
                    f"(x={pos % 8},y={pos // 8}) flips={len(f or [])}")
                # KHÔNG set turn_event ở đây: SET_TURN mới là sự thật về lượt.
                # MOVE của chính mình đến trước SET_TURN → đánh thức sớm → PLAY bị từ chối.
        elif cmd == "GAMEOVER":
            count = r.byte()
            for _ in range(count):
                sid = r.byte()
                grade = r.byte()
                earn = r.long()
                if sid == self.my_slot:
                    if grade in (10,):
                        gname = "HÒA"
                    elif grade in (11, 1) or grade > 4:
                        gname = "THẮNG"
                    else:
                        gname = "THUA"
                    log(f"[gameover] bạn {gname} (grade={grade}) earn={earn}")
            result = r.string()
            self.games_played += 1
            self.playing = False
            self.turn_event.set()
            if self.close_after_game:
                self.stop_flag = True
            if self.recreate_after_game:
                self.game_end_event.set()
            log(f"[gameover] {result!r}")
        elif cmd == "SLOT_IN_TABLE_CHANGED":
            name = r.string()
            sid = r.byte()
            chip = r.long()
            score = r.long()
            level = r.byte()
            r.short()          # avatarId
            r.ascii()          # avatar
            r.byte()           # tagId
            owner = r.byte()
            pid = r.long()
            star = r.long()
            log(f"[slot] slot={sid} {name!r} chip={chip} owner={owner} pid={pid}")
        elif cmd == "BALANCE_CHANGED":
            sid = r.byte()
            chip = r.long()
            star = r.long()
            r.long(); r.long()
            if sid == getattr(self, "my_slot", -1):
                self.balance = chip
                log(f"[balance] {chip} xu")
        elif cmd == "ALERT":
            content = r.string()
            log(f"[alert] {content!r}")
        elif cmd in ("PLAYER_ENTERED", "PLAYER_EXITED"):
            log(f"[{cmd.lower()}] {payload.hex()[:400]}")
        else:
            log(f"[rx] broadcast {cmd} len={len(payload)} hex={payload.hex()[:400]}")

    # ----- luồng vào bàn -----
    def enter_zone(self):
        # ENTER_PLACE hay bị timeout khi server tải nặng → thử 3 lần, timeout 20s.
        r = None
        for attempt in range(3):
            try:
                st, r, msg = self.send("ENTER_PLACE",
                                       write_ascii("Lobby.othello")
                                       + write_string("") + write_byte(0),
                                       timeout=20)
                if r is not None:
                    break
            except Exception as e:
                msg = f"{type(e).__name__}: {e}"
            log(f"[place] ENTER_PLACE lỗi ({msg}) — thử lại {attempt + 1}/3")
            time.sleep(4)
        if r is None:
            raise RuntimeError(f"ENTER_PLACE lỗi: {msg}")
        currency = r.byte()
        rate = r.short()
        log(f"[place] Lobby.othello currency={currency} rate={rate / 10}")
        # vào room trước khi tạo bàn (CREATE_RULE báo NotInRoom nếu đứng ở zone)
        st, r, msg = self.send("LIST_ZONE_ROOM", timeout=20)
        rooms = []
        count = r.byte()
        for _ in range(count):
            rid = r.byte()
            name = r.string()
            clients = r.short()
            tables = r.short()
            max_t = min(r.short(), 80)
            rooms.append((rid, name, clients, tables, max_t))
            log(f"[room] id={rid} {name!r} clients={clients} tables={tables}/{max_t}")
        if not rooms:
            raise RuntimeError("không có room nào trong zone")
        if getattr(self, "room_id", None) is not None:
            want = int(self.room_id)
            found = next((x for x in rooms if x[0] == want), None)
            if found is None:
                raise RuntimeError(f"room {want} không tồn tại (có {[x[0] for x in rooms]})")
            rid, name, clients, tables, max_t = found
            log(f"[room] chọn room {rid} {name!r} theo cấu hình")
        else:
            rid, name, clients, tables, max_t = max(
                rooms, key=lambda x: (x[3] < x[4], x[2]))
        st, r, msg = self.send("ENTER_CHILD_PLACE",
                               write_ascii(str(rid)) + write_string("") + write_byte(0),
                               timeout=20)
        if r is None:
            raise RuntimeError(f"ENTER_CHILD_PLACE lỗi: {msg}")
        currency = r.byte()
        rate = r.short()
        self.room_id = rid
        log(f"[place] room {rid} {name!r} currency={currency} rate={rate / 10}")

    def create_table(self):
        args = [("password", ""), ("formattedName", "")]
        payload = write_byte(self.bet_amt_id) + write_byte(len(args))
        for k, v in args:
            payload += write_ascii(k) + write_string(v)
        st, r, msg = self.send("CREATE_RULE", payload)
        if r is None:
            raise RuntimeError(f"CREATE_RULE lỗi: {msg}")
        place_id = r.ascii()
        entrance = r.int()
        self.table_id = place_id
        log(f"[table] tạo bàn id={place_id} entrance={entrance}")

    def fetch_table(self):
        # Phòng đầy (40/40) + nhiều job chạy song song → server hay trả lời chậm.
        # Timeout 20s và thử 3 lần thay vì 1 lần.
        msg = None
        for attempt in range(3):
            try:
                st, r, msg = self.send("GET_TABLE_DATA_EX", write_ascii(""),
                                       timeout=20)
                if r is not None:
                    break
            except Exception as e:
                msg = f"{type(e).__name__}: {e}"
            log(f"[table] GET_TABLE_DATA_EX lỗi ({msg}) — thử lại {attempt + 1}/3")
            time.sleep(5)
        if r is None:
            raise RuntimeError(f"GET_TABLE_DATA_EX lỗi: {msg}")
        # fillStateData
        states = r.byte()
        for _ in range(states):
            r.byte()          # sid
            r.ascii()         # code
            r.byte()          # mode
            cmds = r.byte()
            for _ in range(cmds):
                r.byte()      # position
                r.ascii()     # code
                r.string()    # name
                r.byte()      # fillBoardState
                r.byte()      # takeConfirmation
        r.byte()              # beginStateId
        # fillTableData
        my_slot = r.byte()
        playing = r.byte() == 1
        count = r.byte()
        players = []
        for _ in range(count):
            sid = r.byte()
            pid = r.long()
            name = r.string()
            r.short()         # avatarId
            r.ascii()         # avatar
            r.byte()          # tagId
            chip = r.long()
            star = r.long()
            score = r.long()
            lvl = r.byte()
            owner = r.byte() == 1
            if sid == my_slot:
                self.balance = chip
            players.append((sid, pid, name, chip, owner))
        cur_turn_slot = r.byte()
        cur_timeout = r.short()
        slot_remain = r.short()
        cur_state = r.byte()
        # fillPlayerMatchPoint
        mp = r.byte()
        for _ in range(mp):
            r.byte(); r.int()
        # fillBoardData
        hc = r.byte()
        vc = r.byte()
        dl = r.short()
        data = r.raw(dl)
        turn = r.byte()
        auto_start = r.byte()
        currency = r.byte()
        n_args = r.byte()
        args = {}
        for _ in range(n_args):
            k = r.ascii()
            args[k] = r.string()

        self.players = players
        self.my_slot = my_slot
        self.my_color = WHITE if my_slot == 0 else BLACK
        self.playing = playing
        self.board = bytearray(64)
        pos = 0
        b = Reader(data)
        while pos < min(64, hc * vc):
            v = b.ubyte()
            for shift in (6, 4, 2, 0):
                if pos >= 64:
                    break
                cell = (v >> shift) & 3
                if cell in (0, 1):
                    self.board[pos] = SYMBOL[cell]
                pos += 1
        self.turn_color = SYMBOL.get(turn, WHITE)
        log(f"[table] mySlot={my_slot} ({'trắng' if self.my_color==WHITE else 'đen'}) "
            f"playing={playing} autoStart={auto_start} turn="
            f"{'w' if self.turn_color==WHITE else 'b'}")
        for sid, pid, name, chip, owner in players:
            log(f"[table] slot={sid} {name!r} chip={chip} owner={owner}")
        if my_slot >= 0:
            self.started.set()

    def sit(self):
        st, r, msg = self.send("SET_CLIENT_MODE", write_byte(1))
        log("[mode] ngồi chơi (MODE_PLAY)")

    def join_table(self):
        """Vào bàn có sẵn theo place id (vd bàn do bot nguyen066 tạo)."""
        st, r, msg = self.send(
            "ENTER_CHILD_PLACE",
            write_ascii(self.join_id) + write_string("") + write_byte(0),
            timeout=8)
        if r is None:
            raise RuntimeError(f"join bàn {self.join_id} lỗi: {msg}")
        currency = r.byte()
        rate = r.short()
        self.table_id = self.join_id
        log(f"[join] vào bàn {self.join_id} currency={currency} rate={rate / 10}")

    def worst_move(self, board, color, moves):
        """Chọn nước tệ nhất (giả thua): tối đa hoá mobility đối thủ."""
        opp = 3 - color
        best, best_score = None, None
        for pos, flips in moves.items():
            b = bytearray(board)
            apply_move(b, pos, color, flips)
            my_mob = len(valid_moves(b, opp))          # đối thủ đi được nhiều
            opp_mob = len(valid_moves(b, color))       # ta đi được ít
            score = my_mob - opp_mob
            if best_score is None or score > best_score:
                best, best_score = pos, score
        return best

    # ----- vòng chơi -----
    def play_loop(self):
        while not self.stop_flag:
            self.turn_event.wait(timeout=30)
            if self.stop_flag:
                return
            self.turn_event.clear()
            if self.game_end_event.is_set() or self.session_over:
                return
            if not self.playing:
                # ván chưa/không chạy: nếu bàn đủ 2 người mà server chưa start thì chờ
                continue
            if self.idle:
                if self.playing and not self.surrendered:
                    self.surrendered = True
                    time.sleep(0.6)
                    try:
                        self.ws.send(out_msg("SURRENDER"))
                        log("[surrender] đã gửi lệnh đầu hàng")
                    except Exception as e:
                        log(f"[surrender] gửi lỗi: {e}")
                if self.one_shot and not self.playing:
                    log("[one-shot] gameover nhận — thoát để đổi nick")
                    self.stop_flag = True
                elif self.one_shot and self.surrendered:
                    # đợi GAMEOVER tối đa 8s để server ghi nhận thua
                    t0 = time.time()
                    while self.playing and time.time() - t0 < 8 and not self.stop_flag:
                        time.sleep(0.3)
                    log(f"[one-shot] kết thúc (playing={self.playing}) — đổi nick")
                    self.stop_flag = True
                continue
            if self.my_slot < 0:
                continue
            if self.turn_color != self.my_color:
                continue
            if self.engine is None:
                time.sleep(0.6)
                continue
            mv = valid_moves(self.board, self.my_color)
            if not mv:
                log("[bot] không có nước hợp lệ — chờ server tự bỏ lượt")
                time.sleep(0.6)
                continue
            pos = (self.worst_move(self.board, self.my_color, mv) if self.throw
                   else self.engine.best_move(bytes(self.board), self.my_color))
            if pos is None:
                # edax trả pass/lỗi: thử restart 1 lần, vẫn None → chờ server tự xử lý
                log("[bot] edax trả None — restart edax rồi thử lại ván sau")
                time.sleep(0.6)
                continue
            if pos is None:
                log("[bot] không có nước hợp lệ — chờ server tự bỏ lượt")
                time.sleep(0.6)
                continue
            st, rr, emsg = self.send("PLAY", write_short(pos), timeout=6.0)
            if emsg:
                log(f"[bot] PLAY {pos} (x={pos % 8},y={pos // 8}) LỖI: {emsg}")
            else:
                log(f"[bot] PLAY {pos} (x={pos % 8},y={pos // 8}) OK")

    # ----- chạy 1 phiên -----
    def scan_tables(self, names, rid_entry=0x30):
        """Vào room rồi dump/quét bàn theo tên chủ bàn. names = list lower."""
        import struct as _s
        self.enter_zone()
        print(f"[scan] room_id={self.room_id} names={names}", flush=True)
        for label, frame in (
            ("412+room", _s.pack("!H", 412) + bytes([self.room_id])),
            ("412+zero", _s.pack("!H", 412) + bytes([0])),
            ("411+room", _s.pack("!H", 411) + bytes([self.room_id])),
            ("411+zero", _s.pack("!H", 411) + bytes([0])),
        ):
            print(f"[scan] === {label} {frame.hex()}", flush=True)
            try:
                self.ws.send(frame)
            except Exception as e:
                print(f"[scan] send err {e}", flush=True)
            time.sleep(5)
        # thử ENTER_CHILD_PLACE với id byte để xác nhận cách vào bàn
        for variant in (bytes([rid_entry]), str(rid_entry).encode(), b""):
            frame = struct.pack("!H", 402) + write_ascii(variant.decode("latin1")) + write_string("") + write_byte(0)
            print(f"[scan] === try join placeId={variant!r} {frame.hex()}", flush=True)
            try:
                self.ws.send(frame)
            except Exception as e:
                print(f"[scan] join send err {e}", flush=True)
            time.sleep(4)
            try:
                self.fetch_table()
                for pl in self.players:
                    print(f"[scan] players: {pl}", flush=True)
            except Exception as e:
                print(f"[scan] fetch err {e}", flush=True)
        print("[scan] done", flush=True)

    def run_once(self):
        self.session_over = False
        self.players = []
        self.http_login()
        self.ws_connect()
        self.pending = {}
        self.rx_thread = threading.Thread(target=self.rx_loop, daemon=True)
        self.rx_thread.start()

        def _hb():
            while not self.stop_flag:
                time.sleep(12)
                try:
                    self.ws.send(out_msg("PING"))
                except Exception:
                    return
        threading.Thread(target=_hb, daemon=True).start()
        self.send("LOGIN", write_ascii(self.nick) + write_int(self.token)
                  + write_ascii("5.0.2") + write_ascii("") + write_ascii(self.game_id)
                  + write_byte(1), timeout=10)
        log("[ws] LOGIN OK")
        self.enter_zone()
        if self.join_id:
            self.join_table()
            if self.owner_name:
                import unicodedata

                def _norm(x):
                    return unicodedata.normalize("NFC", (x or "").strip())
                self.fetch_table()
                owner = next((p for p in self.players if p[4]), None)
                if not owner or _norm(owner[2]) != _norm(self.owner_name):
                    got = owner[2] if owner else "?"
                    raise RuntimeError(
                        f"bàn {self.join_id} KHÔNG phải chủ '{self.owner_name}' "
                        f"(thực tế: {got!r}) — không ngồi")
            ent = getattr(self, "entrance", 0) or 0
            if ent and self.balance is not None and self.balance < ent:
                raise RuntimeError(
                    f"balance {self.balance} < entrance {ent} — không ngồi "
                    f"(tránh treo bàn chủ)")
        else:
            try:
                self.create_table()
            except TimeoutError:
                # có thể đang kẹt ở bàn cũ → rời rồi tạo lại
                log("[table] CREATE timeout — thử ENTER_PARENT_PLACE rồi tạo lại")
                try:
                    self.send("ENTER_PARENT_PLACE", write_string("") + write_byte(0), timeout=6)
                except Exception:
                    pass
                self.enter_zone()
                self.create_table()
        self.sit()
        self.fetch_table()
        for _ in range(10):
            if self.my_slot >= 0:
                break
            time.sleep(1.0)
            self.fetch_table()
        ent = getattr(self, "entrance", 0) or 0
        if ent and self.balance is not None and self.balance < ent:
            raise RuntimeError(
                f"balance {self.balance} < entrance {ent} — rời bàn "
                f"(server không cho bắt đầu ván)")
        self.play_loop()

    def run(self):
        backoff = 5
        while not self.stop_flag:
            self.game_end_event.clear()
            try:
                self.run_once()
                log("[ws] phiên kết thúc")
                backoff = 5
            except Exception as e:
                log(f"[err] {type(e).__name__}: {e}")
            try:
                if self.ws is not None:
                    self.ws.close()
            except Exception:
                pass
            for t in range(backoff, 0, -1):
                if self.stop_flag:
                    return
                time.sleep(1)
            backoff = min(backoff + 5, 60)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bet", type=int, default=3, help="betAmtId (3 = 300 xu)")
    ap.add_argument("--time", type=int, default=2000, help="ms tư duy mỗi nước")
    ap.add_argument("--edax", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "edax", "lEdax"),
        help="đường dẫn binary lEdax")
    ap.add_argument("--user", default=None)
    ap.add_argument("--password", default=None)
    ap.add_argument("--session", default=None,
                    help="file cookies JSON (vd gamevh_session.json từ bridge game8)")
    ap.add_argument("--join", default=None,
                    help="vào bàn có sẵn theo place id (thay vì tạo bàn mới)")
    ap.add_argument("--throw", action="store_true",
                    help="đánh giả thua (chuyển xu cho đối thủ)")
    ap.add_argument("--recreate", action="store_true",
                    help="tạo bàn mới sau mỗi ván")
    ap.add_argument("--ethreads", type=int, default=4,
                    help="số thread edax (fleet nên để 1)")
    a = ap.parse_args()
    user = a.user or os.environ.get("GAMEVH_USER", "nguyen066")
    pwd = a.password or os.environ.get("GAMEVH_PASS", "nhat123456")
    bot = OthelloBot(user, pwd, a.bet, a.time, edax_path=a.edax, session_file=a.session,
                     join_id=a.join, throw=a.throw, threads=a.ethreads)
    bot.recreate_after_game = a.recreate

    def _sig(_s, _f):
        bot.stop_flag = True
        try:
            bot.ws.close()
        except Exception:
            pass
        os._exit(0)
    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    bot.run()


if __name__ == "__main__":
    main()
