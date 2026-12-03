#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fleet.py — giám sát N bot guest Othello.

Mỗi slot (guest) có profile Chromium + session riêng -> 1 nick game8 riêng.
Chu trình:
  1. Farm ở bet thấp (bot game vào) tới --target xu.
  2. Xếp hàng (flock /tmp/transfer.lock) vào bàn 15k của chủ (--join-log),
     đứng im (idle) -> thua -> toàn bộ xu chảy về chủ.
  3. Hết xu / chờ đối thủ > --no-opp giây / farm lỗi -> xoá profile, tạo nick mới.
  4. Transfer lỗi -> farm tiếp (không mất xu).

Chủ bàn chạy riêng: python3 othello_bot.py --bet 8 --recreate
"""
import argparse
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable


def log(tag, msg):
    print(time.strftime("[%H:%M:%S]"), f"[{tag}]", msg, flush=True)


def run(cmd, cwd):
    return subprocess.run(cmd, cwd=str(cwd)).returncode


def worker(i, a):
    slot = a.base / f"g{i}"
    slot.mkdir(parents=True, exist_ok=True)
    profile = slot / "profile"
    login_prof = Path(str(profile) + "_login")
    session = slot / "session.json"
    runner = ROOT / "run_othello_game8.py"
    tag = f"g{i}"
    refresh_fail = 0
    while True:
        if not session.exists():
            shutil.rmtree(profile, ignore_errors=True)
            shutil.rmtree(login_prof, ignore_errors=True)
        log(tag, "farm ...")
        rc = run([PY, "-u", str(runner),
                  "--profile", str(profile), "--session", str(session),
                  "--bet", str(a.bet), "--time", str(a.time),
                  "--ethreads", str(a.ethreads),
                  "--target", str(a.target), "--no-opp", str(a.no_opp)], ROOT)
        log(tag, f"farm exit={rc}")
        if rc == 0:
            log(tag, "transfer (cho lock) ...")
            rc2 = run(["flock", "-w", "7200", "/tmp/transfer.lock",
                       PY, str(runner),
                       "--profile", str(profile), "--session", str(session),
                       "--join-log", str(a.owner_log), "--idle",
                       "--owner-name", str(a.owner_name),
                       "--stop-below", str(a.stop_below),
                       "--time", str(a.time), "--ethreads", str(a.ethreads)], ROOT)
            log(tag, f"transfer exit={rc2}")
            if rc2 != 0:
                log(tag, "transfer loi — farm tiep (khong doi nick)")
                time.sleep(30)
                continue
        elif rc == 5:
            log(tag, "het bot o ban nay — lam moi ban (giu nick)")
            refresh_fail = 0
            time.sleep(2)
            continue
        elif rc == 3:
            refresh_fail += 1
            if refresh_fail <= a.refresh_tries:
                log(tag, f"ban moi khong co bot — lam moi lan {refresh_fail} (giu nick)")
                time.sleep(2)
                continue
            log(tag, f"lam moi {a.refresh_tries} lan van khong co bot — doi nick")
        log(tag, "doi nick moi")
        refresh_fail = 0
        shutil.rmtree(profile, ignore_errors=True)
        shutil.rmtree(login_prof, ignore_errors=True)
        try:
            session.unlink()
        except FileNotFoundError:
            pass
        time.sleep(3)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slots", type=int, default=15)
    ap.add_argument("--base", default=os.environ.get(
        "FLEET_BASE", str(ROOT / "fleet_data")))
    ap.add_argument("--owner-log", default=os.environ.get(
        "OWNER_LOG", "/tmp/othello.log"))
    ap.add_argument("--bet", type=int, default=3, help="betAmtId farm (3 = 300)")
    ap.add_argument("--target", type=int, default=16000)
    ap.add_argument("--stop-below", type=int, default=5000)
    ap.add_argument("--time", type=int, default=300, help="ms edax/nước")
    ap.add_argument("--ethreads", type=int, default=1)
    ap.add_argument("--no-opp", type=int, default=120,
                    help="giây chờ đối thủ trước khi làm mới bàn")
    ap.add_argument("--refresh-tries", type=int, default=2,
                    help="số lần làm mới bàn trước khi đổi nick")
    ap.add_argument("--owner-name", default="Mai Đình Huy",
                    help="tên chủ bàn để xác minh trước khi ngồi ('' = tắt)")
    ap.add_argument("--stagger", type=int, default=3,
                    help="giãn cách khởi động các slot (giây)")
    a = ap.parse_args()
    a.base = Path(os.path.abspath(os.path.expanduser(a.base)))
    a.base.mkdir(parents=True, exist_ok=True)
    log("fleet", f"slots={a.slots} base={a.base} target={a.target} "
                 f"owner_log={a.owner_log}")
    for i in range(1, a.slots + 1):
        threading.Thread(target=worker, args=(i, a), daemon=True).start()
        time.sleep(a.stagger)
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
