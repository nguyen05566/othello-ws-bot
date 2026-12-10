#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""checkers_fleet_run.py — 1 job tự chứa: guests -> host trữ -> javjp607.

Luồng trong 1 job (máy riêng, log riêng):
  1. HOST TRU (nick game8 bridge, session luu tru):
     - Nhan xu tu cac guest cua job (guests tao ban 1000, surrender)
     - Tich luy toi nguong (mac dinh 25000)
     - Du nguong -> tao ban lon bet=8 (25000), idle surrender sau idle_delay
  2. MAIN javjp607 (secret GAMEVH_USER/PASS):
     - Bam ban lon tu host.log (join-log loc entrance >= threshold)
     - Vao ban, cho idle_delay, ngoi nhan xu (host tru surrender)
  3. GUESTS: moi nick 2000 xu -> 2 ban x 1000 surrender cho host tru
     -> het xu -> xoa session -> bridge nick moi

Muc tieu: gom xu ve javjp607 nhanh nhat bang nhieu job song song.
Bao cao tien do: ghi tong xu da chuyen vao <base>/progress.log moi lan main nhan xong.

Env: JOB_ID, SLOTS (guest/job), BET=4, THRESHOLD=25000, IDLE_DELAY=3,
     GAMEVH_USER/GAMEVH_PASS (javjp607), FLEET_BASE
