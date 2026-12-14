#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""weiqi_bot.py — client WS thuần cho Cờ vây (Lobby.weiqi) trên gamevh.

Cùng framework với othello/caro: LOGIN(302, game_id="weiqi") ->
ENTER_PLACE(401) "Lobby.weiqi" -> ENTER_CHILD_PLACE(402) phòng/bàn ->
CREATE_RULE(405) -> SET_CLIENT_MODE(314) + SET_READY(434) ->
START_MATCH(417) -> SURRENDER(534) -> GAMEOVER(418).

Phòng weiqi: 0=Honshu, 2=Busan, 3=Hangzhou (chỉ dùng 2/3 — phòng vắng).
Bet ladder weiqi: [40,80,200,400,800,2000,4000,8000,20000,40000,80000,200000]
  id5=2000 (bàn gom), id10=80000, id11=200000 (bàn cash-out).
Rake 4%: thắng +1920 trên bàn 2000.

Bot không cần engine: host ngồi chờ sub vào surrender; sub đầu hàng ngay
khi START_MATCH. Số dư được cộng dồn từ GAMEOVER (entry của mình).
"""
import socket
import struct
import threading
import time

from gamevh_ws import WS, write_ascii, write_byte, write_int, write_string  # noqa: E402

GAME_ID = "weiqi"
ZONE = "Lobby.weiqi"
BET_LADDER = [40, 80, 200, 400, 800, 2000, 4000, 8000, 20000, 40000, 80000, 200000]
ROOMS = {"Honshu": 0, "Busan": 2, "Hangzhou": 3}
REQ_CMDS = {302, 401, 402, 405, 314, 412}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def bet_amount(bet_id):
    return BET_LADDER[bet_id] if 0 <= bet_id < len(BET_LADDER) else None


class WeiqiBot:
    def __init__(self, sess, bet_id=5, room_id=2, join_id=None):
        self.sess = sess
        self.nick = sess.get("nick", "?")
        self.token = sess.get("token")
        self.bet_id = bet_id
        self.room_id = room_id
        self.join_id = str(join_id) if join_id else None
        self.my_slot = 1 if join_id else 0     # chủ bàn=0, người vào=1
        self.balance = sess.get("balance") or 0
        self.ws = None
        self.table_id = None
        self.playing = False
        self.games_played = 0
        self.surrendered = False
        self.surrender_on_start = False
        self.gameover_event = threading.Event()
        self.started_event = threading.Event()
        self.stop_flag = False
        self.session_over = False
        self.pending = {}
        self.lock = threading.Lock()
        self.cookie_header = "; ".join(
            f"{c['name']}={c['value']}" for c in sess.get("cookies", []))

    # ---------------- WS plumbing ----------------
    def connect(self):
        self.ws = WS("gamevh.net", "/ws/gameServer", self.cookie_header,
                     timeout=30, origin="https://gamevh.net")
        threading.Thread(target=self._rx_loop, daemon=True).start()
        time.sleep(0.3)

    def _rx_loop(self):
        while not self.stop_flag:
            try:
                op, data = self.ws.recv_frame(timeout=20)
            except (socket.timeout, TimeoutError):
                # WS im lặng >20s không phải chết: gửi PING giữ kết nối rồi tiếp tục
                # (bản cũ break ngay ở đây khiến host/sub tự đóng phiên khi chờ lâu).
                try:
                    self.ws.send(struct.pack("!BB", 1, 45))   # PING (301)
                except Exception:
                    break
                continue
            except Exception:
                break
            if op == 8:
                log(f"[{self.nick}] server close frame")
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
            if not data or len(data) < 2 or data[0] > 127:
                continue
            cid = (data[0] << 8) | data[1]
            rest = data[2:]
            if cid == 301:    # PING -> PONG
                self.ws.send(struct.pack("!BB", 1, 44))
                continue
            if cid == 300:
                continue
            if cid in REQ_CMDS:
                with self.lock:
                    self.pending.setdefault(cid, []).append(rest)
                continue
            try:
                self._handle(cid, rest)
            except Exception as e:
                log(f"[{self.nick}] handle {cid} lỗi: {e}")
        self.session_over = True
        self.gameover_event.set()
        self.started_event.set()

    def send(self, cid, payload=b"", wait=True, timeout=20):
        with self.lock:
            self.pending.setdefault(cid, [])
        self.ws.send(struct.pack("!BB", cid >> 8, cid & 255) + payload)
        if not wait:
            return None
        t0 = time.time()
        while time.time() - t0 < timeout:
            with self.lock:
                q = self.pending.get(cid)
                if q:
                    return q.pop(0)
                if q is not None and len(q) == 0:
                    pass
            time.sleep(0.05)
        return None

    @staticmethod
    def _status(rest):
        if not rest:
            return None
        v = rest[0]
        return v - 256 if v > 127 else v

    # ---------------- handlers ----------------
    def _handle(self, cid, rest):
        if cid == 431:  # BALANCE_CHANGED: flag=-1 (mình) hoặc = slot của mình
            if len(rest) >= 9:
                flag = rest[0] - 256 if rest[0] > 127 else rest[0]
                val = struct.unpack("!q", rest[1:9])[0]
                if flag == -1 or flag == self.my_slot:
                    self.balance = val
            return
        if cid == 417:  # START_MATCH
            self.playing = True
            self.started_event.set()
            self.surrendered = False
            log(f"[{self.nick}] START_MATCH")
            if self.surrender_on_start:
                self._surrender_loop()
            return
        if cid == 418:  # GAMEOVER: count, (sid, grade, amount int64)..., msg
            entries = []
            try:
                cnt = rest[0]
                off = 1
                for _ in range(cnt):
                    sid = rest[off] if rest[off] < 128 else rest[off] - 256
                    grade = rest[off + 1]
                    amt = struct.unpack("!q", rest[off + 2:off + 10])[0]
                    entries.append((sid, grade, amt))
                    off += 10
            except Exception:
                pass
            # Số dư lấy tuyệt đối từ BALANCE_CHANGED (431) — không cộng dồn delta
            # để tránh lệch khi miss/double-count GAMEOVER.
            self.playing = False
            self.games_played += 1
            log(f"[{self.nick}] GAMEOVER entries={entries} balance={self.balance}")
            self.gameover_event.set()
            # Chuẩn bị ván kế: gửi ready sau 3s (host ngồi chờ sub tiếp theo).
            self._ready_in(3.0)
            return
        if cid == 420:  # SET_TURN: sid=-2 là tín hiệu countdown -> ready ngay
            sid = rest[0] - 256 if rest and rest[0] > 127 else (rest[0] if rest else 0)
            if sid == -2:
                log(f"[{self.nick}] countdown — SET_READY ngay")
                self._send_ready()
            return
        # các lệnh khác: bỏ qua

    # ---------------- flow ----------------
    def login(self):
        # token trong session (lấy từ /play/caro lúc tạo guest) dùng cho mọi game
        if self.token is None:
            raise RuntimeError("thiếu token trong session")
        r = self.send(302, write_ascii(self.nick) + write_int(self.token)
                      + write_ascii("5.0.2") + write_ascii("") + write_ascii(GAME_ID)
                      + write_byte(1), timeout=25)
        st = self._status(r)
        if st != 0:
            raise RuntimeError(f"LOGIN weiqi status={st}")
        log(f"[{self.nick}] LOGIN OK")

    def enter_zone(self):
        # thử 3 lần (server hay chậm khi tải nặng)
        r = None
        for attempt in range(3):
            r = self.send(401, write_ascii(ZONE) + write_string("") + write_byte(0),
                          timeout=20)
            if r is not None and self._status(r) == 0:
                break
            log(f"[{self.nick}] ENTER_PLACE lỗi lần {attempt + 1}/3")
            time.sleep(4)
        if r is None or self._status(r) != 0:
            raise RuntimeError(f"ENTER_PLACE {ZONE} thất bại")
        # danh sách phòng (chỉ để log)
        r2 = self.send(412, timeout=20)
        if r2:
            try:
                cnt = r2[1]
                off = 2
                rooms = []
                for _ in range(cnt):
                    rid = r2[off]; off += 1
                    ln = struct.unpack("!H", r2[off:off + 2])[0]; off += 2
                    nm = r2[off:off + ln * 2].decode("utf-16-be", "replace"); off += ln * 2
                    cl, tb = struct.unpack("!HH", r2[off:off + 4]); off += 4
                    off += 2  # max tables
                    rooms.append(f"{nm}({cl}c,{tb}b)")
                log(f"[{self.nick}] rooms: " + ", ".join(rooms))
            except Exception:
                pass

    def enter_room(self):
        r = self.send(402, write_ascii(str(self.room_id)) + write_string("")
                      + write_byte(0), timeout=20)
        if r is None or self._status(r) != 0:
            raise RuntimeError(f"ENTER_CHILD_PLACE room {self.room_id} thất bại")
        log(f"[{self.nick}] vào phòng {self.room_id}")

    def create_table(self):
        amount = bet_amount(self.bet_id)
        payload = write_byte(self.bet_id) + write_byte(2)
        payload += write_ascii("formattedName") + write_string("Bàn Weiqi")
        payload += write_ascii("password") + write_string("")
        r = self.send(405, payload, timeout=20)
        if r is None or self._status(r) != 0:
            raise RuntimeError(f"CREATE_RULE status={self._status(r)}")
        off = 1
        ln = r[off] if r[off] < 128 else r[off] - 256
        off += 1
        self.table_id = r[off:off + ln].decode("latin-1", "replace")
        log(f"[{self.nick}] tạo bàn id={self.table_id} bet={amount}")
        return self.table_id

    def join_table(self):
        r = self.send(402, write_ascii(str(self.join_id)) + write_string("")
                      + write_byte(0), timeout=20)
        if r is None or self._status(r) != 0:
            raise RuntimeError(f"JOIN bàn {self.join_id} status={self._status(r)}")
        self.table_id = self.join_id
        log(f"[{self.nick}] đã vào bàn {self.table_id}")

    def _send_ready(self):
        if self.stop_flag or self.ws is None:
            return
        try:
            self.ws.send(struct.pack("!BB", 434 >> 8, 434 & 255))
            log(f"[{self.nick}] SET_READY đã gửi")
        except Exception:
            pass

    def _ready_in(self, delay=3.0):
        t = threading.Timer(delay, self._send_ready)
        t.daemon = True
        t.start()

    def sit(self):
        self.send(314, write_byte(1), timeout=10)
        # Chờ 3s cho chỗ ngồi ổn định rồi mới SET_READY — gửi ready quá sớm
        # (ngay khi ngồi) hay bị server bỏ qua, phải chờ vòng countdown sau.
        self._ready_in(3.0)
        log(f"[{self.nick}] đã ngồi (ready sau 3s)")

    def _surrender_loop(self):
        def attempt():
            for k in range(4):
                if self.stop_flag or not self.playing:
                    return
                try:
                    self.ws.send(struct.pack("!BB", 534 >> 8, 534 & 255))
                    self.surrendered = True
                    log(f"[{self.nick}] SURRENDER đã gửi (lần {k + 1})")
                except Exception as e:
                    log(f"[{self.nick}] surrender lỗi: {e}")
                time.sleep(5)
        threading.Thread(target=attempt, daemon=True).start()

    def leave(self):
        try:
            self.send(401, b"\x00\x00", timeout=4)
        except Exception:
            pass

    def close(self):
        self.stop_flag = True
        try:
            if self.ws:
                self.ws.close()
        except Exception:
            pass
