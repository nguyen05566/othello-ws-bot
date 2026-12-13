#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""game8_bridge.py — tạo session gamevh từ game8 GUEST (không cần đăng ký).

  browser context sạch (không cookie) → game8.io/chess-online → Play now
  → bắt frame JWT (cmd 60236) → WS vh9.me/ws/gameServer
  → CREATE_LOGIN_TOKEN (326) → token_login.jsp → JSESSIONID
  → nick/token/balance trên gamevh.net.

Kết quả: dict(nick, token, cookies, balance) dùng được cho OthelloBot/CaroBot.
"""
import asyncio
import json
import random
import re
import threading
import time
import urllib.parse
import urllib.request
import http.cookiejar

GAME8_URL = "https://game8.io/game/chess-online"
VH_WS = "wss://vh9.me/ws/gameServer"
VH_BASE = "https://vh9.me"
UA = ("Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Mobile Safari/537.36")
# Xoay fingerprint mỗi context để đỡ bị nhận diện hàng loạt.
UAS = [
    UA,
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.1 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36",
]
VIEWPORTS = [(1280, 900), (1366, 768), (1440, 900), (1536, 864)]


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------------------------------------------------------------- frame JWT
def capture_frame(browser, user_agent=None):
    """Context sạch (UA/viewport xoay) → bắt frame LOGIN_GAME8_SIGNATURE.

    Frame là lệnh dạng CHUỖI: byte đầu 0xEB (-21) + "LOGIN_GAME8_SIGNATURE" +
    id + JWT signature + name + photo + locale + provider + ver + cookie +
    gameId + mode + invitationSender + yanGuestId.
    WebSocket do IFRAME revision.game8.io tạo → phải hook cả `ctx.on("page")`
    (bắt page mở sau) và page.on("websocket") của từng page.
    """
    holder = {}
    ua = user_agent or random.choice(UAS)
    vw, vh = random.choice(VIEWPORTS)
    ctx = browser.new_context(viewport={"width": vw, "height": vh}, user_agent=ua)

    def hook_page(pg):
        def on_ws(ws):
            def on_sent(data):
                try:
                    if (isinstance(data, (bytes, bytearray)) and len(data) > 100
                            and data[0] == 0xEB and "f" not in holder):
                        holder["f"] = bytes(data)
                        log(f"[guest] đã bắt frame LOGIN_GAME8_SIGNATURE ({len(data)}B)")
                except Exception:
                    pass

            ws.on("framesent", on_sent)

        pg.on("websocket", on_ws)

    ctx.on("page", hook_page)
    try:
        pg = ctx.new_page()
        hook_page(pg)
        # chặn quảng cáo cho nhẹ trang, tránh overlay che nút
        ctx.route("**/*", lambda route: route.abort() if any(
            d in route.request.url for d in (
                "googlesyndication", "doubleclick", "googleads", "adservice",
                "googletagmanager", "adsystem", "criteo", "pubmatic")) else route.continue_())
        pg.goto(GAME8_URL, wait_until="domcontentloaded", timeout=60000)
        pg.wait_for_timeout(3000)
        pg.evaluate("""() => { const b=document.getElementById('g8plugin__splash-button'); if(b) b.click(); }""")
        pg.wait_for_timeout(800)
        pg.evaluate("""() => { const bs=[...document.querySelectorAll('button')].filter(x=>/^\\s*Play now\\s*$/i.test(x.textContent||'')); bs.forEach(x=>x.click()); return bs.length; }""")
        t0 = time.time()
        while time.time() - t0 < 40 and "f" not in holder:
            pg.wait_for_timeout(400)
        return holder.get("f")
    finally:
        try:
            ctx.close()
        except Exception:
            pass


# ---------------------------------------------------------------- bridge
def _parse_nick(frame):
    runs, cur = [], b""
    for b in frame:
        if 32 <= b < 127:
            cur += bytes([b])
        else:
            if len(cur) >= 5:
                runs.append(cur.decode("ascii", "replace"))
            cur = b""
    if len(cur) >= 5:
        runs.append(cur.decode("ascii", "replace"))
    for r in runs:
        if "." in r and not r.startswith("http") and "gamevh" not in r and "LOGIN" not in r:
            return r
    return None


def bridge_to_web(frame_bytes):
    """JWT game8 → (nick, loginToken) qua vh9.me. WS giữ sống 90s ở thread nền."""
    res = {"nick": None, "token": None}

    async def do():
        import websockets
        async with websockets.connect(VH_WS, max_size=2 ** 23, open_timeout=15) as ws:
            await ws.send(frame_bytes)
            t0, last_ping = time.time(), 0
            while time.time() - t0 < 8:
                try:
                    m = await asyncio.wait_for(ws.recv(), timeout=1.0)
                except asyncio.TimeoutError:
                    continue
                if not isinstance(m, (bytes, bytearray)) or len(m) < 2:
                    continue
                cmd = (m[0] << 8) | m[1]
                if cmd == 301:
                    await ws.send(bytes([0x01, 0x2C]))
                    continue
                if time.time() - last_ping > 15:
                    await ws.send(bytes([0x01, 0x2D]))
                    last_ping = time.time()
                if cmd == 60236:
                    res["nick"] = _parse_nick(m)
                    break
            await ws.send(bytes([0x01, 0x46]))  # CREATE_LOGIN_TOKEN
            t0, last_ping = time.time(), 0
            while time.time() - t0 < 6 and not res["token"]:
                try:
                    m = await asyncio.wait_for(ws.recv(), timeout=1.0)
                except asyncio.TimeoutError:
                    continue
                if not isinstance(m, (bytes, bytearray)) or len(m) < 2:
                    continue
                if (m[0] << 8) | m[1] == 301:
                    await ws.send(bytes([0x01, 0x2C]))
                    continue
                if time.time() - last_ping > 15:
                    await ws.send(bytes([0x01, 0x2D]))
                    last_ping = time.time()
                if len(m) > 4 and (m[0] << 8) | m[1] == 326:
                    res["token"] = m[4:4 + m[3]].decode()
            # giữ WS sống để token_login phía trên còn hiệu lực
            t0, last_ping = time.time(), 0
            while time.time() - t0 < 90:
                try:
                    m = await asyncio.wait_for(ws.recv(), timeout=2.0)
                except Exception:
                    continue
                if not isinstance(m, (bytes, bytearray)) or len(m) < 2:
                    continue
                if (m[0] << 8) | m[1] == 301:
                    await ws.send(bytes([0x01, 0x2C]))
                if time.time() - last_ping > 15:
                    await ws.send(bytes([0x01, 0x2D]))
                    last_ping = time.time()

    def _run():
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(do())
        except Exception as e:
            log(f"[bridge] lỗi WS: {e}")
        finally:
            loop.close()

    threading.Thread(target=_run, daemon=True).start()
    t0 = time.time()
    while time.time() - t0 < 15 and not res["token"]:
        time.sleep(0.2)
    return res["nick"], res["token"]


# ---------------------------------------------------------------- login form
def token_login(nick, token):
    """token_login.jsp → cookies gamevh (JSESSIONID mirror sang .gamevh.net)."""
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    op.addheaders = [("User-Agent", UA), ("Accept-Language", "vi-VN,vi;q=0.9")]
    url = (f"{VH_BASE}/token_login.jsp?nick=" + urllib.parse.quote(nick)
           + "&token=" + urllib.parse.quote(token) + "&rd=/p/caro")
    try:
        op.open(url, timeout=30).read()
    except Exception as e:
        log(f"[bridge] token_login lỗi: {e}")
    cookies = [{"name": c.name, "value": c.value,
                "domain": c.domain or ".gamevh.net", "path": c.path or "/"} for c in cj]
    jsid = next((c for c in cookies if c["name"] == "JSESSIONID"), None)
    if jsid and not any(c["name"] == "JSESSIONID" and "gamevh" in (c["domain"] or "")
                       for c in cookies):
        m = dict(jsid)
        m["domain"] = ".gamevh.net"
        cookies.append(m)
    return cookies


def _get(url, cookies):
    req = urllib.request.Request(url, headers={
        "Cookie": "; ".join(f"{c['name']}={c['value']}" for c in cookies),
        "User-Agent": UA})
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")


def _parse_balance(html):
    for pat in (
        r'<div class="amount">\s*<label[^>]*></label>\s*([0-9][0-9,\.]*)',
        r"currentPlayerChipBalance\s*=\s*(-?\d+)",
    ):
        m = re.search(pat, html, re.S)
        if m:
            return int(re.sub(r"[^0-9-]", "", m.group(1)))
    return None


def guest_session(browser):
    """Tạo 1 nick guest game8 → session gamevh 2000 xu. Trả dict hoặc None."""
    t0 = time.time()
    frame = capture_frame(browser)
    if not frame:
        log("[guest] không bắt được JWT")
        return None
    nick, token = bridge_to_web(frame)
    if not token:
        log("[guest] bridge không có loginToken")
        return None
    cookies = token_login(nick, token)
    if not any(c["name"] == "JSESSIONID" for c in cookies):
        log("[guest] không có JSESSIONID")
        return None
    try:
        home = _get("https://gamevh.net/", cookies)
        bal = _parse_balance(home)
        page = _get("https://gamevh.net/play/caro", cookies)
        m_nick = re.search(r"currentPlayerNickName\s*=\s*'([^']*)'", page)
        m_tok = re.search(r"var token\s*=\s*(-?\d+)", page)
    except Exception as e:
        log(f"[guest] fetch page lỗi: {e}")
        return None
    sess = {
        "nick": m_nick.group(1) if m_nick else nick,
        "token": int(m_tok.group(1)) if m_tok else None,
        "balance": bal,
        "cookies": cookies,
        "saved_at": time.time(),
    }
    log(f"[guest] OK nick={sess['nick']} bal={bal} ({int(time.time() - t0)}s)")
    return sess
