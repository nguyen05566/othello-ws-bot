#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""self_loop.py — 1 job tự chạy vòng lặp trên GitHub Actions:

  Lặp lại:
    1. Tạo nick nhận (guest game8 → gamevh 2000 xu).
    2. Tạo các nick surrender (guest) bơm nick nhận tới mức target.
    3. Nick nhận mở bàn lớn (vd 60k), chờ người khác vào bàn.
    4. Khi người khác vào → nick nhận SURRENDER (534) → quay lại bước 1.

Không phụ thuộc nick nào khác. Dùng: python3 bot/self_loop.py --seconds 20400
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
from othello_bot import OthelloBot, log, valid_moves  # noqa: E402
from game8_bridge import guest_session, http_guest_session  # noqa: E402
from caro_bot import write_byte  # noqa: E402

RUN_DIR = Path(os.environ.get("SELF_LOOP_DIR", "/tmp/self_loop"))
stop_event = threading.Event()

CHROME_ARGS = ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu",
              "--disable-extensions", "--mute-audio"]


class GreedyEngine:
    def best_move(self, board, color):
        mv = valid_moves(board, color)
        if not mv:
            return None
        return max(mv, key=lambda p: len(mv[p]))


def wait_for(pred, timeout, step=1.0):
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


def start_host(sess_path, bet_id, room_id=None):
    bot = OthelloBot(user=None, password=None, bet_amt_id=bet_id,
                     edax_path=None, session_file=str(sess_path))
    bot.room_id = room_id
    bot.engine = GreedyEngine()
    threading.Thread(target=bot.run, daemon=True).start()
    if not wait_for(lambda: bot.table_id is not None or bot.session_over, 60):
        return None
    return bot


def stop_host(bot):
    try:
        if bot.ws and not bot.playing:
            bot.send("ENTER_PLACE", write_byte(0) + write_byte(0), timeout=4)
            time.sleep(1)
    except Exception:
        pass
    bot.stop_flag = True
    try:
        bot.ws.close()
    except Exception:
        pass


def run_sub_round(sub, table_id, bet_id, room_id=None):
    tmp = RUN_DIR / f"sub_{sub['nick']}.json"
    save_sess(tmp, sub)
    S = OthelloBot(user=None, password=None, bet_amt_id=bet_id,
                   session_file=str(tmp), join_id=table_id, edax_path=None)
    S.room_id = room_id
    S.idle = True
    S.one_shot = True
    S.close_after_game = True
    threading.Thread(target=S.run, daemon=True).start()
    if not wait_for(lambda: S.table_id is not None or S.session_over, 90, 0.5):
        log(f"[sub] {sub['nick']} không join được bàn {table_id}")
        S.stop_flag = True
        try:
            S.ws.close()
        except Exception:
            pass
        return False
    time.sleep(1)
    for _ in range(3):
        try:
            S.sit()
            break
        except Exception:
            time.sleep(2)
    ok = wait_for(lambda: S.games_played > 0 or S.stop_flag or S.session_over, 180)
    S.stop_flag = True
    try:
        S.ws.close()
    except Exception:
        pass
    log(f"[sub] {sub['nick']} games={S.games_played} surrendered={S.surrendered} bal={S.balance}")
    return ok and S.games_played > 0


