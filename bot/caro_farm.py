#!/usr/bin/env python3
"""caro_farm.py — chạy caro_bot trên 1 session slot tới target rồi thoát.

Exit codes (fleet dùng):
  0 = đạt target (chuyển xu)
  2 = hết xu (< bet) — đổi nick
  3 = kẹt (không có đối thủ / hết runtime) nhưng còn xu — giữ nick, farm tiếp
  1 = lỗi session/WS thật — đổi nick
"""
import argparse
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from caro_bot import CaroBot, BET_LADDER, log  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", required=True)
    ap.add_argument("--bet-id", type=int, default=4, help="4 = 400xu (0:20,1:40,2:100,3:200,4:400,5:1000,6:2000)")
    ap.add_argument("--target", type=int, default=6000)
    ap.add_argument("--stop-below", type=int, default=0,
                    help="thoát ngay nếu balance < mức này (2)")
    ap.add_argument("--no-opp", type=int, default=180,
                    help="giây không có ván mới -> exit 3")
    ap.add_argument("--runtime", type=int, default=0, help="giây tối đa (0 = không giới hạn)")
    ap.add_argument("--engine-module", default="embryo_carowe")
    args = ap.parse_args()

    bet = BET_LADDER[args.bet_id]
    log(f"[farm] session={args.session} bet={bet} target={args.target} no_opp={args.no_opp}")

    import importlib
    mod = importlib.import_module(args.engine_module)
    engine = mod.EmbryoEngine()

    bot = CaroBot(session_file=args.session, bet_id=args.bet_id, engine=engine)
    bot.http_login()
    log(f"[farm] nick={bot.nick} balance={bot.balance}")

    t_start = time.time()

    if args.no_opp:
        def _watch():
            t0 = time.time()
            while not bot.session_over:
                time.sleep(3)
                if bot.playing:
                    t0 = time.time()
                    continue
                bal = bot.balance if bot.balance is not None else 0
                if time.time() - t0 > args.no_opp:
                    if args.stop_below and bal < args.stop_below:
                        log(f"[no-opp] không có ván >{args.no_opp}s, xu {bal} < {args.stop_below} — exit 2")
                        os._exit(2)
                    log(f"[no-opp] không có ván >{args.no_opp}s (xu {bal}) — exit 3")
                    os._exit(3)
        threading.Thread(target=_watch, daemon=True).start()

    def _mon():
        while not bot.session_over:
            time.sleep(3)
            if getattr(bot, "broke", False):
                log("[target] het xu (status 17) — exit 2")
                os._exit(2)
            bal = bot.balance
            if bal is None:
                continue
            if bal < bet:
                log(f"[target] {bal} < cược {bet} — dừng (exit 2)")
                os._exit(2)
            if bal >= args.target and not bot.playing:
                log(f"[target] {bal} >= {args.target} — dừng caro")
                os._exit(0)
            if args.runtime and time.time() - t_start > args.runtime and not bot.playing:
                log(f"[target] het gio {args.runtime}s (xu {bal}) — dung, giu xu (exit 3)")
                os._exit(3)
            if args.stop_below and bal < args.stop_below and not bot.playing:
                log(f"[target] {bal} < {args.stop_below} — dừng")
                os._exit(2)
    threading.Thread(target=_mon, daemon=True).start()

    try:
        bot.run()
    except Exception as e:
        log(f"[farm] loi: {type(e).__name__}: {e}")
        os._exit(1)
    if getattr(bot, "broke", False):
        log("[farm] WS đóng sau status 17 — hết xu (exit 2)")
        os._exit(2)
    bal = bot.balance
    if bal is not None and bal < bet:
        log(f"[farm] WS đóng, {bal} < cược {bet} — hết xu (exit 2)")
        os._exit(2)
    log("[farm] WS đóng — giữ xu, coi như kẹt (exit 3)")
    os._exit(3)


if __name__ == "__main__":
    main()
