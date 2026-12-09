#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run_othello_game8.py — Bot OTHELLO trên gamevh.net bằng SESSION GAME8 (bridge JWT).

Chuyển từ run_caro_game8.py (caro) sang Othello:
  - Giữ nguyên khâu bridge game8:  game8.io -> frame JWT (cmd 60236)
    -> WS vh9.me/ws/gameServer -> CREATE_LOGIN_TOKEN(326) -> token_login.jsp -> JSESSIONID.
  - Bỏ Playwright + gamvh.user.js + embryo; thay bằng WS headless + engine Edax.

Luồng:
  1. Có sẵn gamevh_session.json còn dùng được -> vào thẳng.
  2. Chưa có / hết hạn -> bridge game8 lấy JSESSIONID, lưu session.
  3. OthelloBot: LOGIN(302) -> ENTER_PLACE Lobby.othello -> CREATE_RULE(405)
     -> GET_TABLE_DATA_EX(433) -> SET_CLIENT_MODE(314,1) -> chờ SET_TURN/START_MATCH
     -> edax genmove -> PLAY(502, writeShort(pos)).
  4. Watchdog: WS chết -> restart; session hết hạn -> bridge lại.

Chế độ GAMEVH (tài khoản có sẵn, không cần bridge): đặt env GAMEVH_USER + GAMEVH_PASS
  -> login thẳng gamevh.net/login.jsp lấy JSESSIONID; login FAIL -> thoát (6),
  hết xu (balance < entrance) -> thoát (4) để vòng ngoài xoay tài khoản.

