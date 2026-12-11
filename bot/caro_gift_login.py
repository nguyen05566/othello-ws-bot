#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""caro_gift_login.py — đăng nhập gamevh bằng user/pass (stdlib), tạo 1 bàn caro
ở betAmtId chỉ định, và SURRENDER ngay khi ván bắt đầu.

Không cần Playwright/requests. Dùng cho GitHub Actions hoặc máy chỉ có Python.

Ví dụ:
  GAMEVH_USER=... GAMEVH_PASS=... python3 -u bot/caro_gift_login.py \
      --bet-id 10 --runtime 900

betAmtId caro (server LIST_BET_AMT):
  0=20, 1=40, 2=100, 3=200, 4=400, 5=1000, 6=2000,
  7=4000, 8=10000, 9=20000, 10=40000, 11=100000

Muốn chỉ kiểm tra login/số dư, thêm --login-only.
"""
import argparse
import http.cookiejar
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
from gamevh_access import install_dns_patch  # noqa: E402

UA = ("Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Mobile Safari/537.36")
BASE = "https://gamevh.net"


def parse_balance(html):
    for pat in (
        r'<div class="amount">\s*<label[^>]*></label>\s*([0-9][0-9,\.]*)',
        r"class=['\"]chipBalance['\"][^>]*>.*?([0-9][0-9,\.]*)",
        r"id=['\"]chipBalance['\"][^>]*>.*?([0-9][0-9,\.]*)",
        r"currentPlayerChipBalance\s*=\s*(-?\d+)",
    ):
        m = re.search(pat, html, re.S)
        if m:
            return int(re.sub(r"[^0-9-]", "", m.group(1)))
    return None


def login(user, password):
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    op.addheaders = [("User-Agent", UA), ("Accept-Language", "vi-VN,vi;q=0.9")]

    op.open(BASE + "/login.jsp", timeout=30).read()
    data = urllib.parse.urlencode({
        "redirect": "/",
        "USER_NAME": user,
        "PASSWORD": password,
        "AUTO_LOGIN": "true",
        "LOGIN": "Đăng nhập",
    }).encode()
    req = urllib.request.Request(BASE + "/login.jsp", data=data, headers={
        "User-Agent": UA,
        "Referer": BASE + "/login.jsp",
        "Origin": BASE,
        "Content-Type": "application/x-www-form-urlencoded",
    })
    html = op.open(req, timeout=30).read().decode("utf-8", "replace")
    if "USER_NAME" in html:
        m = re.search(r'addActionMessage\("error_message","([^"]+)"', html)
        raise RuntimeError(m.group(1) if m else "login thất bại (còn form)")

    home = op.open(BASE + "/", timeout=30).read().decode("utf-8", "replace")
    balance = parse_balance(home)

    page = op.open(BASE + "/play/caro", timeout=30).read().decode("utf-8", "replace")
    m_nick = re.search(r"currentPlayerNickName\s*=\s*'([^']*)'", page)
    m_tok = re.search(r"var token\s*=\s*(-?\d+)", page)
    if not m_nick or not m_tok:
        raise RuntimeError("không lấy được nick/token từ /play/caro")
    nick, token = m_nick.group(1), int(m_tok.group(1))

    cookies = []
    for c in cj:
        cookies.append({
            "name": c.name,
            "value": c.value,
            "domain": c.domain or ".gamevh.net",
            "path": c.path or "/",
        })
    return nick, token, cookies, balance


def save_session(path, nick, cookies):
    data = {"nick": nick, "saved_at": time.time(), "cookies": cookies,
            "cookies_dict": {c["name"]: c["value"] for c in cookies}}
    Path(path).write_text(json.dumps(data, indent=1))
    log(f"[session] đã lưu {path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=os.environ.get("GAMEVH_USER", ""))
    ap.add_argument("--password", default=os.environ.get("GAMEVH_PASS", ""))
    ap.add_argument("--bet-id", type=int, default=10)
    ap.add_argument("--runtime", type=int, default=900, help="giây tối đa")
    ap.add_argument("--session-out", default="")
    ap.add_argument("--login-only", action="store_true")
    a = ap.parse_args()

    if not a.user or not a.password:
        log("[err] thiếu --user/--password hoặc GAMEVH_USER/GAMEVH_PASS")
        return 2
    amount = bet_amount(a.bet_id)
    if amount is None:
        log(f"[err] betAmtId={a.bet_id} ngoài ladder")
        return 2

    try:
        install_dns_patch()
    except Exception as e:
        log(f"[dns] bỏ qua patch: {e}")

    try:
        nick, token, cookies, balance = login(a.user, a.password)
    except Exception as e:
        log(f"[err] login: {type(e).__name__}: {e}")
        return 1

    log(f"[login] nick={nick} balance={balance} bet={amount} (id{a.bet_id})")
    if a.session_out:
        save_session(a.session_out, nick, cookies)

    if a.login_only:
        return 0
    if balance is not None and balance < amount:
        log(f"[stop] balance {balance} < bet {amount} — không tạo bàn")
        return 3

    bot = CaroBot(bet_id=a.bet_id, engine=None)
    bot.nick = nick
    bot.token = token
    bot.game_id = "caro"
    bot.balance = balance
    bot.cookie_header = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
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
            time.sleep(1)
        if not bot.stop_flag:
            log(f"[timer] hết {a.runtime}s — thoát")
            bot.stop_flag = True
            try:
                bot.ws.close()
            except Exception:
                pass
            os._exit(0)

    threading.Thread(target=_timer, daemon=True).start()
    try:
        bot.run()
    except Exception as e:
        log(f"[err] bot: {type(e).__name__}: {e}")
        return 1
    log(f"[done] kết thúc sau {int(time.time() - t0)}s, balance={bot.balance}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
