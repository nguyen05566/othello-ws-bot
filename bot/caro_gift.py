#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""caro_gift.py — một nick, bàn caro: CREATE_RULE bet -> SET_READY ->
có người vào, START_MATCH -> SURRENDER (534) -> GAMEOVER -> thoát.

Không cần engine (engine=None). Dùng session file từ bridge game8.
Env/args: --session FILE --bet-id (mặc định 10 = 40000 xu) --runtime giây.
"""
import argparse
import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from caro_bot import CaroBot  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", required=True)
    ap.add_argument("--bet-id", type=int, default=10,
                    help="betAmtId: 6=2000, 7=4000, 8=10000, 9=20000, 10=40000, 11=100000")
    ap.add_argument("--runtime", type=int, default=3600, help="giây tối đa")
    ap.add_argument("--ethreads", type=int, default=1)
    a = ap.parse_args()

    bot = CaroBot(session_file=a.session, bet_id=a.bet_id, engine=None)
    bot.surrender_on_start = True
    bot.exit_after_gameover = True

    def _sig(_s, _f):
        bot.stop_flag = True
        try:
            bot.ws.close()
        except Exception:
            pass
        os._exit(0)

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)

    t0 = time.time()

    def _timer():
        while time.time() - t0 < a.runtime and not bot.stop_flag:
            time.sleep(5)
        if not bot.stop_flag:
            log = print
            print(f"[timer] hết runtime {a.runtime}s — thoát", flush=True)
            bot.stop_flag = True
            try:
                bot.ws.close()
            except Exception:
                pass
            os._exit(0)

    import threading
    threading.Thread(target=_timer, daemon=True).start()
    bot.run()
    print(f"[caro_gift] kết thúc sau {int(time.time() - t0)}s", flush=True)


if __name__ == "__main__":
    main()
