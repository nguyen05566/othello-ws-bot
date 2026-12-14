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
import struct
import threading
import time
import urllib.parse
import urllib.request
import http.cookiejar

GAME8_URL = "https://game8.io/game/chess-online"
# vh9.me là endpoint cấp session có 2000 xu (để tạo được bàn cược).
# chess.vh9.me cũng cấp được token nhưng session có số dư 0 (CREATE_RULE
# bị status 17) nên không dùng cho bot.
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


def bridge_to_web(frame_bytes, proxy=None):
    """JWT game8 → (nick, loginToken) qua vh9.me. WS giữ sống 90s ở thread nền."""
    res = {"nick": None, "token": None}

    async def do():
        import websockets
        kw = {"max_size": 2 ** 23, "open_timeout": 15}
        if proxy:
            kw["proxy"] = proxy
        async with websockets.connect(VH_WS, **kw) as ws:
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
    while time.time() - t0 < 30 and not res["token"]:
        time.sleep(0.2)
    return res["nick"], res["token"]


# ---------------------------------------------------------------- login form
def token_login(nick, token, proxy=None):
    """token_login.jsp → cookies gamevh (JSESSIONID mirror sang .gamevh.net)."""
    import requests
    url = (f"{VH_BASE}/token_login.jsp?nick=" + urllib.parse.quote(nick)
           + "&token=" + urllib.parse.quote(token) + "&rd=/p/caro")
    headers = {"User-Agent": UA, "Accept-Language": "vi-VN,vi;q=0.9"}
    proxies = {"http": proxy, "https": proxy} if proxy else None
    jar = []
    try:
        s = requests.Session()
        s.get(url, headers=headers, proxies=proxies, timeout=30)
        jar = list(s.cookies)
    except Exception as e:
        log(f"[bridge] token_login lỗi: {e}")
        return []
    cookies = [{"name": c.name, "value": c.value,
                "domain": c.domain or ".gamevh.net", "path": c.path or "/"} for c in jar]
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


# ---------------------------------------------------------------- HTTP thuần
GAME_KEY = "8cc00e9eb544473aa15e022b37894df5"   # chess-online
API_DOMAIN = "https://game8.io/api"
PROVIDER_CODE = "GAME8_CHESS"
FRAME_GAME_ID = "chess"


def _api_post(path, headers_extra, cookie_header="", body=b"", proxy=None):
    import requests
    headers = {"User-Agent": UA, "Origin": "https://game8.io",
               "Referer": GAME8_URL,
               "Accept": "application/json, text/plain, */*",
               "Accept-Language": "en-US,en;q=0.9", **headers_extra}
    if cookie_header:
        headers["Cookie"] = cookie_header
    proxies = {"http": proxy, "https": proxy} if proxy else None
    r = requests.post(API_DOMAIN + path, data=body, headers=headers,
                      proxies=proxies, timeout=30)
    r.raise_for_status()
    return r.json()


# ---------------------------------------------------------- proxy pool (free)
# Chỉ dùng cho tạo guest ẨN DANH (không cookie/token thật) để phân tán IP,
# tránh bị game8 giới hạn theo IP. KHÔNG gửi cookie tài khoản thật qua proxy lạ.
_PROXY_SOURCES = [
    ("http://", "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt"),
    ("socks5://", "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks5.txt"),
    ("http://", "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/http/data.txt"),
    ("socks5://", "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/socks5/data.txt"),
]
_proxy_pool = []            # list[(proxy_url, latency_s)]
_proxy_pool_at = 0.0
_proxy_lock = threading.Lock()


def _proxy_candidates(n_per_source=40):
    out, seen = [], set()
    for scheme, url in _PROXY_SOURCES:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=20) as r:
                lines = [l.strip() for l in r.read().decode("utf-8", "replace").splitlines() if l.strip()]
        except Exception:
            continue
        for line in lines[:n_per_source]:
            px = line if line.startswith(("http://", "socks5://", "socks4://")) else scheme + line
            if px not in seen:
                seen.add(px)
                out.append(px)
    return out


def _check_proxy(px):
    """Kiểm tra proxy tới được API game8 (GET sdk/game) trong vài giây."""
    import requests
    t0 = time.time()
    try:
        r = requests.get(f"{API_DOMAIN}/sdk/game/{GAME_KEY}",
                         headers={"User-Agent": UA, "Origin": "https://game8.io",
                                  "Referer": GAME8_URL},
                         proxies={"http": px, "https": px}, timeout=9)
        if r.status_code == 200:
            return (px, round(time.time() - t0, 2))
    except Exception:
        pass
    return None


