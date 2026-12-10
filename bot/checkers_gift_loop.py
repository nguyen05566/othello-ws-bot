#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""checkers_gift_loop.py — slot luân phiên nick cho checkers gift:

  bridge nick mới (2000 xu) -> tạo bàn checkers bet=4 (1000 xu) -> ngồi chờ 3s
  -> đối thủ vào, match start -> SURRENDER sau idle_delay -> thoát -> nick mới.

Mỗi slot có profile + session riêng. Chạy mãi tới khi bị kill.
Env: SLOT, GIFT_BET (mặc định 4 = 1000 xu), GIFT_RUNTIME (giây tối đa/nick),
     GIFT_BASE (thư mục làm việc của slot), GIFT_STAGGER, IDLE_DELAY (mặc định 3).
"""
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SLOT = os.environ.get("SLOT", "0")
BASE = Path(os.environ.get("GIFT_BASE", f"/tmp/checkers_gift_{SLOT}"))
BET = os.environ.get("GIFT_BET", "4")          # 4 = 1000 xu (checkers ladder)
RUNTIME = os.environ.get("GIFT_RUNTIME", "300")
IDLE_DELAY = os.environ.get("IDLE_DELAY", "3")
THRESHOLD = os.environ.get("STORAGE_THRESHOLD", "0")   # 0 = tắt (chỉ bàn nhỏ)
MAIN_USER = os.environ.get("MAIN_USER", "javjp607")


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] [slot{SLOT}] {m}", flush=True)


def one_nick(n, keep_session=False):
    profile = BASE / "profile"
    session = BASE / "session.json"
    if not keep_session:
        shutil.rmtree(profile, ignore_errors=True)
        try:
            session.unlink()
        except FileNotFoundError:
            pass
    log(f"=== nick #{n}: {'dùng lại session cũ' if keep_session else 'bridge game8 mới'}, tạo bàn checkers bet={BET} (1000 xu), idle {IDLE_DELAY}s ===")
    cmd = [
        sys.executable, "-u", "run_checkers_gift8.py",
        "--profile", str(profile),
        "--session", str(session),
        "--bet", BET,
        "--idle-delay", IDLE_DELAY,
        "--threshold", THRESHOLD,
        "--main-user", MAIN_USER,
        "--runtime", RUNTIME,
    ]
    # Guest bridge game8: KHÔNG truyền GAMEVH_USER (để bridge lấy nick mới)
    env = {k: v for k, v in os.environ.items() if k not in ("GAMEVH_USER", "GAMEVH_PASS")}
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=str(ROOT), env=env)
        rc = p.returncode
    except Exception as e:
        log(f"runner lỗi: {type(e).__name__}: {e}")
        rc = -1
    log(f"nick #{n} xong sau {int(time.time() - t0)}s exit={rc}")
    return rc


def main():
    BASE.mkdir(parents=True, exist_ok=True)
    stagger = float(os.environ.get("GIFT_STAGGER", "0"))
    if stagger:
        time.sleep(stagger)
    n = 0
    keep = False
    log(f"checkers gift slot {SLOT} bet={BET} idle_delay={IDLE_DELAY}s (tái sử dụng nick tới khi hết xu)")
    while True:
        n += 1
        try:
            rc = one_nick(n, keep_session=keep)
            # Runner exit 0 = hết runtime nhưng nick còn xu (hoặc ván cuối vừa xong)
            # -> giữ session cho vòng sau, tiết kiệm bridge 30s.
            # Exit != 0 (hết xu / session hỏng) -> xóa, bridge nick mới.
            keep = (rc == 0)
            if keep:
                log("giữ session (còn xu) — vòng sau dùng lại nick")
        except Exception as e:
            log(f"vòng lỗi: {type(e).__name__}: {e}")
            keep = False
        time.sleep(random.uniform(1, 3))


if __name__ == "__main__":
    main()
