#!/usr/bin/env python3
"""probe_tables.py — vào room othello rồi thử lệnh list bàn (412/411) raw, dump hex.
Retry vì LOGIN đôi khi timeout; mỗi lần bridge lại nick mới."""
import os
import struct
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import othello_bot
from othello_bot import OthelloBot, log
import gamevh_ws

_orig_recv = gamevh_ws.WS.recv_frame


def loud_recv(self, timeout=15):
    f = _orig_recv(self, timeout)
    if f:
        cid = (f[0] << 8) | f[1] if len(f) >= 2 else -1
        name = gamevh_ws.NAME_BY_ID.get(cid, "?")
        print(f"[FRAME] cmd={cid}({name}) len={len(f)} hex={f.hex()}", flush=True)
    return f


gamevh_ws.WS.recv_frame = loud_recv


class FakeEngine:
    def __init__(self, *a, **k):
        pass

    def start(self):
        pass

    def stop(self):
        pass

    def best_move(self, *a, **k):
        return None


othello_bot.EdaxEngine = FakeEngine


def attempt(session_file):
    try:
        bot = OthelloBot(user="game8", password="", bet_amt_id=0, time_ms=500,
                         edax_path="/dev/null", session_file=str(session_file))
        bot.http_login()
        bot.ws_connect()
        bot.pending = {}
        bot.rx_thread = threading.Thread(target=bot.rx_loop, daemon=True)
        bot.rx_thread.start()
        bot.send("LOGIN", othello_bot.write_ascii(bot.nick)
                 + othello_bot.write_int(bot.token)
                 + othello_bot.write_ascii("5.0.2")
                 + othello_bot.write_ascii("")
                 + othello_bot.write_ascii("othello")
                 + othello_bot.write_byte(1), timeout=25)
        log("[probe] LOGIN OK")
        bot.enter_zone()
        print(f"room_id={bot.room_id} tables_seen_in_zone", flush=True)

        def try_raw(label, frame):
            print(f"=== {label}: {frame.hex()}", flush=True)
            try:
                bot.ws.send(frame)
            except Exception as e:
                print(f"send err: {e}", flush=True)
            time.sleep(5)

        rid = bot.room_id
        try_raw("412+roomId", struct.pack("!H", 412) + bytes([rid]))
        try_raw("412+empty", struct.pack("!H", 412) + bytes([0]))
        try_raw("411+roomId", struct.pack("!H", 411) + bytes([rid]))
        try:
            bot.ws.close()
        except Exception:
            pass
        return True
    except Exception as e:
        print(f"[attempt] lỗi: {type(e).__name__}: {e}", flush=True)
        return False


def main():
    session = Path(sys.argv[1])
    for i in range(1, 6):
        print(f"########## attempt {i} (session={session})", flush=True)
        if not session.exists():
            print("thiếu session file", flush=True)
            return
        if attempt(session):
            print("PROBE_DONE_OK", flush=True)
            return
        time.sleep(5)
    print("PROBE_DONE_FAIL", flush=True)


if __name__ == "__main__":
    main()
