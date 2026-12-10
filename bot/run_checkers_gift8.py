#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run_checkers_gift8.py — bridge game8 lấy session, rồi chạy checkers_bot --idle.

Tách từ run_othello_game8.py: giữ nguyên khâu bridge (Playwright game8 -> JWT -> JSESSIONID),
thay bot othello bằng checkers_bot ở chế độ idle (tạo bàn + surrender).
"""
import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

# Tái dùng hàm bridge/session của run_othello_game8
import run_othello_game8 as R  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bet", type=int, default=4, help="betAmtId checkers (4 = 1000 xu)")
    ap.add_argument("--profile", default=None)
    ap.add_argument("--session", default=None)
    ap.add_argument("--runtime", type=float, default=0)
    ap.add_argument("--idle-delay", type=float, default=3.0)
    ap.add_argument("--threshold", type=int, default=0,
                    help="ngưỡng xu: đủ thì tạo bàn lớn cho main (0 = tắt, chỉ bàn nhỏ)")
    ap.add_argument("--main-user", default="javjp607",
                    help="tên main nhận xu lớn (để main bám bàn)")
    a = ap.parse_args()

    if a.profile:
        R.PROFILE = os.path.abspath(os.path.expanduser(a.profile))
    os.makedirs(R.PROFILE, exist_ok=True)
    if a.session:
        R.SESSION_FILE = Path(os.path.abspath(os.path.expanduser(a.session)))

    # Guest phải bridge game8: đảm bảo KHÔNG có GAMEVH_USER trong env
    os.environ.pop("GAMEVH_USER", None)
    os.environ.pop("GAMEVH_PASS", None)

    R.build_session()

    from checkers_bot import CheckersBot
    bot = CheckersBot(user="game8", password="", bet_amt_id=a.bet,
                      session_file=str(R.SESSION_FILE), engine=None)
    bot.idle = True
    bot.idle_delay = a.idle_delay
    # Tái sử dụng nick: sau mỗi ván tự tạo bàn mới trên cùng session
    # tới khi hết xu (CREATE_RULE lỗi) hoặc hết runtime.
    bot.recreate_after_game = True
    bot.threshold = a.threshold
    bot.main_user = a.main_user

    import signal as _signal

    def _sig(_s, _f):
        bot.stop_flag = True
        try:
            bot.ws.close()
        except Exception:
            pass
        os._exit(0)

    _signal.signal(_signal.SIGTERM, _sig)
    _signal.signal(_signal.SIGINT, _sig)

    if a.runtime:
        import threading
        threading.Timer(a.runtime, lambda: os._exit(0)).start()

    bot.run_once()


if __name__ == "__main__":
    main()