Dùng: python3 run_othello_game8.py [--bet 3] [--time 2000] [--runtime 0]
"""
import argparse
import asyncio
import json
import os
import re
import signal
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

GAME8_URL = "https://game8.io/game/chess-online"
SESSION_FILE = ROOT / "gamevh_session_g8.json"
PROFILE = os.environ.get("GVH_PROFILE", os.path.expanduser("~/.cache/gvh_profile_game8"))
BRIDGE_LOCK = "/tmp/bridge.lock"


def log(*a):
    print(time.strftime("[%H:%M:%S]"), *a, flush=True)


# ---------------- 1. Lấy frame JWT từ game8.io bằng Playwright ----------------
def fetch_game8_frame(attempts=3):
    from playwright.sync_api import sync_playwright

    frame_holder = {}
    for attempt in range(attempts):
        log(f"[game8] lấy frame JWT (lần {attempt + 1}/{attempts})")
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                user_data_dir=PROFILE, headless=True, accept_downloads=False,
                args=["--no-sandbox", "--disable-dev-shm-usage",
                      "--disable-blink-features=AutomationControlled",
                      "--disable-gpu", "--renderer-process-limit=1",
                      "--js-flags=--max-old-space-size=128"],
                viewport={"width": 1280, "height": 900})
            pg = ctx.pages[0] if ctx.pages else ctx.new_page()

            def on_ws(ws):
                if not any(h in ws.url for h in ("game8.io", "vh9.me", "gamevh")):
                    return

                def on_sent(data):
                    try:
                        if isinstance(data, (bytes, bytearray)) and len(data) > 100:
                            if ((data[0] << 8) | data[1]) == 60236 and "frame" not in frame_holder:
                                frame_holder["frame"] = bytes(data)
                    except Exception:
                        pass

                ws.on("framesent", on_sent)

            pg.on("websocket", on_ws)
            try:
                pg.goto(GAME8_URL, wait_until="domcontentloaded", timeout=45000)
            except Exception as e:
                log(f"[game8] goto lỗi: {e}")
            pg.wait_for_timeout(1500)
            for click in (
                "(() => { const b = document.getElementById('g8plugin__splash-button'); if (b) b.click(); })()",
            ):
                try:
                    pg.evaluate(click)
                except Exception:
                    pass
            try:
                pg.get_by_role("button", name="Play now").first.click(timeout=5000)
            except Exception:
                pass
            t0 = time.time()
            while time.time() - t0 < 60 and "frame" not in frame_holder:
                pg.wait_for_timeout(300)
            ctx.close()
        if "frame" in frame_holder:
            log(f"[game8] OK frame 60236 ({len(frame_holder['frame'])} bytes)")
            return frame_holder["frame"]
        log("[game8] chưa bắt được frame, thử lại")
    raise RuntimeError("không bắt được frame JWT 60236 từ game8.io")


# ---------------- 2. Bridge frame -> nick + login token ----------------
def bridge_to_web(frame_bytes, timeout=20):
    import re
    import websockets

    holder = {"nick": None, "token": None}

    async def pump(ws, deadline, want_token=False):
        last_ping = time.time()
        while time.time() < deadline:
            try:
                m = await asyncio.wait_for(ws.recv(), timeout=1.0)
            except asyncio.TimeoutError:
                m = None
            except Exception:
                return
            now = time.time()
            if now - last_ping > 15:
                try:
                    await ws.send(bytes([0x01, 0x2D]))
                except Exception:
                    pass
                last_ping = now
            if m is None:
                continue
            if not isinstance(m, (bytes, bytearray)) or len(m) < 2:
                continue
            cmd = (m[0] << 8) | m[1]
            if cmd == 301:
                try:
                    await ws.send(bytes([0x01, 0x2C]))
                except Exception:
                    pass
                continue
            if cmd == 60236 and not holder["nick"]:
                runs, cur = [], b""
                for b in m:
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
                        holder["nick"] = r
                        break
            if want_token and cmd == 326 and len(m) > 4:
                holder["token"] = m[4:4 + m[3]].decode(errors="replace")

    async def do():
        async with websockets.connect("wss://vh9.me/ws/gameServer",
                                      max_size=2 ** 23, open_timeout=15) as ws:
            await ws.send(frame_bytes)
            await pump(ws, time.time() + 8)
            await ws.send(bytes([0x01, 0x46]))
            await pump(ws, time.time() + 8, want_token=True)
            # giữ kết nối thêm một lúc để server không huỷ token
            await pump(ws, time.time() + 25)

    def _run():
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(do())
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()
    t0 = time.time()
    while time.time() - t0 < timeout and not (holder["nick"] and holder["token"]):
        time.sleep(0.3)
    if not holder["token"]:
        raise RuntimeError("bridge: không lấy được login token (326)")
    log(f"[bridge] nick={holder['nick']}")
    return holder["nick"], holder["token"]


# ---------------- 3. token_login.jsp -> JSESSIONID ----------------
def login_cookies(nick, token):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=PROFILE + "_login", headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
            viewport={"width": 1000, "height": 800})
        pg = ctx.pages[0] if ctx.pages else ctx.new_page()
        url = (f"https://vh9.me/token_login.jsp?nick={nick}&token={token}&rd=/play/othello")
        try:
            pg.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            log(f"[login] goto token_login lỗi: {e}")
        pg.wait_for_timeout(1200)
        raw = ctx.cookies("https://vh9.me")
        ctx.close()
    if not raw:
        raise RuntimeError("token_login: không có cookie nào")
    cookies = []
    for c in raw:
        cookies.append({"name": c["name"], "value": c["value"],
                        "domain": "gamevh.net", "path": c.get("path", "/")})
    log(f"[login] cookies={[c['name'] for c in cookies]}")
    return cookies


# ---------------- 4. Quản lý session ----------------
def session_valid(path):
    """Kiểm tra session còn dùng được bằng 1 GET /play/othello."""
    try:
        import re
        import urllib.request
        import ssl
        from gamevh_access import install_dns_patch

        install_dns_patch()
        data = json.loads(Path(path).read_text())
        jar = {c["name"]: c["value"] for c in data.get("cookies", [])}
        if not jar.get("JSESSIONID"):
            return False
        req = urllib.request.Request("https://gamevh.net/play/othello", headers={
            "Cookie": "; ".join(f"{k}={v}" for k, v in jar.items()),
            "User-Agent": "Mozilla/5.0",
        })
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        body = urllib.request.urlopen(req, timeout=20, context=ctx).read().decode("utf-8", "replace")
        return bool(re.search(r"var token\s*=\s*-?\d+", body))
    except Exception as e:
        log(f"[session] kiểm tra lỗi: {e}")
        return False


def session_valid_strict(path, expect_user):
    """Chế độ GAMEVH: session phải là phiên ĐĂNG NHẬP THẬT của expect_user.
    Login sai mật khẩu, gamevh vẫn cấp phiên guest ẩn danh (nick 'g...', token âm)
    nên phải đối chiếu nick. Tắt bằng GAMEVH_STRICT_NICK=0 (chỉ cần token > 0)."""
    try:
        import re as _re
        import urllib.request as _u
        import ssl as _ssl
        from gamevh_access import install_dns_patch as _dns
        _dns()
        data = json.loads(Path(path).read_text())
        jar = {c["name"]: c["value"] for c in data.get("cookies", [])}
        if not jar.get("JSESSIONID"):
            return False
        req = _u.Request("https://gamevh.net/play/othello", headers={
            "Cookie": "; ".join(f"{k}={v}" for k, v in jar.items()),
            "User-Agent": "Mozilla/5.0",
        })
        ctx = _ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = _ssl.CERT_NONE
        body = _u.urlopen(req, timeout=20, context=ctx).read().decode("utf-8", "replace")
        m_tok = _re.search(r"var token\s*=\s*(-?\d+)", body)
        m_nick = _re.search(r"currentPlayerNickName\s*=\s*'([^']*)'", body)
        if not m_tok:
            return False
        if os.environ.get("GAMEVH_STRICT_NICK", "1") != "0":
            if not m_nick or m_nick.group(1).strip().lower() != expect_user.strip().lower():
                return False
        else:
            if int(m_tok.group(1)) <= 0:
                return False
        return True
    except Exception as e:
        log(f"[session-strict] kiểm tra lỗi: {e}")
        return False


def build_session(force=False):
    gv_user = os.environ.get("GAMEVH_USER", "").strip()
    gv_pass = os.environ.get("GAMEVH_PASS", "")
    if gv_user:
        # --- chế độ tài khoản gamevh trực tiếp (không cần bridge game8) ---
        if not force and SESSION_FILE.exists() and session_valid_strict(SESSION_FILE, gv_user):
            log(f"[session] dùng lại {SESSION_FILE.name} ({gv_user})")
            return
        from gamevh_access import login as gvh_login
        for attempt in (1, 2):
            log(f"[session] login gamevh trực tiếp: {gv_user} (lần {attempt})")
            try:
                gvh_login(gv_user, gv_pass, out_json=str(SESSION_FILE))
            except Exception as e:
                log(f"[session] login lỗi: {type(e).__name__}: {e}")
            if SESSION_FILE.exists() and session_valid_strict(SESSION_FILE, gv_user):
                log(f"[session] login gamevh OK — {SESSION_FILE.name}")
                return
            time.sleep(3)
        log("[session] login gamevh FAIL (sai mật khẩu / banned?) — thoát (6)")
        os._exit(6)
    # --- bridge game8 (cách cũ, khi không có GAMEVH_USER) ---
    if not force and SESSION_FILE.exists() and session_valid(SESSION_FILE):
        log(f"[session] dùng lại {SESSION_FILE.name}")
        return
    lockf = None
    try:
        import fcntl
        lockf = open(BRIDGE_LOCK, "w")
        fcntl.flock(lockf, fcntl.LOCK_EX)
    except Exception:
        lockf = None
    log("[session] bridge game8 -> gamevh ...")
    frame = fetch_game8_frame()
    nick, token = bridge_to_web(frame)
    cookies = login_cookies(nick, token)
    data = {"nick": nick, "saved_at": time.time(), "cookies": cookies,
            "cookies_dict": {c["name"]: c["value"] for c in cookies}}
    SESSION_FILE.write_text(json.dumps(data, indent=1))
    if lockf is not None:
        try:
            lockf.close()
        except Exception:
            pass
    log(f"[session] đã lưu {SESSION_FILE.name}")
    if not session_valid(SESSION_FILE):
        raise RuntimeError("session mới vẫn không hợp lệ")


# ---------------- 5. Bot + watchdog ----------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bet", type=int, default=3)
    ap.add_argument("--time", type=int, default=2000)
    ap.add_argument("--edax", default=str(ROOT / "edax" / "lEdax"))
    ap.add_argument("--runtime", type=float, default=0, help="0 = chạy mãi")
    ap.add_argument("--join", default=None, help="vào bàn có sẵn theo id")
    ap.add_argument("--throw", action="store_true", help="đánh giả thua (chuyển xu)")
    ap.add_argument("--join-log", default=None,
                    help="bám bàn mới nhất theo log chủ bàn (vd /tmp/othello.log)")
    ap.add_argument("--target", type=int, default=0,
                    help="dừng farm khi balance >= target")
    ap.add_argument("--stop-below", type=int, default=0,
                    help="dừng transfer khi balance < stop_below")
    ap.add_argument("--transfer-min", type=int, default=6000,
                    help="số dư tối thiểu để chuyển xu (bằng entrance bàn chủ)")
    ap.add_argument("--one-shot", action="store_true",
                    help="idle: sau lần đầu hàng đầu tiên thì thoát (đổi nick)")
    ap.add_argument("--scan-dump", action="store_true",
                    help="vào room rồi dump frame list bàn (không tạo bàn, không chơi)")
    ap.add_argument("--idle", action="store_true",
                    help="không đi nước nào (thua do hết giờ — để chủ thắng)")
    ap.add_argument("--profile", default=None, help="thư mục profile Chromium (nick riêng)")
    ap.add_argument("--session", default=None, help="file session JSON riêng")
    ap.add_argument("--ethreads", type=int, default=4, help="thread edax (fleet: 1)")
    ap.add_argument("--no-opp", type=int, default=0,
                    help="giây chờ đối thủ tối đa trước khi đổi nick (0 = tắt)")
    ap.add_argument("--owner-name", default="",
                    help="tên chủ bàn phải khớp trước khi ngồi (vd 'Mai Đình Huy')")
    a = ap.parse_args()

    global PROFILE, SESSION_FILE
    if a.profile:
        PROFILE = os.path.abspath(os.path.expanduser(a.profile))
    os.makedirs(PROFILE, exist_ok=True)
    if a.session:
        SESSION_FILE = Path(os.path.abspath(os.path.expanduser(a.session)))
    from othello_bot import OthelloBot
    from gamevh_ws import write_ascii, write_int, write_byte

    build_session()
    bot = OthelloBot(user="game8", password="", bet_amt_id=a.bet,
                     time_ms=a.time, edax_path=a.edax, session_file=str(SESSION_FILE),
                     join_id=a.join, throw=a.throw, threads=a.ethreads)
    bot.idle = a.idle
    bot.one_shot = a.one_shot
    if a.scan_dump:
        # dump frame list bàn trong room, không tạo bàn, không chơi
        import gamevh_ws as _g
        _orig_recv = _g.WS.recv_frame

        def loud(self, timeout=15):
            op, f = _orig_recv(self, timeout)
            if f:
                cid = (f[0] << 8) | f[1] if len(f) >= 2 else -1
                nm = _g.NAME_BY_ID.get(cid, "?")
                print(f"[FRAME] cmd={cid}({nm}) len={len(f)} hex={f.hex()}", flush=True)
            return op, f

        _g.WS.recv_frame = loud
        bot.http_login()
        bot.ws_connect()
        bot.pending = {}
        bot.rx_thread = threading.Thread(target=bot.rx_loop, daemon=True)
        bot.rx_thread.start()
        bot.send("LOGIN", write_ascii(bot.nick) + write_int(bot.token)
                 + write_ascii("5.0.2") + write_ascii("") + write_ascii("othello")
                 + write_byte(1), timeout=15)
        print(f"[scan] LOGIN OK room-seek", flush=True)
        bot.scan_tables([])
        os._exit(0)
    if a.owner_name:
        bot.owner_name = a.owner_name

    def _sig(_s, _f):
        bot.stop_flag = True
        try:
            bot.ws.close()
        except Exception:
            pass
        os._exit(0)

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)

    # watchdog: WS chết > 90s -> thoát để vòng ngoài (tmux/keepalive) khởi động lại
    def watch():
        down_since = None
        while not bot.stop_flag:
            time.sleep(15)
            try:
                alive = bot.ws is not None and bot.ws.sock.fileno() >= 0
                if alive:
                    bot.ws.send(b"\x01\x2d")
            except Exception:
                alive = False
            if alive:
                down_since = None
            elif down_since is None:
                down_since = time.time()
            elif time.time() - down_since > 90:
                log("[watchdog] WS chết >90s -> restart")
                os._exit(1)

    threading.Thread(target=watch, daemon=True).start()

    if a.runtime:
        threading.Timer(a.runtime, lambda: os._exit(0)).start()

    if a.no_opp:
        def _noopp():
            t0 = time.time()
            was_playing = False
            while True:
                time.sleep(5)
                playing = bool(bot.playing)
                if playing != was_playing:
                    t0 = time.time()
                was_playing = playing
                if not playing and bot.my_slot >= 0 and time.time() - t0 > a.no_opp:
                    bal = bot.balance or 0
                    if bal >= a.transfer_min:
                        log(f"[no-opp] kẹt >{a.no_opp}s nhưng có {bal} xu — chuyển xu luôn")
                        os._exit(0)
                    if bot.games_played > 0:
                        log(f"[no-opp] hết bot sau {bot.games_played} ván (giữ {bal} xu) — làm mới bàn")
                        os._exit(5)
                    log(f"[no-opp] bàn không có bot >{a.no_opp}s (giữ {bal} xu) — thử bàn mới")
                    os._exit(3)
        threading.Thread(target=_noopp, daemon=True).start()

    if a.target:
        def _mon():
            while True:
                time.sleep(3)
                if bot.balance is not None and bot.balance >= a.target:
                    log(f"[target] {bot.balance} >= {a.target} — dừng farm")
                    os._exit(0)
        threading.Thread(target=_mon, daemon=True).start()

    if a.join_log:
        bot.close_after_game = True
        errs = 0
        while True:
            try:
                pairs = re.findall(r"tạo bàn id=(\d+)(?: entrance=(\d+))?",
                                   open(a.join_log, errors="ignore").read())
            except OSError:
                pairs = []
            if not pairs:
                time.sleep(2)
                continue
            bot.join_id = pairs[-1][0]
            bot.entrance = int(pairs[-1][1] or 0)
            bot.stop_flag = False
            log(f"[transfer] vào bàn id={bot.join_id}")
            try:
                bot.run_once()
                errs = 0
            except Exception as e:
                if "entrance" in str(e):
                    log(f"[transfer] {e} — thoat, farm tiep")
                    os._exit(1)
                errs += 1
                log(f"[err] {type(e).__name__}: {e} (lien tiep {errs})")
                time.sleep(3)
                if errs >= 20:
                    log("[transfer] loi 20 lan lien tiep — thoat de doi nick")
                    os._exit(1)
            bal = bot.balance
            log(f"[transfer] ván xong, balance={bal}")
            if a.stop_below and bal is not None and bal < a.stop_below:
                log(f"[transfer] xu < {a.stop_below} — dừng")
                os._exit(0)
            try:
                bot.ws.close()
            except Exception:
                pass
            time.sleep(8)
        return

    while not bot.stop_flag:
        try:
            bot.run_once()
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"
            log(f"[err] {msg}")
            low = str(e).lower()
            if "entrance" in low and "balance" in low:
                log("[balance] không đủ xu cho bàn — thoát (4) để xoay tài khoản")
                os._exit(4)
            if "create_rule" in low and any(k in low for k in ("money", "tiền", "tien", "xu", "chip", "balance")):
                log("[balance] CREATE_RULE báo thiếu xu — thoát (4) để xoay tài khoản")
                os._exit(4)
            if any(k in low for k in ("token", "login", "session")):
                try:
                    build_session(force=True)
                except Exception as ee:
                    log(f"[bridge] lỗi: {ee}")
                    time.sleep(20)
            else:
                time.sleep(5)
        finally:
            try:
                bot.ws.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
