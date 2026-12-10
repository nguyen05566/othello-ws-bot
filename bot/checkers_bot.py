#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""checkers_bot.py — bot Checkers (American 8x8) cho gamevh.net, engine Cake.

Flow (giống othello_bot):
  HTTP login -> GET /play/checkers (token, nick) -> WS wss://gamevh.net/ws/gameServer
  LOGIN(302) -> ENTER_PLACE(401) "Lobby.checkers" -> LIST_ZONE_ROOM(412)
  -> ENTER_CHILD_PLACE(402) room -> CREATE_RULE(405, betAmtId)
  -> GET_TABLE_DATA_EX(433) -> SET_CLIENT_MODE(314,1)
  -> START_MATCH(417) -> SET_TURN(420) -> Cake tính nước -> PLAY(502, byte from, byte to)
  -> MOVE(529) / GAMEOVER(418)

Board data từ server: mỗi byte = 2 ô (nibble cao trước), 32 ô tối.
  value: 0=trống, 1=white man, 2=white king, 3=black man, 4=black king
  (từ checkers_game.js Board.setup: color = value>2?'b':'w', type=((value-1)%2)+1)

PLAY payload: writeByte(from_sid) + writeByte(to_sid)  [từ checkers_game.js moveRequested]
MOVE payload: readByte() source + readByte() target   [cùng file, registerHandler]

Dùng:
  python3 checkers_bot.py --bet 3            # 500 xu, tài khoản GAMEVH_USER/GAMEVH_PASS
  python3 checkers_bot.py --bet 5 --recreate # 2500 xu, tạo bàn mới sau mỗi ván
  python3 checkers_bot.py --join 51          # vào bàn có sẵn
