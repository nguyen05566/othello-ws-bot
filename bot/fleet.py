#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fleet.py — giám sát N bot guest Othello.

Mỗi slot (guest) có profile Chromium + session riêng -> 1 nick game8 riêng.
Hai chế độ:
  --direct (mặc định của workflow): bridge nick game8 (2000 xu) -> vào thẳng bàn
     chủ (--join-log) -> đứng im (idle) -> surrender ngay khi bắt đầu -> xu chảy
     về chủ -> hết xu thì đổi nick. Không farm.
  farm (không --direct): farm ở bet thấp tới --target xu rồi mới transfer.

Chủ bàn chạy riêng: python3 othello_bot.py --bet 5 --recreate (1500 xu)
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


def try_caro_transfer(tag, a, profile, session):
    """Cuu slot het bot: caro 400 -> target roi transfer vao ban chu.
    0 = transfer xong (doi nick), 1 = loi/het xu (doi nick),
    2 = transfer loi (farm tiep), 3 = ket, con xu (farm tiep giu nick)."""
    if not session.exists():
        return 1
    target = a.caro_target
    log(tag, f"thu caro bet-id={a.caro_bet} -> {target} cuu slot ...")
    rc = run([PY, "-u", str(ROOT / "caro_farm.py"), "--session", str(session),
              "--bet-id", str(a.caro_bet), "--target", str(target),
              "--no-opp", str(a.caro_no_opp), "--runtime", str(a.caro_runtime),
              "--stop-below", "400"], ROOT)
    log(tag, f"caro exit={rc}")
    if rc != 0:
        return 1
    log(tag, "transfer (sau caro, cho lock) ...")
    rc2 = run(["flock", "-w", "7200", "/tmp/transfer.lock",
               PY, str(ROOT / "run_othello_game8.py"),
               "--profile", str(profile), "--session", str(session),
               "--join-log", str(a.owner_log), "--idle",
               "--owner-name", str(a.owner_name),
               "--transfer-min", str(target),
               "--stop-below", str(a.stop_below),
               "--time", str(a.time), "--ethreads", str(a.ethreads)], ROOT)
    log(tag, f"transfer exit={rc2}")
    return 0 if rc2 == 0 else 2


def worker(i, a):
    slot = a.base / f"g{i}"
    slot.mkdir(parents=True, exist_ok=True)
    profile = slot / "profile"
    login_prof = Path(str(profile) + "_login")
    session = slot / "session.json"
    runner = ROOT / "run_othello_game8.py"
    tag = f"g{i}"
    caro_on = os.environ.get("CARO", "0") == "1"
    refresh_fail = 0
    while True:
        if a.direct:
            # nick game8 (2000 xu) -> vào thẳng bàn chủ -> surrender -> đổi nick
            if not session.exists():
                shutil.rmtree(profile, ignore_errors=True)
                shutil.rmtree(login_prof, ignore_errors=True)
            log(tag, "direct: bridge nick game8 -> bàn chủ (surrender) ...")
            rc = run(["flock", "-w", "7200", "/tmp/transfer.lock",
                      PY, "-u", str(runner),
                      "--profile", str(profile), "--session", str(session),
                      "--join-log", str(a.owner_log), "--idle",
                      "--owner-name", str(a.owner_name),
                      "--transfer-min", str(a.transfer_min),
                      "--stop-below", str(a.stop_below),
                      "--time", str(a.time), "--ethreads", str(a.ethreads)], ROOT)
            log(tag, f"direct exit={rc} — đổi nick mới")
            shutil.rmtree(profile, ignore_errors=True)
            shutil.rmtree(login_prof, ignore_errors=True)
            try:
                session.unlink()
            except FileNotFoundError:
                pass
            time.sleep(3)
            continue
        if not session.exists():
            shutil.rmtree(profile, ignore_errors=True)
            shutil.rmtree(login_prof, ignore_errors=True)
        log(tag, "farm ...")
        rc = run([PY, "-u", str(runner),
                  "--profile", str(profile), "--session", str(session),
                  "--bet", str(a.bet), "--time", str(a.time),
                  "--ethreads", str(a.ethreads),
                  "--target", str(a.target), "--no-opp", str(a.no_opp),
                  "--transfer-min", str(a.caro_target)], ROOT)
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
                if caro_on:
                    log(tag, "transfer loi — thu caro/transfer lai")
                else:
                    log(tag, "transfer loi — farm tiep (giu nick)")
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
        if caro_on:
            res = try_caro_transfer(tag, a, profile, session)
            if res in (2, 3):
                log(tag, "transfer/caro khong xong — farm tiep (giu nick)")
                time.sleep(10)
                continue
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
    ap.add_argument("--direct", action="store_true",
                    help="guest game8 (2000 xu) vào thẳng bàn chủ surrender, không farm")
    ap.add_argument("--transfer-min", type=int, default=1500,
                    help="số dư tối thiểu để vào bàn chủ (= entrance bàn chủ)")
    ap.add_argument("--caro-bet", type=int, default=4,
                    help="betAmtId caro (4 = 400 xu)")
    ap.add_argument("--caro-target", type=int, default=6000,
                    help="target xu caro + transfer (bằng entrance bàn chủ)")
    ap.add_argument("--caro-runtime", type=int, default=1500,
                    help="giây tối đa mỗi lượt caro")
    ap.add_argument("--caro-no-opp", type=int, default=180,
                    help="giây chờ đối thủ caro")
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