# ---------------------------------------------------------------- 1 chu kỳ
def run_cycle(a, cycle, get_guest, deadline, room=None, wid=0):
    room = a.room if room is None else room
    log(f"[loop w{wid}] ===== chu kỳ {cycle} (room {room}) =====")
    rec = get_guest()
    if not rec:
        return
    rec_path = RUN_DIR / f"receiver_w{wid}_{cycle}.json"
    save_sess(rec_path, rec)
    host = start_host(rec_path, a.bet_grow, room)
    if not host:
        log("[loop] không mở được bàn gom")
        return
    log(f"[loop] nick nhận {rec['nick']} bàn={host.table_id} "
        f"bal={host.balance} → bơm {a.target}")
    while (not stop_event.is_set() and time.time() < deadline
           and (host.balance or 0) < a.target and not host.session_over):
        sub = get_guest()
        if not sub:
            continue
        prev = host.balance
        ok = run_sub_round(sub, host.table_id, a.bet_grow, room)
        if not ok:
            # sub join lỗi (ENTER_PLACE/GET_TABLE timeout) — thử lại CÙNG nick
            # (vẫn còn 2000 xu, không tốn signup)
            log(f"[loop] sub {sub['nick']} lỗi — thử lại cùng nick")
            time.sleep(3)
            ok = run_sub_round(sub, host.table_id, a.bet_grow, room)
        wait_for(lambda: host.balance != prev, 40)
        log(f"[loop] nick nhận bal={host.balance}")
    bal = host.balance or 0
    stop_host(host)
    if bal < a.target:
        log(f"[loop] chưa đủ {a.target} ({bal}) — bỏ nick")
        return

    # nick nhận đủ target: mở bàn lớn, chờ người khác vào → surrender.
    # Không ai vào thì LEAVE sạch rồi mở lại bàn (giữ nguyên nick nhận).
    cur = bal
    tries = 0
    while (cur >= a.target and not stop_event.is_set()
           and time.time() < deadline and tries < 20):
        tries += 1
        log(f"[loop] đủ {cur} → mở bàn {a.bet_cash} chờ người vào (lần {tries}) ...")
        R = start_host(rec_path, a.bet_cash, room)
        if not R:
            log("[loop] không mở được bàn lớn")
            time.sleep(20)
            continue
        R.idle = True  # surrender khi ván bắt đầu
        joined = wait_for(lambda: R.playing or R.games_played > 0,
                          a.wait_join, 2.0)
        if joined:
            log("[loop] có người vào bàn → surrender")
            wait_for(lambda: R.games_played > 0 or R.stop_flag, 120)
        else:
            log(f"[loop] {a.wait_join}s không ai vào bàn {a.bet_cash}")
        log(f"[loop] kết thúc bàn: bal={R.balance} games={R.games_played}")
        if R.balance is not None:
            cur = R.balance
        played = R.games_played
        stop_host(R)
        if played > 0:
            break
        time.sleep(10)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=20400)
    ap.add_argument("--target", type=int, default=60000)
    ap.add_argument("--bet-grow", type=int, default=5)     # 1500
    ap.add_argument("--bet-cash", type=int, default=10)    # 60000
    ap.add_argument("--wait-join", type=int, default=900,
                    help="giây chờ người khác vào bàn lớn")
    ap.add_argument("--max-cycles", type=int, default=999)
    ap.add_argument("--room", type=int, default=7,
                    help="room othello: 0=Casoria, 1=Iceland, 2=Hawaii, 7=Bremen")
    ap.add_argument("--recycle", type=int, default=40,
                    help="khởi động lại browser sau mỗi N nick guest (chống crash/leak)")
    ap.add_argument("--workers", type=int, default=1,
                    help="số worker (nick nhận) chạy song song trong 1 job")
    a = ap.parse_args()
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + a.seconds
    log(f"[loop] bắt đầu {a.seconds}s | target={a.target} grow_bet={a.bet_grow} "
        f"cash_bet={a.bet_cash} room={a.room} workers={a.workers} recycle={a.recycle}")

    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        # Browser chỉ khởi động lười khi HTTP thất bại (HTTP là đường chính:
        # nhanh ~5s, không dính Cloudflare của trang game).
        box = {"browser": None, "n": 0}
        fails = {"n": 0}
        pace = {"last": 0.0}
        guest_lock = threading.Lock()

        def ensure_browser():
            if box["browser"] is None:
                box["browser"] = p.chromium.launch(headless=True, args=CHROME_ARGS)
                box["n"] = 0
            return box["browser"]

        def relaunch():
            try:
                if box["browser"]:
                    box["browser"].close()
            except Exception:
                pass
            box["browser"] = p.chromium.launch(headless=True, args=CHROME_ARGS)
            box["n"] = 0

        def get_guest():
            # Giãn nhịp + tạo guest dùng chung toàn job (an toàn đa luồng):
            # pace 2-5s/lần và HTTP creation được khoá tuần tự để không dồn dập
            # cùng 1 IP. Browser chỉ là dự phòng khi workers==1 (Playwright
            # sync API không dùng đa luồng được).
            sess = None
            with guest_lock:
                if pace["last"]:
                    wait = 2 + random.random() * 3 - (time.time() - pace["last"])
                    if wait > 0:
                        time.sleep(wait)
                sess = http_guest_session()
                pace["last"] = time.time()
            if sess is not None:
                fails["n"] = 0
                return sess
            fails["n"] += 1
            if a.workers > 1:
                delay = min(30 * fails["n"], 180)
                log(f"[loop] guest HTTP lỗi ({fails['n']} lần) — nghỉ {delay}s rồi thử lại")
                time.sleep(delay)
                return None
            log("[loop] guest HTTP lỗi — chuyển sang browser")
            ensure_browser()
            if box["n"] >= a.recycle:
                relaunch()
                log(f"[loop] đã khởi động lại browser sau {a.recycle} nick")
            box["n"] += 1
            sess = guest_session(box["browser"])
            if sess is None:
                # thử lại 2 lần trong browser cũ (nghỉ ngắn) trước khi relaunch.
                for k in range(2):
                    log(f"[loop] guest lỗi — thử lại trong browser cũ "
                        f"({k + 1}/2) sau 15s")
                    time.sleep(15)
                    sess = guest_session(box["browser"])
                    if sess is not None:
                        break
                if sess is None:
                    relaunch()
                    delay = min(30 * fails["n"], 180)
                    log(f"[loop] không tạo được guest ({fails['n']} lần liên tiếp) "
                        f"— browser mới, nghỉ {delay}s")
                    time.sleep(delay)
            if sess is not None:
                fails["n"] = 0
            pace["last"] = time.time()
            return sess

        ROOMS = [1, 2, 7]

        def worker_loop(wid, room):
            cyc = 0
            while not stop_event.is_set() and time.time() < deadline and cyc < a.max_cycles:
                cyc += 1
                try:
                    run_cycle(a, cyc, get_guest, deadline, room, wid)
                except Exception as e:
                    log(f"[loop] worker {wid} chu kỳ {cyc} lỗi: {type(e).__name__}: {e}")
                    time.sleep(5)

        if a.workers <= 1:
            worker_loop(0, a.room)
        else:
            threads = []
            # Chia phòng bắt đầu từ phòng của job (a.room) để nhiều job dàn đều
            # 3 phòng vắng (1/2/7), tránh bão hoà 1 phòng (40/40 bàn).
            base = ROOMS.index(a.room) if a.room in ROOMS else 0
            for wid in range(a.workers):
                room = ROOMS[(base + wid) % len(ROOMS)]
                t = threading.Thread(target=worker_loop, args=(wid, room), daemon=True)
                t.start()
                threads.append(t)
                log(f"[loop] worker {wid} phòng {room} — bắt đầu")
            for t in threads:
                t.join()
        try:
            if box["browser"]:
                box["browser"].close()
        except Exception:
            pass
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
