#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""checkers_gift.py — 1 nick, 1 bàn checkers: tạo bàn -> ngồi -> SURRENDER sau idle_delay.

Dùng session file từ bridge game8 (run_othello_game8.py --session ... chỉ để bridge lấy session,
nhưng bot checkers dùng trực tiếp session đó qua checkers_bot.py --session).
Thực tế luồng gift dùng checkers_gift_loop.py (bridge + checkers_bot --idle trong cùng tiến trình runner).
File này giữ lại để chạy thủ công 1 bàn với session có sẵn.
"""
import argparse
import os
import signal
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from checkers_bot import CheckersBot  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", required=True, help="session JSON từ bridge game8")
    ap.add_argument("--bet", type=int, default=4, help="betAmtId checkers (4 = 1000 xu)")
    ap.add_argument("--idle-delay", type=float, default=3.0, help="giây chờ trước surrender")
    ap.add_argument("--runtime", type=int, default=300, help="giây tối đa")
    a = ap.parse_args()

    bot = CheckersBot(user="game8", password="", bet_amt_id=a.bet,
                      session_file=a.session, engine=None)
    bot.idle = True
    bot.idle_delay = a.idle_delay

    def _sig(_s, _f):
        bot.stop_flag = True
        try:
            bot.ws.close()
        except Exception:
            pass
        os._exit(0)

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)

    def _timer():
        t0 = time.time()
        while time.time() - t0 < a.runtime and not bot.stop_flag:
            time.sleep(5)
        if not bot.stop_flag:
            print(f"[timer] hết runtime {a.runtime}s — thoát", flush=True)
            bot.stop_flag = True
            try:
                bot.ws.close()
            except Exception:
                pass
            os._exit(0)

    threading.Thread(target=_timer, daemon=True).start()
    bot.run()
    print(f"[checkers_gift] kết thúc sau {bot.games_played} ván", flush=True)


if __name__ == "__main__":
    main()
