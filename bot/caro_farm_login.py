#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""caro_farm_login.py — đăng nhập gamevh (user/pass hoặc session file), farm caro
ở một mức cược tới target, rồi (tuỳ chọn) mở bàn surrender ở mức cao hơn.

Không cần Playwright/requests. Engine mặc định embryo (caro6).

Ví dụ:
  GAMEVH_USER=... GAMEVH_PASS=... python3 -u bot/caro_farm_login.py \
      --bet-id 4 --target 40000 --surrender-bet-id 10

betAmtId caro (server LIST_BET_AMT):
  0=20, 1=40, 2=100, 3=200, 4=400, 5=1000, 6=2000,
  7=4000, 8=10000, 9=20000, 10=40000, 11=100000
"""
import argparse
import json
import os
import re
import signal
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from caro_bot import CaroBot, bet_amount, log  # noqa: E402
from caro_gift_login import UA, login, parse_balance  # noqa: E402

BASE = "https://gamevh.net"


def fetch_page(cookies, url):
    req = urllib.request.Request(url, headers={
        "Cookie": "; ".join(f"{c['name']}={c['value']}" for c in cookies),
        "User-Agent": UA,
    })
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")


def refresh_session(sess):
    """GET /play/caro + /, cập nhật nick/token/balance/cookies. Trả True nếu OK."""
    page = fetch_page(sess["cookies"], BASE + "/play/caro")
    m_nick = re.search(r"currentPlayerNickName\s*=\s*'([^']*)'", page)
    m_tok = re.search(r"var token\s*=\s*(-?\d+)", page)
    if not m_nick or not m_tok:
        return False
    sess["nick"] = m_nick.group(1)
    sess["token"] = int(m_tok.group(1))
    try:
        home = fetch_page(sess["cookies"], BASE + "/")
        bal = parse_balance(home)
        if bal is not None:
            sess["balance"] = bal
    except Exception:
        pass
    return True


def cookie_header(cookies):
    return "; ".join(f"{c['name']}={c['value']}" for c in cookies)


def make_bot(sess, bet_id, engine):
    bot = CaroBot(bet_id=bet_id, engine=engine)
    bot.nick = sess["nick"]
    bot.token = sess["token"]
    bot.game_id = "caro"
    bot.cookie_header = cookie_header(sess["cookies"])
    bot.balance = sess.get("balance")
    return bot


def make_engine(name):
    if name in ("", "none", "None"):
        return None
    import importlib
    mod = importlib.import_module(name)
    return mod.EmbryoEngine()


def run_farm(sess, args, engine):
    bot = make_bot(sess, args.bet_id, engine)
    stop = {"why": None}
    t0 = time.time()

    def _mon():
        while not bot.stop_flag:
            time.sleep(2)
            bal = bot.balance
            if bal is None:
                continue
            if bot.broke:
                stop["why"] = f"hết xu ({bal})"
                bot.stop_flag = True
                return
            if bal < args.bet and not bot.playing:
                stop["why"] = f"balance {bal} < bet {args.bet}"
                bot.stop_flag = True
                return
            if args.runtime and time.time() - t0 >= args.runtime and not bot.playing:
                stop["why"] = f"hết runtime {args.runtime}s (balance {bal})"
                bot.stop_flag = True
                return
            if bal >= args.target and not bot.playing:
                stop["why"] = f"đạt target {bal} >= {args.target}"
                bot.stop_flag = True
                return

    threading.Thread(target=_mon, daemon=True).start()
    try:
        bot.run()
    except Exception as e:
        stop["why"] = stop["why"] or f"lỗi {type(e).__name__}: {e}"
        log(f"[farm] bot lỗi: {type(e).__name__}: {e}")
    try:
        if bot.ws:
            bot.ws.close()
    except Exception:
        pass
    if bot.balance is not None:
        sess["balance"] = bot.balance
    log(f"[farm] dừng: {stop['why']} | balance={bot.balance} games={bot.games_played} "
        f"sau {int(time.time() - t0)}s")
    return stop["why"], bot.balance


def run_surrender(sess, args):
    gift = make_bot(sess, args.surrender_bet_id, None)
    gift.surrender_on_start = True
    gift.exit_after_gameover = True
    amount = bet_amount(args.surrender_bet_id)
    log(f"[gift] mở bàn {amount} xu, đầu hàng ngay khi có người vào")
    try:
        gift.run()
    except Exception as e:
        log(f"[gift] lỗi: {type(e).__name__}: {e}")
    try:
        if gift.ws:
            gift.ws.close()
    except Exception:
        pass
    if gift.balance is not None:
        sess["balance"] = gift.balance
    log(f"[gift] kết thúc balance={gift.balance} games={gift.games_played}")
    return gift.balance


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=os.environ.get("GAMEVH_USER", ""))
    ap.add_argument("--password", default=os.environ.get("GAMEVH_PASS", ""))
    ap.add_argument("--session", default=os.environ.get("GAMEVH_SESSION", ""),
                    help="file session JSON (cookies+nick+token); ưu tiên hơn user/pass")
    ap.add_argument("--bet-id", type=int, default=4, help="mức cược khi farm (4 = 400 xu)")
    ap.add_argument("--target", type=int, default=40000)
    ap.add_argument("--surrender-bet-id", type=int, default=10,
                    help="mức cược bàn surrender sau khi đạt target; -1 = không surrender")
    ap.add_argument("--runtime", type=int, default=0, help="giây tối đa mỗi lần nối (0 = vô hạn)")
    ap.add_argument("--max-restarts", type=int, default=50)
    ap.add_argument("--engine-module", default="embryo_carowe")
    ap.add_argument("--login-only", action="store_true")
    args = ap.parse_args()

    if args.surrender_bet_id < 0:
        surrender_amount = None
    else:
        surrender_amount = bet_amount(args.surrender_bet_id)
        if surrender_amount is None:
            log(f"[err] surrender betAmtId={args.surrender_bet_id} ngoài ladder")
            return 2
    farm_amount = bet_amount(args.bet_id)
    if farm_amount is None:
        log(f"[err] betAmtId={args.bet_id} ngoài ladder")
        return 2

    if args.session and Path(args.session).exists():
        sess = json.loads(Path(args.session).read_text())
        if not sess.get("cookies"):
            log("[err] session thiếu cookies")
            return 2
        if not refresh_session(sess):
            log("[err] session không dùng được")
            return 1
    else:
        if not args.user or not args.password:
            log("[err] thiếu --user/--password hoặc --session")
            return 2
        try:
            nick, token, cookies, balance = login(args.user, args.password)
        except Exception as e:
            log(f"[err] login: {type(e).__name__}: {e}")
            return 1
        sess = {"nick": nick, "token": token, "cookies": cookies, "balance": balance}

    log(f"[farm] nick={sess['nick']} balance={sess.get('balance')} "
        f"bet={farm_amount} target={args.target} surrender_bet={surrender_amount}")
    if args.login_only:
        return 0
    if sess.get("balance") is not None and sess["balance"] < farm_amount:
        log(f"[stop] balance {sess['balance']} < bet {farm_amount}")
        return 3

    engine = make_engine(args.engine_module)
    if args.engine_module not in ("", "none") and engine is None:
        log("[err] không tạo được engine")
        return 2

    for attempt in range(1, args.max_restarts + 1):
        why, bal = run_farm(sess, args, engine)
        if bal is not None and bal >= args.target and why and "target" in why:
            if surrender_amount is not None and bal >= surrender_amount:
                run_surrender(sess, args)
            return 0
        if bal is not None and bal < farm_amount:
            log("[stop] không đủ xu để farm tiếp")
            return 2
        log(f"[farm] lần {attempt}/{args.max_restarts} — nối lại sau 8s ...")
        time.sleep(8)
    log("[stop] quá số lần nối lại")
    return 1


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda _s, _f: os._exit(0))
    signal.signal(signal.SIGINT, lambda _s, _f: os._exit(0))
    raise SystemExit(main())
