#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""checkers_fleet10.py — fleet 10 HOST trữ xu + main javjp607 (chạy trên 1 máy).

Kiến trúc (mỗi host có thư mục + session + log riêng):
  Guest (nick game8, 2000 xu):
    bridge -> tạo bàn 1000xu -> chờ idle_delay -> SURRENDER (host trữ nhận 960)
    -> còn 1000 -> tạo bàn tiếp -> surrender -> HẾT XU -> xóa session, bridge nick mới
  Host trữ (nick lưu trữ, session riêng):
    nhận xu từ fleet guest của mình (join-log trên guest logs)
    tích lũy tới ngưỡng (mặc định 25000) -> tạo bàn lớn (bet=8) ở idle mode
    -> javjp607 vào nhận -> host trữ surrender -> tiếp tục tích lũy vòng mới
  Main javjp607:
    join-log glob trên mọi host*/host.log, chỉ vào bàn entrance >= ngưỡng
    -> nhận xu lớn từ các host trữ

Mỗi host chạy 1 tiến trình checkers_bot riêng (log riêng host{N}/host.log).
Main chạy 1 tiến trình checkers_bot --join-log 'host*/host.log' --min-entrance <ngưỡng>.

Dùng:
  python3 checkers_fleet10.py --hosts 10 --slots 3 --threshold 25000 --main-user javjp607
