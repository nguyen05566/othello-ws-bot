#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""self_loop_weiqi.py — như self_loop (othello) nhưng ở zone Cờ vây (Lobby.weiqi):

  1. Nick nhận (guest HTTP) mở bàn 2000 (bet id5) ở phòng Busan/Hangzhou.
  2. Các nick surrender (guest HTTP) vào bàn và SURRENDER ngay -> nick nhận +1920.
  3. Đủ target (mặc định 200000) -> mở bàn 200k (bet id11), chờ người khác vào
     -> SURRENDER -> lặp lại chu kỳ.

--workers N: N nick nhận chạy song song trong 1 job (dùng chung bộ tạo guest
có giãn nhịp). Phòng luân phiên Busan(2)/Hangzhou(3) — trừ Honshu(0).
"""
import argparse
import json
import os
import random
import signal
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from weiqi_bot import WeiqiBot, bet_amount, log  # noqa: E402
from game8_bridge import http_guest_session  # noqa: E402

RUN_DIR = Path(os.environ.get("SELF_LOOP_DIR", "/tmp/self_loop_weiqi"))
ROOMS = [2, 3]   # Busan, Hangzhou — trừ Honshu (0)
stop_event = threading.Event()
guest_lock = threading.Lock()
pace = {"last": 0.0}
fails = {"n": 0}


def wait_for(pred, timeout, step=0.5):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if stop_event.is_set():
            return False
        if pred():
            return True
        time.sleep(step)
    return False


def save_sess(path, sess):
    sess["saved_at"] = time.time()
    Path(path).write_text(json.dumps(sess, indent=1))


def get_guest():
    """Tạo guest HTTP thuần (không browser), giãn nhịp dùng chung toàn job."""
    sess = None
    with guest_lock:
        if pace["last"]:
            w = 2 + random.random() * 3 - (time.time() - pace["last"])
            if w > 0:
                time.sleep(w)
        sess = http_guest_session()
        pace["last"] = time.time()
    if sess is None:
        fails["n"] += 1
        delay = min(30 * fails["n"], 180)
        log(f"[loop] guest HTTP lỗi ({fails['n']} lần) — nghỉ {delay}s")
        time.sleep(delay)
    else:
        fails["n"] = 0
    return sess


def sub_round(sess, room, place_id):
    bot = WeiqiBot(sess, bet_id=5, room_id=room, join_id=place_id)
    bot.surrender_on_start = True
    try:
        bot.connect()
        bot.login()
        bot.enter_zone()
        bot.enter_room()
        bot.join_table()
        bot.sit()
        wait_for(lambda: bot.games_played > 0 or bot.session_over, 180)
    except Exception as e:
        log(f"[sub] {sess['nick']} lỗi: {type(e).__name__}: {e}")
    played = bot.games_played > 0
    log(f"[sub] {sess['nick']} games={bot.games_played} surrendered={bot.surrendered} bal={bot.balance}")
    bot.close()
    return played


def run_cycle(a, cycle, deadline, room, wid):
    log(f"[loop w{wid}] ===== chu kỳ {cycle} (room {room}) =====")
    rec = get_guest()
    if not rec:
        return
    rec_path = RUN_DIR / f"receiver_w{wid}_{cycle}.json"
    save_sess(rec_path, rec)
    host = WeiqiBot(rec, bet_id=a.bet_grow, room_id=room)
    try:
        host.connect()
        host.login()
        host.enter_zone()
        host.enter_room()
        place_id = host.create_table()
        host.sit()
    except Exception as e:
        log(f"[loop w{wid}] không mở được bàn gom: {type(e).__name__}: {e}")
        host.close()
        return
    log(f"[loop w{wid}] nick nhận {rec['nick']} bàn={place_id} bal={host.balance} -> bơm {a.target}")

    host_stall = 0
    while (not stop_event.is_set() and time.time() < deadline
           and (host.balance or 0) < a.target and not host.session_over):
        sub = get_guest()
        if not sub:
            continue
        prev_games = host.games_played
        ok = sub_round(sub, room, place_id)
        if not ok:
            log(f"[loop w{wid}] sub {sub['nick']} lỗi — thử lại cùng nick")
            time.sleep(3)
            ok = sub_round(sub, room, place_id)
        progressed = wait_for(lambda: host.games_played > prev_games, 30)
        if not progressed:
            host_stall += 1
            log(f"[loop w{wid}] host chưa có ván mới (stall {host_stall}/3)")
            if host_stall >= 3:
                log(f"[loop w{wid}] host kẹt — đóng chu kỳ, tạo host mới")
                break
        else:
            host_stall = 0
        log(f"[loop w{wid}] nick nhận bal={host.balance}")

    bal = host.balance or 0
    host.leave()
    host.close()
    if bal < a.target:
        log(f"[loop w{wid}] chưa đủ {a.target} ({bal}) — bỏ nick")
        return

    # Đủ target: mở bàn lớn, chờ người khác vào -> đầu hàng -> chu kỳ mới.
    rec2 = dict(rec)
    rec2["balance"] = bal
    cur = bal
    tries = 0
    while (cur >= a.target and not stop_event.is_set()
           and time.time() < deadline and tries < 20):
        tries += 1
        log(f"[loop w{wid}] đủ {cur} -> mở bàn bet id{a.bet_cash} chờ người vào (lần {tries}) ...")
        R = WeiqiBot(rec2, bet_id=a.bet_cash, room_id=room)
        R.surrender_on_start = True
        played = False
        try:
            R.connect()
            R.login()
            R.enter_zone()
            R.enter_room()
            R.create_table()
            R.sit()
            joined = wait_for(lambda: R.started_event.is_set() or R.session_over,
                              a.wait_join, 1.0)
            if joined and R.started_event.is_set():
                log(f"[loop w{wid}] có người vào bàn -> surrender")
                played = wait_for(lambda: R.games_played > 0 or R.session_over, 120)
            else:
                log(f"[loop w{wid}] {a.wait_join}s không ai vào bàn lớn")
        except Exception as e:
            log(f"[loop w{wid}] bàn lớn lỗi: {type(e).__name__}: {e}")
        if R.balance is not None:
            cur = R.balance
        log(f"[loop w{wid}] kết thúc bàn lớn: bal={R.balance} games={R.games_played}")
        R.leave()
        R.close()
        if played:
            break
        time.sleep(10)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=20400)
    ap.add_argument("--target", type=int, default=200000)
    ap.add_argument("--bet-grow", type=int, default=5, help="bet id bàn gom (5=2000)")
    ap.add_argument("--bet-cash", type=int, default=11, help="bet id bàn lớn (10=80000, 11=200000)")
    ap.add_argument("--wait-join", type=int, default=900)
    ap.add_argument("--max-cycles", type=int, default=999)
    ap.add_argument("--workers", type=int, default=5,
                    help="số nick nhận song song trong 1 job")
    ap.add_argument("--room", type=int, default=2,
                    help="(tương thích workflow) weiqi luôn dùng phòng Busan/Hangzhou")
    a = ap.parse_args()
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + a.seconds
    log(f"[loop] WEIQI bắt đầu {a.seconds}s | target={a.target} grow_id={a.bet_grow} "
        f"({bet_amount(a.bet_grow)} xu) cash_id={a.bet_cash} ({bet_amount(a.bet_cash)} xu) "
        f"workers={a.workers} rooms={ROOMS}")

    def worker_loop(wid, room):
        cyc = 0
        while not stop_event.is_set() and time.time() < deadline and cyc < a.max_cycles:
            cyc += 1
            try:
                run_cycle(a, cyc, deadline, room, wid)
            except Exception as e:
                log(f"[loop] worker {wid} chu kỳ {cyc} lỗi: {type(e).__name__}: {e}")
                time.sleep(5)

    threads = []
    for wid in range(max(1, a.workers)):
        room = ROOMS[wid % len(ROOMS)]
        t = threading.Thread(target=worker_loop, args=(wid, room), daemon=True)
        t.start()
        threads.append(t)
        log(f"[loop] worker {wid} phòng {room} — bắt đầu")
    for t in threads:
        t.join()
    log("[loop] hết giờ")
    return 0


def _sig(_s, _f):
    stop_event.set()
    time.sleep(2)
    os._exit(0)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    raise SystemExit(main())