def _ensure_pool(min_size=5, ttl=1800):
    global _proxy_pool_at
    with _proxy_lock:
        if len(_proxy_pool) >= min_size and time.time() - _proxy_pool_at < ttl:
            return list(_proxy_pool)
        cands = _proxy_candidates(40)[:80]
        if not cands:
            return list(_proxy_pool)
        import concurrent.futures as cf
        good = []
        with cf.ThreadPoolExecutor(max_workers=16) as ex:
            for res in ex.map(_check_proxy, cands):
                if res:
                    good.append(res)
        good.sort(key=lambda x: x[1])
        if good:
            _proxy_pool[:] = good
            _proxy_pool_at = time.time()
            log(f"[proxy] pool sống: {len(good)}/{len(cands)} (nhanh nhất {good[0][0]} {good[0][1]}s)")
        return list(_proxy_pool)


def _pick_proxy():
    pool = _ensure_pool()
    return random.choice(pool)[0] if pool else None


def _ban_proxy(px):
    with _proxy_lock:
        _proxy_pool[:] = [p for p in _proxy_pool if p[0] != px]


def _build_login_frame(pid, jwt, name, photo):
    """Đóng gói LOGIN_GAME8_SIGNATURE đúng format client JS của game8."""
    msg = bytearray([0xEB]) + b"LOGIN_GAME8_SIGNATURE"

    def wA(s):
        s = s or ""
        b = s.encode("latin-1", "replace")
        msg.append(len(b))
        msg.extend(b)

    def wL(s):
        s = s or ""
        b = s.encode("latin-1", "replace")
        msg.extend(struct.pack("!I", len(b)))
        msg.extend(b)

    def wS(s):
        s = s or ""
        msg.extend(struct.pack("!H", len(s)))
        msg.extend(s.encode("utf-16-be"))

    wA(pid)
    wL(jwt)
    wS(name)
    wA(photo)
    wA("en")
    wA(PROVIDER_CODE)
    wA("5.0.1")
    wA("")
    wA(FRAME_GAME_ID)
    msg.append(1)
    msg.extend(struct.pack("!q", 0))
    wA("")
    return bytes(msg)


def http_guest_session(cookie_header=""):
    """Tạo session gamevh thuần HTTP (không browser).

    Không cookie → guest ẩn danh. Có cookie (storage_state của tài khoản
    đã đăng ký) → player của tài khoản thật. Trả dict như guest_session().
    """
    t0 = time.time()
    # Chỉ route qua proxy miễn phí khi tạo guest ẨN DANH (không cookie thật).
    # Cả 3 bước login/sign/bridge/token_login dùng CÙNG proxy trong 1 lần thử
    # (IP thoát nhất quán); lỗi ở bước nào cũng ban proxy đó và thử proxy khác.
    use_proxy = not cookie_header
    attempts = 3 if use_proxy else 1
    last_err = None
    cookies = None
    nick = None
    for attempt in range(attempts + 1):
        px = _pick_proxy() if (use_proxy and attempt < attempts) else None
        try:
            login = _api_post("/auth/player/login",
                              {"Content-Type": "application/json", "Game-Key": GAME_KEY},
                              cookie_header, proxy=px)
            ptoken = (login.get("auth") or {}).get("playerToken")
            data = login.get("data") or {}
            if not ptoken:
                raise RuntimeError(f"login không có playerToken: {str(login)[:140]}")
            sign = _api_post("/player/sign",
                             {"Game-Key": GAME_KEY, "Player-Token": ptoken},
                             cookie_header, proxy=px)
            jwt = sign.get("data") or ""
            if not jwt:
                raise RuntimeError(f"sign thất bại: {str(sign)[:140]}")
            frame = _build_login_frame(str(data.get("id") or ""), jwt,
                                       data.get("name") or "", data.get("avatar") or "")
            nick, ltoken = bridge_to_web(frame, proxy=px)
            if not ltoken:
                raise RuntimeError("bridge không có loginToken")
            cookies = token_login(nick, ltoken, proxy=px)
            if not any(c["name"] == "JSESSIONID" for c in cookies):
                raise RuntimeError("không có JSESSIONID")
            if px:
                log(f"[guest-http] qua proxy {px}")
            break
        except Exception as e:
            last_err = e
            cookies = None
            if px:
                _ban_proxy(px)
    if not cookies:
        log(f"[guest-http] lỗi sau các thử: {last_err}")
        return None
    try:
        home = _get("https://gamevh.net/", cookies)
        bal = _parse_balance(home)
        page = _get("https://gamevh.net/play/caro", cookies)
        m_nick = re.search(r"currentPlayerNickName\s*=\s*'([^']*)'", page)
        m_tok = re.search(r"var token\s*=\s*(-?\d+)", page)
    except Exception as e:
        log(f"[guest-http] lỗi: {type(e).__name__}: {str(e)[:140]}")
        return None
    sess = {
        "nick": m_nick.group(1) if m_nick else nick,
        "token": int(m_tok.group(1)) if m_tok else None,
        "balance": bal,
        "cookies": cookies,
        "saved_at": time.time(),
    }
    log(f"[guest-http] OK nick={sess['nick']} bal={bal} ({int(time.time() - t0)}s)")
    return sess