"""
import argparse
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable

LADDER = {0: 50, 1: 100, 2: 250, 3: 500, 4: 1000, 5: 2500, 6: 5000,
          7: 10000, 8: 25000, 9: 50000, 10: 100000, 11: 250000}


def log(tag, msg):
    print(time.strftime("[%H:%M:%S]"), f"[{tag}]", msg, flush=True)


def run(cmd, cwd, env=None):
    return subprocess.run(cmd, cwd=str(cwd), env=env).returncode


def guest_worker(slot, host_dir, a):
    """1 guest: bridge/tái sử dụng nick tới khi hết xu thì đổi nick mới."""
    tag = f"{host_dir.name}-g{slot}"
    base = host_dir / f"g{slot}"
    base.mkdir(parents=True, exist_ok=True)
    profile = base / "profile"
    session = base / "session.json"
    runner = ROOT / "run_checkers_gift8.py"
    keep = False
    n = 0
    while True:
        n += 1
        if not keep:
            shutil.rmtree(profile, ignore_errors=True)
            try:
                session.unlink()
            except FileNotFoundError:
                pass
        log(tag, f"nick #{n} {'(dùng lại)' if keep else '(bridge mới)'}: bàn {LADDER.get(a.bet, '?')} xu, idle {a.idle_delay}s")
        env = {k: v for k, v in os.environ.items() if k not in ("GAMEVH_USER", "GAMEVH_PASS")}
        rc = run([PY, "-u", str(runner),
                  "--profile", str(profile), "--session", str(session),
                  "--bet", str(a.bet), "--idle-delay", str(a.idle_delay),
                  "--runtime", str(a.guest_runtime)], ROOT, env=env)
        log(tag, f"exit={rc}")
        keep = (rc == 0)  # 0 = còn xu -> giữ session; !=0 = hết xu/hỏng -> nick mới
        time.sleep(random.uniform(1, 3))


def storage_host(host_id, a, host_user, host_pass):
    """Host trữ: nhận xu từ guests của mình; đủ ngưỡng -> tạo bàn lớn cho main."""
    tag = f"host{host_id}"
    host_dir = Path(a.base) / f"host{host_id}"
    host_dir.mkdir(parents=True, exist_ok=True)
    host_session = host_dir / "session.json"
    host_log = host_dir / "host.log"

    # Guests của host này (mỗi guest ghi log riêng guest{N}.log trong host_dir)
    for slot in range(a.slots):
        env = dict(os.environ, SLOT=str(slot), GIFT_BET=str(a.bet),
                   IDLE_DELAY=str(a.idle_delay), GIFT_RUNTIME=str(a.guest_runtime),
                   GIFT_BASE=str(host_dir / f"g{slot}"), PYTHONUNBUFFERED="1")
        env.pop("GAMEVH_USER", None)
        env.pop("GAMEVH_PASS", None)
        fd = open(host_dir / f"guest{slot}.log", "w")
        p = subprocess.Popen([PY, "-u", str(ROOT / "checkers_gift_loop.py")],
                             cwd=str(ROOT), env=env, stdout=fd, stderr=subprocess.STDOUT)
        log(tag, f"guest slot {slot} pid={p.pid}")

    # Host bot: nhận xu từ guests (join-log trên guest logs của mình)
    # Không kế thừa tài khoản main: nếu session host hỏng, bot host sẽ
    # login bằng GAMEVH_USER/PASS của main và đá session main.
    env = {k: v for k, v in os.environ.items()
           if k not in ("GAMEVH_USER", "GAMEVH_PASS")}
    if host_user:
        env["GAMEVH_USER"] = host_user
        env["GAMEVH_PASS"] = host_pass
    host_cmd = [PY, "-u", str(ROOT / "checkers_bot.py"),
                "--bet", str(a.bet), "--idle-delay", str(a.idle_delay),
                "--join-log", str(host_dir / "guest*.log"),
                "--session", str(host_session)]
    host_proc = subprocess.Popen(host_cmd, cwd=str(ROOT), env=env,
                                 stdout=open(host_log, "w"), stderr=subprocess.STDOUT)
    log(tag, f"host bot pid={host_proc.pid} (nhận xu từ {a.slots} guests)")

    # Giám sát số dư: đủ ngưỡng -> tạo bàn lớn (idle) cho main javjp607
    import re
    balance = 0
    while True:
        time.sleep(15)
        try:
            txt = open(host_log, errors="ignore").read()
        except OSError:
            txt = ""
        bals = re.findall(r"\[balance\] (\d+) xu", txt)
        if bals:
            balance = int(bals[-1])
        if balance >= a.threshold:
            bet = max([k for k, v in LADDER.items() if v <= balance], default=a.bet)
            log(tag, f"ĐỦ NGƯỠNG {balance} >= {a.threshold} — tạo bàn lớn bet={bet} ({LADDER[bet]} xu) cho {a.main_user}!")
            big_cmd = [PY, "-u", str(ROOT / "checkers_bot.py"),
                       "--bet", str(bet), "--idle", "--idle-delay", str(a.idle_delay),
                       "--session", str(host_session)]
            # Log bàn lớn vào host.log (main bám theo file này) — chạy nền, ghi cùng file
            with open(host_log, "a") as bf:
                bf.write(f"[bigtable] host{host_id} tạo bàn lớn bet={bet} amount={LADDER[bet]}\n")
                bf.flush()
                rc = subprocess.run(big_cmd, cwd=str(ROOT), env=env,
                                    stdout=bf, stderr=subprocess.STDOUT).returncode
            log(tag, f"bàn lớn xong exit={rc} (main nhận ~{LADDER[bet] * 96 // 100} xu)")
            balance = 0
        if host_proc.poll() is not None:
            log(tag, "host bot chết — khởi động lại")
            host_proc = subprocess.Popen(host_cmd, cwd=str(ROOT), env=env,
                                         stdout=open(host_log, "a"), stderr=subprocess.STDOUT)


def main_host(a):
    """javjp607: bám mọi host log, chỉ vào bàn lớn (entrance >= ngưỡng)."""
    tag = "main"
    log(tag, f"bám bàn lớn (entrance >= {a.threshold}) từ {a.base}/host*/host.log ...")
    env = dict(os.environ, GAMEVH_USER=a.main_user, GAMEVH_PASS=a.main_pass)
    cmd = [PY, "-u", str(ROOT / "checkers_bot.py"),
           "--bet", str(a.bet), "--idle-delay", str(a.idle_delay),
           "--join-log", str(Path(a.base) / "host*" / "host.log"),
           "--min-entrance", str(a.threshold)]
    while True:
        p = subprocess.Popen(cmd, cwd=str(ROOT), env=env)
        log(tag, f"main bot pid={p.pid}")
        p.wait()
        log(tag, "main bot thoát — khởi động lại sau 10s")
        time.sleep(10)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hosts", type=int, default=10, help="số host trữ")
    ap.add_argument("--slots", type=int, default=3, help="số guest mỗi host")
    ap.add_argument("--bet", type=int, default=4, help="bet guest (4 = 1000 xu)")
    ap.add_argument("--idle-delay", type=float, default=3.0)
    ap.add_argument("--guest-runtime", type=int, default=300)
    ap.add_argument("--threshold", type=int, default=25000,
                    help="ngưỡng xu host trữ để tạo bàn lớn (25000 = bet 8)")
    ap.add_argument("--main-user", default=os.environ.get("GAMEVH_USER", "javjp607"))
    ap.add_argument("--main-pass", default=os.environ.get("GAMEVH_PASS", "nhat123456"))
    ap.add_argument("--host-user", default=os.environ.get("HOST_USER", ""),
                    help="tài khoản host trữ (mỗi host 1 nick riêng; rỗng = chỉ dùng session bridge)")
    ap.add_argument("--host-pass", default=os.environ.get("HOST_PASS", ""))
    ap.add_argument("--base", default=os.environ.get("FLEET_BASE", "/tmp/checkers_fleet10"))
    a = ap.parse_args()
    Path(a.base).mkdir(parents=True, exist_ok=True)

    log("fleet10", f"hosts={a.hosts} slots/host={a.slots} bet={a.bet} threshold={a.threshold} idle={a.idle_delay}s")

    # Main javjp607 chạy nền (nhận các bàn lớn)
    import threading
    threading.Thread(target=main_host, args=(a,), daemon=True).start()
    log("fleet10", "main javjp607 đã khởi động (nền)")

    # Mỗi host trữ chạy ở thread riêng (quản lý guests + host bot của mình)
    threads = []
    for hid in range(a.hosts):
        t = threading.Thread(target=storage_host, args=(hid, a, a.host_user, a.host_pass), daemon=True)
        t.start()
        threads.append(t)
        log("fleet10", f"host {hid} thread started")
        time.sleep(3)

    log("fleet10", "tất cả host đã khởi động — chạy mãi (Ctrl+C để dừng)")
    try:
        while True:
            time.sleep(30)
    except KeyboardInterrupt:
        log("fleet10", "đã dừng")


if __name__ == "__main__":
    main()
