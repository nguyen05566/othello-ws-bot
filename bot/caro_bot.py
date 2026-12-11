#!/usr/bin/env python3
"""caro_bot.py — client WebSocket thuần cho caro gamevh.net (Lobby.caro.0), AI = embryo caro6.

Không dùng Playwright/Chromium: đăng nhập bằng session cookies (JSESSIONID) có sẵn,
nói chuyện trực tiếp wss://gamevh.net/ws/gameServer theo protocol của gamvh.user.js.

Luồng:
  ENTER_PLACE "Lobby.caro.0" -> CREATE_RULE(betId) -> GET_TABLE_DATA_EX + SET_READY
  -> START_MATCH (RLE bàn) -> SET_TURN(sid) -> embryo.get_move -> PLAY(pos)
  -> MOVE/GAMEOVER -> SET_READY chờ ván mới.
"""
import json
import os
import re
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gamevh_ws import (WS, out_msg, write_ascii, write_byte, write_int,
                       write_string)  # noqa: E402
from gamevh_access import install_dns_patch  # noqa: E402

EMPTY = -1
CIRCLE, CROSS = 0, 1

CARO_CMD = {
    300: "PONG", 301: "PING", 401: "ENTER_PLACE", 402: "ENTER_CHILD_PLACE",
    405: "CREATE_RULE", 406: "PLAYER_ENTERED", 407: "PLAYER_EXITED",
    411: "LIST_ZONE_TABLE", 412: "LIST_TABLE", 413: "LIST_BET_AMT",
    415: "TABLE_DATA", 417: "START_MATCH", 418: "GAMEOVER",
    420: "SET_TURN", 421: "SET_PLAYER_STATUS", 431: "BALANCE_CHANGED",
    433: "GET_TABLE_DATA_EX", 434: "SET_READY", 502: "PLAY", 529: "MOVE",
    534: "SURRENDER",
}
REQ_CMDS = {302, 401, 402, 405, 502, 314}

# Server trả danh sách này qua LIST_BET_AMT (413). Các mức cao hơn 2000
# từng bị thiếu trong bản cũ nên không thể tạo bàn 40k dù tài khoản đủ xu.
BET_LADDER = [20, 40, 100, 200, 400, 1000, 2000, 4000, 10000, 20000, 40000, 100000]


def bet_amount(bet_id):
    """Số xu của betAmtId, hoặc None nếu id nằm ngoài ladder."""
    if 0 <= bet_id < len(BET_LADDER):
        return BET_LADDER[bet_id]
    return None


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


class Reader:
    def __init__(self, buf):
        self.buf = buf
        self.off = 0

    def need(self, n):
        if self.off + n > len(self.buf):
            raise ValueError(f"read overflow off={self.off} need={n} len={len(self.buf)}")

    def ubyte(self):
        self.need(1)
        v = self.buf[self.off]
        self.off += 1
        return v

    def byte(self):
        v = self.ubyte()
        return v - 256 if v > 127 else v

    def ushort(self):
        self.need(2)
        v = struct.unpack("!H", self.buf[self.off:self.off + 2])[0]
        self.off += 2
        return v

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


