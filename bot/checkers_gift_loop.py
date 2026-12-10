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


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] [slot{SLOT}] {m}", flush=True)


def one_nick(n):
    profile = BASE / "profile"
    session = BASE / "session.json"
    shutil.rmtree(profile, ignore_errors=True)
    try:
        session.unlink()
    except FileNotFoundError:
        pass
    log(f"=== nick #{n}: bridge game8 mới, tạo bàn checkers bet={BET} (1000 xu), idle {IDLE_DELAY}s ===")
    cmd = [
        sys.executable, "-u", "run_checkers_gift8.py",
        "--profile", str(profile),
        "--session", str(session),
        "--bet", BET,
        "--idle-delay", IDLE_DELAY,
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
    log(f"checkers gift slot {SLOT} bet={BET} idle_delay={IDLE_DELAY}s")
    while True:
        n += 1
        try:
            one_nick(n)
        except Exception as e:
            log(f"vòng lỗi: {type(e).__name__}: {e}")
        time.sleep(random.uniform(1, 3))


if __name__ == "__main__":
    main()