"""
import argparse
import json
import os
import random
import re
import signal
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gamevh_access import install_dns_patch, login, make_session  # noqa: E402
import gamevh_ws  # noqa: E402
from gamevh_ws import WS, out_msg, write_ascii, write_byte, write_int, write_short, write_string  # noqa: E402

gamevh_ws.CMD.update({
    "PONG": 300, "START_MATCH": 417, "GAMEOVER": 418, "SET_TURN": 420,
    "SET_PLAYER_STATUS": 421, "SET_PLAYER_POINT": 422, "TABLE_IN_ROOM_CHANGED": 415,
    "SLOT_IN_TABLE_CHANGED": 416, "GET_TABLE_DATA_EX": 433, "SET_CLIENT_MODE": 314,
    "PLAYER_ENTERED": 406, "PLAYER_EXITED": 407, "PLAY": 502, "MOVE": 529,
    "SURRENDER": 534, "RETREAT": 535, "ASK_DRAW": 536,
    "BALANCE_CHANGED": 431, "OWNER_CHANGED": 432, "CLIENT_MODE_CHANGED": 345,
    "LIST_ZONE_ROOM": 412, "HINT": 530, "SET_REMAIN_TURN": 531,
})
gamevh_ws.NAME_BY_ID = {v: k for k, v in gamevh_ws.CMD.items()}
NAME_BY_ID = gamevh_ws.NAME_BY_ID


def log(*a):
    print(time.strftime("[%H:%M:%S]"), *a, flush=True)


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


def decode_board(data, hc, vc):
    """Board data GameVH checkers: mỗi byte 2 ô (nibble cao trước).
    Trả list[32] giá trị (0..4). hc = half-count (4), vc = 8."""
    cells = [0] * 32
    pos = 0
    for byte in data:
        if pos >= 32:
            break
        cells[pos] = (byte >> 4) & 15
        pos += 1
        if pos >= 32:
            break
        cells[pos] = byte & 15
        pos += 1
    return cells


class CheckersBot:
    def __init__(self, user, password, bet_amt_id=3, session_file=None,
                 join_id=None, engine=None, room_id=None):
        self.user = user
        self.password = password
        self.bet_amt_id = bet_amt_id
        self.session_file = session_file
        self.join_id = str(join_id) if join_id else None
        self.engine = engine
        self.room_id = room_id
        self.my_slot = -1
        self.my_color = None  # 'w' / 'b'
        self.turn_slot = None
        self.playing = False
        self.board = [0] * 32
        self.table_id = None
        self.balance = None
        self.stop_flag = False
        self.session_over = False
        self.games_played = 0
        self.recreate_after_game = False
        self.game_end_event = threading.Event()
        self.turn_event = threading.Event()
        self.ws = None
        self.pending = {}
        self.lock = threading.Lock()
        self.owner_name = None
        self.idle = False          # True: đầu hàng ngay khi START_MATCH (không dùng engine)
        self.surrendered = False
        self.join_log = None       # file log chủ bàn để bám bàn mới nhất (host mode)
        self.idle_delay = 3.0      # giây chờ trước khi surrender/nhận
        self.min_entrance = 0      # join-log: chỉ vào bàn có entrance >= mức này (0 = mọi bàn)
        self._seen_tables = set()  # các bàn đã vào thành công (giữ qua reconnect)
        self.threshold = 0         # idle gift: đủ ngưỡng thì nâng bet tạo bàn lớn cho main
        self.main_user = ""        # tên main nhận xu lớn (chỉ để log)

    # ----- HTTP login -----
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
            if not self.user or not self.password:
                raise RuntimeError("thiếu GAMEVH_USER/GAMEVH_PASS (không có session file)")
            s, _ = login(self.user, self.password,
                         os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                      "gamevh_session.json"))
        page = s.get("https://gamevh.net/play/checkers", timeout=30).text
        m_tok = re.search(r"var token\s*=\s*(-?\d+)", page)
        m_nick = re.search(r"currentPlayerNickName\s*=\s*'([^']*)'", page)
        if not m_tok:
            raise RuntimeError("không lấy được token từ /play/checkers (login fail?)")
        self.token = int(m_tok.group(1))
        self.nick = m_nick.group(1) if m_nick else self.user
        self.game_id = "checkers"
        cookies = s.cookies.get_dict()
        self.cookie_header = "; ".join(f"{k}={v}" for k, v in cookies.items())
        log(f"[http] login OK nick={self.nick} token={self.token}")
        # Ghi đè session file bằng cookie mới: JSESSIONID có thể xoay sau login,
        # nếu không lưu lại thì nick sẽ "mất tích" ở lần chạy sau.
        if self.session_file:
            try:
                data = {"nick": self.nick, "saved_at": time.time(),
                        "cookies": [{"name": c.name, "value": c.value,
                                     "domain": c.domain, "path": c.path}
                                    for c in s.cookies],
                        "cookies_dict": cookies}
                os.makedirs(os.path.dirname(os.path.abspath(self.session_file)), exist_ok=True)
                with open(self.session_file, "w") as f:
                    json.dump(data, f, indent=1)
                log(f"[http] đã lưu session {self.session_file}")
            except Exception as e:
                log(f"[http] lưu session lỗi: {e}")

    def ws_connect(self):
        self.ws = WS("gamevh.net", "/ws/gameServer", self.cookie_header)
        log("[ws] connected")

    def send(self, command, payload=b"", wait_cmd=None, timeout=8.0):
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

    # ----- RX loop -----
    def rx_loop(self):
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
                try:
                    self.ws.send(out_msg("PING"))
                except Exception:
                    break
                continue
            except Exception:
                break
            if op == 8:
                log("[ws] server close frame")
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
            if not data:
                continue
            cmd, rest = self._decode_cmd(data)
            if cmd == "PING":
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
                try:
                    status = r.byte()
                except Exception:
                    continue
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

    # ----- Broadcast handlers -----
    def handle_broadcast(self, cmd, payload):
        r = Reader(payload)
        if cmd == "START_MATCH":
            n = r.byte()
            for _ in range(n):
                r.byte()
                r.int()
            hc = r.byte()
            vc = r.byte()
            dl = r.short()
            data = r.raw(dl)
            turn = r.byte()
            self.board = decode_board(data, hc, vc)
            self.playing = True
            self.surrendered = False
            log(f"[match] START hc={hc} vc={vc} turnByte={turn} mySlot={self.my_slot} myColor={self.my_color}")
            self.turn_event.set()
            if self.idle:
                # gift mode: chờ idle_delay rồi đầu hàng ngay (không đợi tới lượt)
                def _surrender():
                    time.sleep(self.idle_delay)
                    if self.playing and not self.surrendered:
                        self.surrendered = True
                        try:
                            self.ws.send(out_msg("SURRENDER"))
                            log("[surrender] đã gửi đầu hàng (idle mode)")
                        except Exception as e:
                            log(f"[surrender] gửi lỗi: {e}")
                threading.Thread(target=_surrender, daemon=True).start()
        elif cmd == "SET_TURN":
            slot_id = r.byte()
            turn_timeout = r.short()
            if slot_id == -2:
                log(f"[turn] countdown ({turn_timeout}s)")
                return
            self.turn_slot = slot_id
            log(f"[turn] slot={slot_id} timeout={turn_timeout}s mine={slot_id == self.my_slot}")
            self.turn_event.set()
        elif cmd == "MOVE":
            src = r.byte()
            dst = r.byte()
            log(f"[move] {src} -> {dst}")
            self._apply_move(src, dst)
        elif cmd == "GAMEOVER":
            count = r.byte()
            for _ in range(count):
                sid = r.byte()
                grade = r.byte()
                earn = r.long()
                if sid == self.my_slot:
                    gname = "HÒA" if grade == 10 else ("THẮNG" if grade in (11, 1) or grade > 4 else "THUA")
                    log(f"[gameover] bạn {gname} (grade={grade}) earn={earn}")
            try:
                result = r.string()
            except Exception:
                result = ""
            self.games_played += 1
            self.playing = False
            self.turn_event.set()
            self.game_end_event.set()
            log(f"[gameover] {result!r}")
        elif cmd == "BALANCE_CHANGED":
            sid = r.byte()
            chip = r.long()
            star = r.long()
            if sid == 255 or sid == self.my_slot:
                self.balance = chip
                log(f"[balance] {chip} xu (sid={sid})")
        elif cmd == "SLOT_IN_TABLE_CHANGED":
            name = r.string()
            sid = r.byte()
            chip = r.long()
            log(f"[slot] slot={sid} {name!r} chip={chip}")
        elif cmd == "ALERT":
            log(f"[alert] {r.string()!r}")
        else:
            log(f"[rx] broadcast {cmd} len={len(payload)} hex={payload.hex()[:120]}")

    def _apply_move(self, src, dst):
        """Áp dụng 1 bước MOVE (src->dst) lên board nội bộ theo tọa độ.
        Server gửi từng bước nhảy riêng lẻ khi ăn nhiều quân
        (vd đối thủ: 25->16, 16->9, 9->0 là 3 MOVE riêng).
        Mỗi bước: di chuyển quân, nếu nhảy 2 hàng thì xóa quân ở ô giữa."""
        try:
            from cake_engine import gv_to_rc, rc_to_gv
            if not (0 <= src < 32 and 0 <= dst < 32):
                return
            moving = self.board[src]
            if moving == 0:
                log(f"[move] cảnh báo: ô {src} trống trước MOVE {src}->{dst} — board lệch, resync bằng GET_TABLE_DATA_EX")
                try:
                    self.fetch_table()
                except Exception:
                    pass
                return
            rs, cs = gv_to_rc(src)
            rd, cd = gv_to_rc(dst)
            self.board[src] = 0
            # Nước ăn: nhảy 2 hàng -> xóa quân ở ô trung điểm
            if abs(rd - rs) == 2:
                mid = rc_to_gv((rs + rd) // 2, (cs + cd) // 2)
                self.board[mid] = 0
            # Phong vua
            if moving == 1 and rd == 7:
                moving = 2
            elif moving == 3 and rd == 0:
                moving = 4
            self.board[dst] = moving
        except Exception as e:
            log(f"[move] apply lỗi: {e}")

    # ----- Vào bàn -----
    def enter_zone(self):
        st, r, msg = self.send("ENTER_PLACE",
                               write_ascii("Lobby.checkers") + write_string("") + write_byte(0),
                               timeout=15)
        log("[place] Lobby.checkers OK")
        st, r, msg = self.send("LIST_ZONE_ROOM")
        rooms = []
        count = r.byte()
        for _ in range(count):
            rid = r.byte()
            name = r.string()
            clients = r.short()
            tables = r.short()
            max_t = r.short()
            rooms.append((rid, name, clients, tables, max_t))
            log(f"[room] id={rid} {name!r} clients={clients} tables={tables}/{max_t}")
        if not rooms:
            raise RuntimeError("không có room nào")
        if self.room_id is not None:
            rid = self.room_id
            rname = next((x[1] for x in rooms if x[0] == rid), "?")
        else:
            rid, rname, _, _, _ = max(rooms, key=lambda x: (x[3] < x[4], x[2]))
        st, r, msg = self.send("ENTER_CHILD_PLACE",
                               write_ascii(str(rid)) + write_string("") + write_byte(0))
        self.room_id = rid
        log(f"[place] room {rid} {rname!r} OK")

    # BET ladder checkers: id -> xu
    BET_LADDER = {0: 50, 1: 100, 2: 250, 3: 500, 4: 1000, 5: 2500, 6: 5000,
                  7: 10000, 8: 25000, 9: 50000, 10: 100000, 11: 250000}

    def create_table(self):
        # Nâng bet nếu đủ ngưỡng trữ: tạo bàn lớn nhất <= balance (cho main vào nhận)
        if self.threshold and self.balance is not None and self.balance >= self.threshold:
            best = max([k for k, v in self.BET_LADDER.items() if v <= self.balance],
                       default=self.bet_amt_id)
            if best != self.bet_amt_id:
                log(f"[table] đủ ngưỡng {self.balance} >= {self.threshold} — nâng bet {self.bet_amt_id} -> {best} ({self.BET_LADDER[best]} xu) cho {self.main_user or 'main'}")
                self.bet_amt_id = best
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
        st, r, msg = self.send("GET_TABLE_DATA_EX", write_ascii(""))
        if r is None:
            raise RuntimeError(f"GET_TABLE_DATA_EX lỗi: {msg}")
        # Parse an toàn: lỗi ở bất kỳ đoạn nào cũng không crash bot.
        # Frame checkers có thể có thêm field so với othello (vd 19 bytes cuối).
        players = []
        args = {}
        my_slot = self.my_slot
        playing = self.playing
        try:
            states = r.byte()
            for _ in range(states):
                r.byte(); r.ascii(); r.byte()
                cmds = r.byte()
                for _ in range(cmds):
                    r.byte(); r.ascii(); r.string(); r.byte(); r.byte()
            r.byte()  # beginStateId
            my_slot = r.byte()
            playing = r.byte() == 1
            count = r.byte()
            for _ in range(count):
                sid = r.byte(); pid = r.long(); name = r.string()
                r.short(); r.ascii(); r.byte()
                chip = r.long(); r.long(); r.long(); r.byte()
                owner = r.byte() == 1
                if sid == my_slot:
                    self.balance = chip
                players.append((sid, pid, name, chip, owner))
            r.byte(); r.short(); r.short(); r.byte()
            mp = r.byte()
            for _ in range(mp):
                r.byte(); r.int()
            hc = r.byte(); vc = r.byte(); dl = r.short()
            data = r.raw(dl)
            # Bỏ qua phần còn lại (turn/autoStart/currency/args + 19 bytes cuối):
            # frame thực tế có thể khác mẫu vài bytes ở đoạn này, bot không cần args.
            if dl > 0:
                self.board = decode_board(data, hc, vc)
        except Exception as e:
            log(f"[table] parse GET_TABLE_DATA_EX lỗi ({e}) tại off={r.off} — dùng dữ liệu đã có, hex={r.buf[r.off:r.off+60].hex()}")
        self.players = players
        if my_slot is not None and my_slot >= 0:
            self.my_slot = my_slot
            self.my_color = 'w' if my_slot == 0 else 'b'
        self.playing = playing
        log(f"[table] mySlot={self.my_slot} color={self.my_color} playing={playing} args={args}")
        for sid, pid, name, chip, owner in players:
            log(f"[table] slot={sid} {name!r} chip={chip} owner={owner}")
        if self.owner_name and self.join_id and players:
            import unicodedata
            def norm(x):
                return unicodedata.normalize("NFC", (x or "").strip())
            owner = next((p for p in players if p[4]), None)
            if not owner or norm(owner[2]) != norm(self.owner_name):
                got = owner[2] if owner else "?"
                raise RuntimeError(f"bàn {self.join_id} KHÔNG phải chủ '{self.owner_name}' (thực tế: {got!r}) — không ngồi")
        return args

    def sit(self):
        st, r, msg = self.send("SET_CLIENT_MODE", write_byte(1))
        log("[mode] ngồi chơi (MODE_PLAY)")

    def join_table(self):
        st, r, msg = self.send("ENTER_CHILD_PLACE",
                               write_ascii(self.join_id) + write_string("") + write_byte(0),
                               timeout=15)
        if r is None:
            raise RuntimeError(f"join bàn {self.join_id} lỗi: {msg}")
        self.table_id = self.join_id
        log(f"[join] vào bàn {self.join_id}")

    # ----- Vòng chơi -----
    def play_loop(self):
        from cake_engine import legal_moves, path_to_sids
        while not self.stop_flag:
            self.turn_event.wait(timeout=30)
            if self.stop_flag:
                return
            self.turn_event.clear()
            if self.game_end_event.is_set() or self.session_over:
                return
            if not self.playing:
                continue
            if self.idle:
                # Đã đầu hàng ở START_MATCH handler; chờ GAMEOVER
                continue
            if self.my_slot < 0 or self.turn_slot != self.my_slot:
                continue
            # Tới lượt mình
            color = self.my_color
            moves = legal_moves(list(self.board), color)
            if not moves:
                log("[bot] không có nước hợp lệ — chờ server xử lý")
                time.sleep(0.6)
                continue
            chosen = None
            if self.engine is not None:
                mv = self.engine.best_move(list(self.board), color, white_in_bottom=(self.my_slot == 0))
                if mv:
                    # validate với luật
                    for path in moves:
                        sids = path_to_sids(path)
                        if sids[0] == mv[0] and sids[-1] == mv[1]:
                            chosen = (mv[0], mv[1])
                            break
                    if not chosen:
                        log(f"[bot] Cake trả {mv} không khớp luật — dùng fallback")
            if not chosen:
                # fallback: nước đầu tiên (ưu tiên ăn dài nhất)
                best = max(moves, key=len)
                sids = path_to_sids(best)
                chosen = (sids[0], sids[-1])
            src, dst = chosen
            st, rr, emsg = self.send("PLAY", write_byte(src) + write_byte(dst), timeout=6.0)
            if emsg:
                log(f"[bot] PLAY {src}->{dst} LỖI: {emsg}")
            else:
                log(f"[bot] PLAY {src}->{dst} OK")

    def run_once(self):
        self.session_over = False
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
        if self.join_log:
            # Host mode: bám bàn mới nhất từ log guest, vào nhận xu
            import re as _re
            import glob as _glob
            _dbg_t = time.time()
            while not self.stop_flag:
                txt = ""
                # join_log có thể là 1 file hoặc pattern glob (vd /tmp/checkers_gift_*.log)
                paths = _glob.glob(self.join_log) if any(ch in self.join_log for ch in "*?[") else [self.join_log]
                for _p in paths:
                    try:
                        txt += open(_p, errors="ignore").read() + "\n"
                    except OSError:
                        pass
                pairs = _re.findall(r"tạo bàn id=(\d+)(?: entrance=(\d+))?", txt)
                ids = [p[0] for p in pairs
                       if int(p[1] or 0) >= self.min_entrance]
                if not ids:
                    if time.time() - _dbg_t > 15:
                        log(f"[gift-host] chờ bàn... files={paths} txtlen={len(txt)}")
                        _dbg_t = time.time()
                    time.sleep(2)
                    continue
                # Bỏ qua các bàn đã xử lý (tránh vào lại bàn cũ đã kết thúc)
                _fresh = [x for x in ids if x not in self._seen_tables]
                if not _fresh:
                    time.sleep(2)
                    continue
                self.join_id = _fresh[-1]
                log(f"[gift-host] vào bàn id={self.join_id} (từ {self.join_log})")
                self.game_end_event.clear()
                try:
                    self.join_table()
                    # Host chờ idle_delay giây rồi mới ngồi (set ready) — như yêu cầu
                    log(f"[gift-host] chờ {self.idle_delay}s rồi ngồi...")
                    time.sleep(self.idle_delay)
                    self.sit()
                    self.fetch_table()
                    self._seen_tables.add(self.join_id)
                    # chờ GAMEOVER (guest surrender) tối đa 120s
                    self.game_end_event.wait(timeout=120)
                    log(f"[gift-host] ván xong balance={self.balance}")
                except Exception as e:
                    log(f"[gift-host] lỗi vào bàn {self.join_id}: {e}")
                try:
                    self.ws.close()
                except Exception:
                    pass
                time.sleep(3)
                # reconnect cho bàn tiếp theo
                self.ws_connect()
                self.pending = {}
                self.rx_thread = threading.Thread(target=self.rx_loop, daemon=True)
                self.rx_thread.start()
                self.send("LOGIN", write_ascii(self.nick) + write_int(self.token)
                          + write_ascii("5.0.2") + write_ascii("") + write_ascii(self.game_id)
                          + write_byte(1), timeout=10)
                self.enter_zone()
            return
        if self.join_id:
            self.join_table()
        else:
            try:
                self.create_table()
            except TimeoutError:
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
            for _ in range(backoff):
                if self.stop_flag:
                    return
                time.sleep(1)
            backoff = min(backoff + 5, 60)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bet", type=int, default=3, help="betAmtId checkers (3 = 500 xu)")
    ap.add_argument("--user", default=None)
    ap.add_argument("--password", default=None)
    ap.add_argument("--session", default=None, help="file cookies JSON")
    ap.add_argument("--join", default=None, help="vào bàn có sẵn theo place id")
    ap.add_argument("--recreate", action="store_true", help="tạo bàn mới sau mỗi ván")
    ap.add_argument("--room", type=int, default=None, help="room id (0=Hawaii... theo LIST_ZONE_ROOM)")
    ap.add_argument("--depth", type=int, default=15, help="độ sâu search Cake")
    ap.add_argument("--time", type=int, default=2000, help="ms tối đa mỗi nước")
    ap.add_argument("--cake", default=None, help="đường dẫn binary cake (mặc định cake-engine/cake)")
    ap.add_argument("--owner-name", default="", help="tên chủ bàn phải khớp trước khi ngồi")
    ap.add_argument("--idle", action="store_true",
                    help="không dùng engine: đầu hàng ngay khi START_MATCH (gift mode)")
    ap.add_argument("--join-log", default=None,
                    help="host mode: bám bàn mới nhất từ log guest (vd /tmp/checkers_gift.log)")
    ap.add_argument("--idle-delay", type=float, default=3.0,
                    help="giây chờ trước khi surrender ở idle mode")
    ap.add_argument("--min-entrance", type=int, default=0,
                    help="join-log: chỉ vào bàn có entrance >= mức này (vd 25000 cho main javjp607)")
    a = ap.parse_args()

    user = a.user or os.environ.get("GAMEVH_USER", "")
    pwd = a.password or os.environ.get("GAMEVH_PASS", "")

    engine = None
    try:
        from cake_engine import CakeEngine
        engine = CakeEngine(binary=a.cake, depth=a.depth, time_ms=a.time)
        if engine.ok:
            log(f"[cake] binary: {engine.binary}")
        else:
            log("[cake] KHÔNG tìm thấy binary — dùng luật fallback (nước đầu tiên)")
            engine = None
    except Exception as e:
        log(f"[cake] lỗi load engine: {e} — dùng fallback")

    bot = CheckersBot(user, pwd, a.bet, session_file=a.session,
                      join_id=a.join, engine=engine, room_id=a.room)
    bot.recreate_after_game = a.recreate
    bot.idle = a.idle
    bot.idle_delay = a.idle_delay
    bot.join_log = a.join_log
    bot.min_entrance = a.min_entrance
    if a.owner_name:
        bot.owner_name = a.owner_name

    def _sig(_s, _f):
        bot.stop_flag = True
        try:
            bot.ws.close()
        except Exception:
            pass
        os._exit(0)
    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    try:
        signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    except Exception:
        pass
    bot.run()


if __name__ == "__main__":
    main()