class CaroBot:
    def __init__(self, session_file=None, bet_id=4, engine=None):
        self.session_file = session_file
        self.bet_id = bet_id
        self.engine = engine
        self.ws = None
        self.cookie_header = ""
        self.nick = "?"
        self.w = 15
        self.h = 19
        self.grid = [[EMPTY] * self.w for _ in range(self.h)]
        self.history = []
        self.my_slot = None
        self.my_symbol = None
        self.turn_slot = None
        self.playing = False
        self.balance = None
        self.games_played = 0
        self.game_no = 0
        self.pending = {}
        self.lock = threading.Lock()
        self.turn_event = threading.Event()
        self.stop_flag = False
        self.session_over = False
        self.last_activity = time.time()
        self.last_gameover = 0.0
        self.table_ok = False
        self.engine_game_no = -1
        self.last_opp_left = 0.0
        self.waiting_since = 0.0
        # Sau gameover/không ai vào: chờ bao lâu rồi đóng WS để nối lại.
        # KHÔNG gửi LEAVE_PLACE (401) — LEAVE làm hỏng place-state, CREATE_RULE sau đó timeout.
        self.rematch_wait = 300.0
        self.broke = False
        self.surrender_on_start = False
        self.surrendered = False
        self.exit_after_gameover = False
        # Bàn có mật khẩu / join bàn có sẵn
        self.table_password = ""     # mật khẩu khi tạo bàn (CREATE_RULE)
        self.table_id = None         # place_id server trả sau CREATE_RULE
        self.join_table_id = None    # nếu đặt: không tạo bàn mà JOIN bàn này (402)
        self.join_wait_timeout = 180  # giây tối đa chờ ván xong sau khi join

    # ---------------- login / WS ----------------
    def http_login(self):
        import requests
        install_dns_patch()
        data = json.load(open(self.session_file))
        self.nick = data.get("nick", "?")
        cookies = data.get("cookies", [])
        if not any(c.get("name") == "JSESSIONID" for c in cookies):
            raise RuntimeError("session file thiếu JSESSIONID")
        s = requests.Session()
        for c in cookies:
            s.cookies.set(c["name"], c["value"],
                          domain=c.get("domain") or ".gamevh.net",
                          path=c.get("path", "/"))
        page = s.get("https://gamevh.net/play/caro", timeout=30).text
        m_tok = re.search(r"var token\s*=\s*(-?\d+)", page)
        if not m_tok:
            raise RuntimeError("không lấy được token từ /play/caro")
        self.token = int(m_tok.group(1))
        m_nick = re.search(r"currentPlayerNickName\s*=\s*'([^']*)'", page)
        if m_nick:
            self.nick = m_nick.group(1)
        self.game_id = "caro"
        self.cookie_header = "; ".join(f"{k}={v}" for k, v in s.cookies.get_dict().items())
        log(f"[login] page OK nick={self.nick} token={self.token}")

    def ws_login(self):
        payload = (write_ascii(self.nick) + write_int(self.token)
                   + write_ascii("5.0.2") + write_ascii("")
                   + write_ascii(self.game_id) + write_byte(1))
        status, _, msg = self.send(302, payload, wait=True, timeout=10)
        if status is None:
            raise RuntimeError("LOGIN timeout")
        if status != 0:
            raise RuntimeError(f"LOGIN status={status} msg={msg!r}")
        log(f"[ws] LOGIN OK nick={self.nick}")

    def ws_connect(self):
        self.ws = WS("gamevh.net", "/ws/gameServer", self.cookie_header)
        log("[ws] connected")

    def send(self, cmd_id, payload=b"", wait=False, timeout=8.0):
        self.ws.send(struct.pack("!BB", cmd_id >> 8, cmd_id & 0xFF) + payload)
        if not wait:
            return 0, None, None
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self.lock:
                q = self.pending.get(cmd_id)
                if q:
                    return q.pop(0)
            time.sleep(0.02)
        return None, None, "timeout"

    def _decode(self, data):
        b0 = data[0]
        if b0 > 127:
            n = b0 - 256
            return None, data[1:1 + n], data[1 + n:]
        cid = (b0 << 8) | data[1]
        return cid, None, data[2:]

    # ---------------- rx ----------------
    def rx_loop(self):
        try:
            self._rx()
        finally:
            self.session_over = True
            self.turn_event.set()

    def _rx(self):
        while not self.stop_flag:
            try:
                op, data = self.ws.recv_frame(timeout=20)
            except Exception:
                break
            if op == 8:
                log("[ws] server close")
                break
            if op == 9:
                self.ws.send(b"", opcode=10)
                continue
            if op == 1:
                import base64
                try:
                    data = base64.b64decode(data)
                except Exception:
                    pass
            if not data or len(data) < 2:
                continue
            cid, name, rest = self._decode(data)
            if cid is None:
                continue
            if cid == 301:
                self.send(300)
                continue
            if cid == 300:
                continue
            cmd = CARO_CMD.get(cid, f"id{cid}")
            if cid in REQ_CMDS:
                r = Reader(rest)
                try:
                    status = r.byte()
                except Exception:
                    continue
                if status != 0:
                    try:
                        msg = r.string()
                    except Exception:
                        msg = r.rest().decode("latin-1", "replace")
                    log(f"[rx] {cmd} STATUS={status} msg={msg!r}")
                    with self.lock:
                        self.pending.setdefault(cid, []).append((status, None, msg))
                    continue
                with self.lock:
                    self.pending.setdefault(cid, []).append((0, r, None))
            else:
                try:
                    self.handle_broadcast(cid, cmd, rest)
                except Exception as e:
                    log(f"[rx] {cmd} parse loi: {e} data={rest.hex()[:120]}")

    # ---------------- game ----------------
    @staticmethod
    def _decode_rle(rle, w, h):
        grid = [[EMPTY] * w for _ in range(h)]
        stones = []
        pos = 0
        for v in rle:
            if pos >= w * h:
                break
            if v > 127:
                pos += 256 - v
            else:
                y, x = divmod(pos, w)
                if 0 <= x < w and 0 <= y < h:
                    grid[y][x] = v
                    stones.append([x, y, v])
                pos += 1
        return grid, stones

    def handle_broadcast(self, cid, cmd, payload):
        r = Reader(payload)
        if cid == 405:  # CREATE_RULE broadcast? không xảy ra, đã xử lý ở pending
            return
        if cid == 420:  # SET_TURN
            sid = r.byte()
            turn_timeout = r.short()
            remain = r.short()
            if sid == -2:
                log(f"[turn] countdown {turn_timeout}s -> ready")
                self.send(434)
                return
            if sid < 0:
                self.turn_slot = sid
                self.turn_event.clear()
                return
            self.turn_slot = sid
            log(f"[turn] sid={sid} timeout={turn_timeout}s remain={remain} mine={sid == self.my_slot}")
            if self.playing and self.my_slot is None:
                self.send(433, write_ascii(""), wait=False)
            if self.playing and sid == self.my_slot and not self.session_over:
                self.turn_event.set()
            return
        if cid == 417:  # START_MATCH
            pc = r.byte()
            for _ in range(pc):
                r.byte()
                r.int()
            w = r.ubyte()
            h = r.ubyte()
            r.short()
            dl = r.ushort()
            rle = r.raw(dl) if 0 < dl < 4096 else b""
            log(f"[match] rle={rle.hex()[:160]} dl={dl}")
            self.w, self.h = w, h
            self.grid, self.history = self._decode_rle(rle, w, h)
            self.playing = True
            self.waiting_since = 0.0
            self.games_played += 1
            self.game_no += 1
            self.turn_event.clear()
            self.last_activity = time.time()
            log(f"[match] START {w}x{h} games={self.games_played} stones={len(self.history)}")
            if self.surrender_on_start and not self.surrendered:
                self.surrendered = True
                log("[surr] match start — đầu hàng ngay")
                try:
                    self.send(534)
                except Exception as e:
                    log(f"[surr] lỗi: {e}")
            self.send(433, write_ascii(""), wait=False)
            self.send(434)
            return
        if cid == 529:  # MOVE
            pos = r.short()
            sym = r.ubyte()
            y, x = divmod(pos, self.w)
            if 0 <= x < self.w and 0 <= y < self.h and self.grid[y][x] == EMPTY:
                self.grid[y][x] = sym
                self.history.append([x, y, sym])
            self.last_activity = time.time()
            log(f"[move] ({x},{y}) sym={sym} stones={len(self.history)}")
            return
        if cid == 418:  # GAMEOVER
            entries = []
            try:
                cnt = r.ubyte()
                for _ in range(cnt):
                    sid = r.byte()
                    res = r.byte()
                    amt = r.long()
                    entries.append((sid, res, amt))
            except Exception:
                pass
            try:
                msg = r.string()
            except Exception:
                msg = ""
            mine = next((e for e in entries if e[0] == self.my_slot), None)
            self.playing = False
            self.turn_slot = None
            self.last_gameover = time.time()
            self.waiting_since = time.time()
            self.last_activity = time.time()
            result = "?"
            if mine:
                result = "THANG" if mine[2] > 0 else ("HOA" if mine[2] == 0 else "THUA")
            log(f"[gameover] {result} entries={entries} msg={msg!r} balance={self.balance}")
            self.send(433, write_ascii(""), wait=False)
            self.send(434)
            if self.exit_after_gameover:
                log("[gift] gameover — thoát")
                self.stop_flag = True
            return
        if cid == 433:
            self.parse_table(Reader(payload))
            return
        if cid == 431:  # BALANCE_CHANGED
            try:
                flag = r.byte()
                val = r.long()
                if flag in (-1, 0) and val is not None:
                    self.balance = val
                    log(f"[balance] {val} xu")
            except Exception:
                pass
            return
        if cid == 406:  # PLAYER_ENTERED
            try:
                name = r.string()
                log(f"[table] player entered {name!r}")
            except Exception:
                name = "?"
            self.last_opp_left = 0.0
            self.waiting_since = 0.0
            self.send(433, write_ascii(""), wait=False)
            return
        if cid == 407:  # PLAYER_EXITED
            if self.playing:
                log("[table] player exited (đang chơi — bỏ qua)")
                return
            log("[table] player exited — ở lại bàn chờ người mới")
            self.my_slot = None
            self.my_symbol = None
            self.turn_slot = None
            self.turn_event.clear()
            self.last_opp_left = time.time()
            self.waiting_since = time.time()
            self.send(434)
            return
        if cid == 503:
            log(f"[rx] id503 {payload.hex()[:40]}")
            return

    def parse_table(self, r):
        try:
            st = r.byte()
            if st != 0:
                log(f"[table] GET_TABLE status={st}")
                self.table_ok = False
                return
            seats = r.ubyte()
            for _ in range(seats):
                r.ubyte()
                r.ascii()
                r.ubyte()
                child = r.ubyte()
                for _ in range(child):
                    r.ubyte()
                    r.ascii()
                    r.string()
                    r.ubyte()
                    r.ubyte()
            r.ubyte()
            slot = r.byte()
            playing = r.ubyte() == 1
            pc = r.ubyte()
            bal = None
            for _ in range(pc):
                sid = r.byte()
                r.long()
                name = r.string()
                r.ushort()
                r.ascii()
                r.byte()
                v1 = r.long()
                r.long()
                r.long()
                r.ubyte()
                r.ubyte()
                if sid == slot and v1 > 0:
                    bal = v1
                    self.my_symbol = CIRCLE if slot == 0 else CROSS
                if sid == slot:
                    self.my_name = name
            cur = r.byte()
            r.short()
            r.short()
            r.ubyte()
            mc = r.ubyte()
            for _ in range(mc):
                r.byte()
                r.int()
            w = r.ubyte()
            h = r.ubyte()
            r.short()
            dl = r.ushort()
            rle = r.raw(dl) if 0 < dl < 4096 else b""
            self.my_slot = slot
            self.table_ok = True
            self.playing = playing
            if bal is not None:
                self.balance = bal
            if playing:
                self.w, self.h = w, h
                grid, stones = self._decode_rle(rle, w, h)
                if len(stones) > len(self.history):
                    self.grid, self.history = grid, stones
            log(f"[table] slot={slot} sym={self.my_symbol} playing={playing} "
                f"turn={cur} bal={self.balance} stones={len(self.history)}")
            if playing and cur == slot and not self.session_over:
                self.turn_event.set()
        except Exception as e:
            log(f"[table] parse loi: {e}")

    # ---------------- move worker ----------------
    def play_loop(self):
        while not self.stop_flag and not self.session_over:
            if not self.turn_event.wait(1.0):
                continue
            self.turn_event.clear()
            if not self.playing or self.my_slot is None:
                continue
            if self.surrender_on_start and not self.surrendered:
                self.surrendered = True
                log("[surr] match start — đầu hàng ngay")
                try:
                    self.send(534)
                except Exception as e:
                    log(f"[surr] lỗi: {e}")
                time.sleep(1.0)
                continue
            if self.turn_slot != self.my_slot:
                continue
            try:
                mv = self.compute_move()
            except Exception as e:
                log(f"[ai] loi: {e}")
                mv = None
            if not mv:
                log("[ai] khong co nuoc — cho turn sau")
                continue
            x, y = mv
            if not (0 <= x < self.w and 0 <= y < self.h) or self.grid[y][x] != EMPTY:
                log(f"[ai] nuoc ({x},{y}) khong hop le — bo qua")
                continue
            self.grid[y][x] = self.my_symbol
            self.history.append([x, y, self.my_symbol])
            pos = y * self.w + x
            log(f"[ai] PLAY ({x},{y}) sym={self.my_symbol} stones={len(self.history)}")
            self.send(502, struct.pack("!BB", (pos >> 8) & 0xFF, pos & 0xFF))
            time.sleep(0.15)

    def compute_move(self):
        if self.engine is None:
            return None
        if self.engine_game_no != self.game_no:
            ok = self.engine.start_game(my_symbol=self.my_symbol)
            log(f"[ai] embryo start_game gameNo={self.game_no} sym={self.my_symbol} ok={ok}")
            if not ok:
                return None
            self.engine_game_no = self.game_no
        return self.engine.get_move(self.history, self.my_symbol)

    # ---------------- main ----------------
    def enter_place(self):
        self.send(401, write_ascii("Lobby.caro.0") + write_string("") + write_byte(1),
                  wait=False)
        time.sleep(6.0)

    def create_table(self, timeout=10):
        amount = bet_amount(self.bet_id)
        if amount is None:
            log(f"[create] betAmtId={self.bet_id} không có trong ladder {BET_LADDER}")
            return False
        if self.balance is not None and self.balance < amount:
            log(f"[create] balance {self.balance} < bet {amount} — không đủ xu")
            self.broke = True
            return False
        # LƯU Ý: CREATE_RULE với password khác rỗng làm server ĐÓNG WS.
        # Luôn tạo bàn không mật khẩu; muốn kín bàn thì SET_TABLE_PASSWORD (409) sau.
        payload = write_byte(self.bet_id) + write_byte(2)
        payload += write_ascii("formattedName") + write_string("Bàn Caro Việt")
        payload += write_ascii("password") + write_string("")
        log(f"[create] CREATE_RULE bet={amount} (id{self.bet_id})")
        self.surrendered = False
        status, r, msg = self.send(405, payload, wait=True, timeout=timeout)
        if status is None:
            log("[create] timeout")
            return False
        if status != 0:
            log(f"[create] loi status={status} msg={msg!r}")
            if status == 17:
                self.broke = True
            return False
        try:
            self.table_id = r.ascii()
            entrance = r.int()
            log(f"[create] OK — bàn id={self.table_id} entrance={entrance}")
        except Exception:
            self.table_id = None
            log("[create] OK — cho doi thu (không đọc được place_id)")
        # CREATE_RULE với password khác rỗng làm server đóng WS — đặt mật khẩu
        # bằng SET_TABLE_PASSWORD (409) SAU khi tạo; thất bại thì bỏ qua (bàn public).
        self.pw_ok = False
        if self.table_password and self.table_id is not None:
            try:
                st2, _, m2 = self.send(409, write_string(self.table_password),
                                       wait=True, timeout=6)
                self.pw_ok = (st2 == 0)
                log(f"[pw] SET_TABLE_PASSWORD status={st2} msg={m2!r} → "
                    f"{'OK' if self.pw_ok else 'thất bại — bàn public'}")
            except Exception as e:
                log(f"[pw] 409 lỗi: {type(e).__name__}: {e}")
        self.table_ok = True
        self.send(433, write_ascii(""), wait=False)
        time.sleep(1.0)
        self.send(434)
        return True

    def join_and_wait(self):
        """Vào bàn có sẵn (place_id), ngồi, ready, chờ ván xong.

        Dùng cho nick phụ: join bàn mật khẩu của main rồi SURRENDER ngay khi
        START_MATCH (nếu surrender_on_start). Trả về True nếu có GAMEOVER.
        """
        self.enter_place()
        log(f"[join] ENTER_CHILD_PLACE id={self.join_table_id} "
            f"password={'có' if self.table_password else 'không'}")
        status, r, msg = self.send(402, write_ascii(str(self.join_table_id))
                                   + write_string(self.table_password or "")
                                   + write_byte(0), wait=True, timeout=12)
        if status is None:
            log("[join] timeout")
            return False
        if status != 0:
            log(f"[join] lỗi status={status} msg={msg!r}")
            return False
        log("[join] vào bàn OK — ngồi chơi (SET_CLIENT_MODE 1)")
        self.send(314, write_byte(1), wait=True, timeout=8)
        time.sleep(1.0)
        self.send(433, write_ascii(""), wait=False)
        time.sleep(1.5)
        self.send(434)
        deadline = time.time() + self.join_wait_timeout
        while not self.stop_flag and not self.session_over:
            time.sleep(1)
            if self.last_gameover and time.time() - self.last_gameover < 3:
                return True
            if time.time() > deadline:
                log("[join] quá thời gian chờ ván — thoát")
                return False
        return bool(self.last_gameover)

    def run(self):
        if not self.cookie_header:
            self.http_login()
        self.ws_connect()
        threading.Thread(target=self.rx_loop, daemon=True).start()
        time.sleep(0.3)
        self.ws_login()

        def _hb():
            while not self.stop_flag and not self.session_over:
                time.sleep(12)
                try:
                    self.send(301)
                except Exception:
                    return
        threading.Thread(target=_hb, daemon=True).start()
        self.enter_place()

        def _ready_loop():
            while not self.stop_flag and not self.session_over:
                time.sleep(20)
                if self.table_ok and not self.playing:
                    self.send(434)
        threading.Thread(target=_ready_loop, daemon=True).start()

        threading.Thread(target=self.play_loop, daemon=True).start()
        if self.join_table_id:
            try:
                self.join_and_wait()
            finally:
                self.session_over = True
                try:
                    self.ws.close()
                except Exception:
                    pass
            log("[bot] dừng (join mode)")
            return
        while not self.stop_flag and not self.session_over:
            if self.broke:
                log("[bot] het xu — dung")
                break
            if not self.create_table():
                if self.broke:
                    log("[bot] het xu — dung")
                    break
                time.sleep(3)
                self.send(401, write_ascii("Lobby.caro.0") + write_string("") + write_byte(1),
                          wait=False)
                time.sleep(5)
                continue
            created = time.time()
            self.last_gameover = 0.0
            self.waiting_since = 0.0
            timed_out = False
            while not self.stop_flag and not self.session_over:
                time.sleep(1)
                if self.playing:
                    continue
                now = time.time()
                if self.waiting_since and now - self.waiting_since > self.rematch_wait:
                    log(f"[table] {int(self.rematch_wait)}s không có người vào — đóng WS nối lại")
                    timed_out = True
                    break
                if not self.waiting_since and now - created > 900:
                    log("[table] 15 phút không ai vào — đóng WS nối lại")
                    timed_out = True
                    break
            if timed_out:
                # Đóng WS và để runner nối lại bằng login mới (giống reload trang
                # của userscript). LEAVE_PLACE làm hỏng place-state.
                self.table_ok = False
                self.playing = False
                self.my_slot = None
                self.my_symbol = None
                try:
                    self.ws.close()
                except Exception:
                    pass
                self.session_over = True
                break
            if self.stop_flag or self.session_over:
                break
        log("[bot] dừng")