"""
import argparse
import os
import random
import re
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


def bridge_host_session(job_dir, a):
    """Bridge 1 nick game8 lam host tru, luu session rieng. Tra session path hoac None."""
    profile = job_dir / "host_profile"
    session = job_dir / "host_session.json"
    if session.exists():
        return str(session)
    log(f"j{a.job_id}-host", "bridge nick host tru moi...")
    env = {k: v for k, v in os.environ.items() if k not in ("GAMEVH_USER", "GAMEVH_PASS")}
    code = (
        "import os, sys\n"
        "sys.path.insert(0, '.')\n"
        "os.environ.pop('GAMEVH_USER', None); os.environ.pop('GAMEVH_PASS', None)\n"
        "import run_othello_game8 as R\n"
        f"R.PROFILE = r'{profile}'\n"
        f"R.SESSION_FILE = __import__('pathlib').Path(r'{session}')\n"
        "R.build_session(force=True)\n"
        "print('BRIDGE_OK')\n"
    )
    r = subprocess.run([PY, "-c", code], cwd=str(ROOT), env=env,
                       capture_output=True, text=True, timeout=180)
    if session.exists() and "BRIDGE_OK" in (r.stdout or ""):
        log(f"j{a.job_id}-host", f"host tru session OK: {session}")
        return str(session)
    log(f"j{a.job_id}-host", f"bridge host tru loi: {(r.stderr or r.stdout or '')[-200:]}")
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job-id", type=int, default=int(os.environ.get("JOB_ID", "0")))
    ap.add_argument("--slots", type=int, default=int(os.environ.get("SLOTS", "3")))
    ap.add_argument("--bet", type=int, default=4)
    ap.add_argument("--threshold", type=int, default=25000)
    ap.add_argument("--idle-delay", type=float, default=3.0)
    ap.add_argument("--guest-runtime", type=int, default=300)
    ap.add_argument("--main-user", default=os.environ.get("GAMEVH_USER", "javjp607"))
    ap.add_argument("--main-pass", default=os.environ.get("GAMEVH_PASS", ""))
    ap.add_argument("--base", default=os.environ.get("FLEET_BASE", "/tmp/checkers_fleet_run"))
    a = ap.parse_args()

    job_dir = Path(a.base) / f"job{a.job_id}"
    job_dir.mkdir(parents=True, exist_ok=True)
    tag = f"j{a.job_id}"
    log(tag, f"khoi dong job {a.job_id}: slots={a.slots} bet={a.bet} threshold={a.threshold} idle={a.idle_delay}s")

    # 1. Bridge host tru (nick game8 rieng, luu session)
    host_session = bridge_host_session(job_dir, a)
    if not host_session:
        log(tag, "khong bridge duoc host tru - thoat")
        return

    # 2. Guests cua job (moi guest log rieng guest{N}.log trong job_dir)
    for slot in range(a.slots):
        env = dict(os.environ, SLOT=str(slot), GIFT_BET=str(a.bet),
                   IDLE_DELAY=str(a.idle_delay), GIFT_RUNTIME=str(a.guest_runtime),
                   GIFT_BASE=str(job_dir / f"g{slot}"), PYTHONUNBUFFERED="1")
        env.pop("GAMEVH_USER", None)
        env.pop("GAMEVH_PASS", None)
        fd = open(job_dir / f"guest{slot}.log", "w")
        p = subprocess.Popen([PY, "-u", str(ROOT / "checkers_gift_loop.py")],
                             cwd=str(ROOT), env=env, stdout=fd, stderr=subprocess.STDOUT)
        log(tag, f"guest slot {slot} pid={p.pid}")

    # 3. Host tru bot: nhan xu tu guests (join-log), ghi host.log
    host_log = job_dir / "host.log"
    # Không để host bot kế thừa tài khoản main: nếu session host hỏng,
    # nó sẽ login bằng GAMEVH_USER/PASS của main và đá session main.
    env_host = {k: v for k, v in os.environ.items()
                if k not in ("GAMEVH_USER", "GAMEVH_PASS")}
    host_cmd = [PY, "-u", str(ROOT / "checkers_bot.py"),
                "--bet", str(a.bet), "--idle-delay", str(a.idle_delay),
                "--join-log", str(job_dir / "guest*.log"),
                "--session", host_session]
    host_proc = subprocess.Popen(host_cmd, cwd=str(ROOT), env=env_host,
                                 stdout=open(host_log, "w"), stderr=subprocess.STDOUT)
    log(tag, f"host tru bot pid={host_proc.pid}")

    # 4. Main javjp607: bam ban lon tu host.log (loc entrance >= threshold)
    main_log = job_dir / "main.log"
    env_main = dict(os.environ, GAMEVH_USER=a.main_user, GAMEVH_PASS=a.main_pass)
    main_cmd = [PY, "-u", str(ROOT / "checkers_bot.py"),
                "--bet", str(a.bet), "--idle-delay", str(a.idle_delay),
                "--join-log", str(host_log),
                "--min-entrance", str(a.threshold)]
    # Dùng flock để chỉ 1 phiên javjp607 join bàn lớn tại 1 thời điểm (tránh xung đột session)
    flock_cmd = ["flock", "-w", "300", "/tmp/javjp607_main.lock"] + main_cmd
    main_proc = subprocess.Popen(flock_cmd, cwd=str(ROOT), env=env_main,
                                 stdout=open(main_log, "w"), stderr=subprocess.STDOUT)
    log(tag, f"main {a.main_user} pid={main_proc.pid} (chi vao ban >= {a.threshold})")

    # 5. Giam sat: doc balance host tru tu host.log; du nguong -> tao ban lon
    progress = job_dir / "progress.log"
    total_to_main = 0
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
        try:
            mtxt = open(main_log, errors="ignore").read()
        except OSError:
            mtxt = ""
        earns = re.findall(r"earn=(-?\d+)", mtxt)
        cur_total = sum(int(x) for x in earns if int(x) > 0)
        if cur_total != total_to_main:
            total_to_main = cur_total
            with open(progress, "a") as pf:
                pf.write(f"{time.strftime('%H:%M:%S')} job{a.job_id} total_to_main={total_to_main} host_balance={balance}\n")
            log(tag, f"TIEN DO: da chuyen {total_to_main} xu cho {a.main_user} (host tru con {balance})")
        if balance >= a.threshold:
            bet = max([k for k, v in LADDER.items() if v <= balance], default=a.bet)
            log(tag, f"DU NGUONG {balance} >= {a.threshold} - host tru tao ban lon bet={bet} ({LADDER[bet]} xu) cho {a.main_user}!")
            big_cmd = [PY, "-u", str(ROOT / "checkers_bot.py"),
                       "--bet", str(bet), "--idle", "--idle-delay", str(a.idle_delay),
                       "--session", host_session]
            before = total_to_main
            rc = -1
            try:
                with open(host_log, "a") as bf:
                    rc = subprocess.run(big_cmd, cwd=str(ROOT), env=env_host,
                                        stdout=bf, stderr=subprocess.STDOUT,
                                        timeout=900).returncode
            except subprocess.TimeoutExpired:
                log(tag, "ban lon qua 900s (main khong vao?) - da kill")
            # Chỉ coi là đã chuyển xu khi main thực sự nhận được (earn tăng).
            try:
                mtxt = open(main_log, errors="ignore").read()
            except OSError:
                mtxt = ""
            after = sum(int(x) for x in re.findall(r"earn=(-?\d+)", mtxt) if int(x) > 0)
            total_to_main = after
            if after > before:
                balance = 0
                log(tag, f"ban lon xong exit={rc} - main da nhan {after - before} xu")
            else:
                log(tag, f"ban lon xong exit={rc} - main CHUA nhan duoc xu, giu balance={balance}, thu lai sau 60s")
                time.sleep(60)
        if host_proc.poll() is not None:
            log(tag, "host bot chet - khoi dong lai")
            host_proc = subprocess.Popen(host_cmd, cwd=str(ROOT), env=env_host,
                                         stdout=open(host_log, "a"), stderr=subprocess.STDOUT)


if __name__ == "__main__":
    main()
