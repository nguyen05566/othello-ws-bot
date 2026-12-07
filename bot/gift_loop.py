#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gift_loop.py — slot luân phiên nick cho othello:

  bridge nick mới (2000 xu) -> tạo bàn theo GIFT_BET -> ngồi (SET_CLIENT_MODE)
  -> có người vào, match start -> SURRENDER (thua) -> thoát -> nick mới.

Chạy mãi cho tới khi bị kill. Mỗi slot có profile + session riêng.
Env: SLOT, GIFT_BET (mặc định 5 = 1500 xu), GIFT_RUNTIME (giây tối đa/nick),
     GIFT_BASE (thư mục làm việc của slot), GIFT_STAGGER.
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
BASE = Path(os.environ.get("GIFT_BASE", f"/tmp/gift_{SLOT}"))
BET = os.environ.get("GIFT_BET", "5")
RUNTIME = os.environ.get("GIFT_RUNTIME", "900")    # giây tối đa mỗi nick (15p xoay nhanh)
GAME = os.environ.get("GIFT_GAME", "othello")   # othello | caro
NO_OPP = os.environ.get("GIFT_NO_OPP", "0")        # 0 = không bật (chờ tới RUNTIME)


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
    log(f"=== nick #{n}: bridge mới, tạo bàn bet={BET} ===")
    cmd = [
        sys.executable, "-u", "run_othello_game8.py",
        "--profile", str(profile),
        "--session", str(session),
        "--bet", BET,
        "--time", "300",
        "--idle", "--one-shot",
        "--ethreads", "1",
        "--runtime", RUNTIME,
    ]
    if NO_OPP != "0":
        cmd += ["--no-opp", NO_OPP]
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=str(ROOT))
        rc = p.returncode
    except Exception as e:
        log(f"runner lỗi: {type(e).__name__}: {e}")
        rc = -1
    log(f"nick #{n} xong sau {int(time.time() - t0)}s exit={rc}")
    return rc


def one_nick_caro(n):
    """Fallback: nick mới -> bàn caro 2000 xu (bet id 6) -> surrender khi start."""
    profile = BASE / "profile"
    session = BASE / "session.json"
    shutil.rmtree(profile, ignore_errors=True)
    try:
        session.unlink()
    except FileNotFoundError:
        pass
    log(f"=== nick #{n} [CARO FALLBACK]: bridge mới, bàn caro bet 2000 (id6) ===")
    cmd = [
        sys.executable, "-u", "run_othello_game8.py",
        "--profile", str(profile),
        "--session", str(session),
        "--time", "300",
        "--ethreads", "1",
        "--runtime", "240",
    ]
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=str(ROOT))
        bridged = session.exists()
    except Exception as e:
        log(f"bridge lỗi: {type(e).__name__}: {e}")
        return -1
    if not bridged:
        log("bridge không tạo được session — bỏ nick")
        return -1
    log(f"bridge OK ({int(time.time() - t0)}s) -> caro_gift")
    cmd = [
        sys.executable, "-u", "caro_gift.py",
        "--session", str(session),
        "--bet-id", "6",
        "--runtime", "3600",
    ]
    try:
        p = subprocess.run(cmd, cwd=str(ROOT))
        return p.returncode
    except Exception as e:
        log(f"caro_gift lỗi: {type(e).__name__}: {e}")
        return -1


def main():
    BASE.mkdir(parents=True, exist_ok=True)
    stagger = float(os.environ.get("GIFT_STAGGER", "0"))
    if stagger:
        time.sleep(stagger)
    n = 0
    othello_fails = 0
    log(f"game mode: {GAME}")
    while True:
        n += 1
        if GAME == "caro":
            try:
                one_nick_caro(n)
            except Exception as e:
                log(f"caro vòng lỗi: {type(e).__name__}: {e}")
            time.sleep(random.uniform(1, 3))
            continue
        try:
            rc = one_nick(n)
        except Exception as e:
            log(f"vòng lỗi: {type(e).__name__}: {e}")
            rc = -1
        if rc == 0:
            othello_fails = 0
        else:
            othello_fails += 1
            if othello_fails >= 2:
                log(f"othello lỗi {othello_fails} lần liên tiếp — chuyển caro")
                try:
                    one_nick_caro(n)
                except Exception as e:
                    log(f"caro fallback lỗi: {type(e).__name__}: {e}")
                othello_fails = 0
        time.sleep(random.uniform(1, 3))


if __name__ == "__main__":
    main()
