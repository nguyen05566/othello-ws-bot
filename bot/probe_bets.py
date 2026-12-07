#!/usr/bin/env python3
"""probe_bets.py — login bằng session file, dump LIST_BET_AMT (id -> amount)."""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import othello_bot
from othello_bot import OthelloBot, log


class FakeEngine:
    def __init__(self, *a, **k):
        pass

    def start(self):
        pass

    def stop(self):
        pass

    def best_move(self, *a, **k):
        return None


othello_bot.EdaxEngine = FakeEngine


def main():
    session = sys.argv[1]
    bot = OthelloBot(user="game8", password="", bet_amt_id=0, time_ms=500,
                     edax_path="edax/lEdax", session_file=session)
    bot.http_login()
    bot.ws_connect()
    bot.pending = {}
    bot.rx_thread = threading.Thread(target=bot.rx_loop, daemon=True)
    bot.rx_thread.start()
    bot.send("LOGIN", othello_bot.write_ascii(bot.nick)
             + othello_bot.write_int(bot.token)
             + othello_bot.write_ascii("5.0.2")
             + othello_bot.write_ascii("")
             + othello_bot.write_ascii("othello")
             + othello_bot.write_byte(1), timeout=10)
    log("[probe] LOGIN OK")
    bot.enter_zone()
    for name, payload in (("empty", b""), ("room", bytes([bot.room_id]))):
        try:
            st, r, msg = bot.send("LIST_BET_AMT", payload, timeout=8)
            rest = r.rest() if r is not None else b""
            print(f"[probe] LIST_BET_AMT({name}) status={st} msg={msg!r} hex={rest.hex()}")
        except Exception as e:
            print(f"[probe] LIST_BET_AMT({name}) err: {type(e).__name__}: {e}")
    print("[probe] done")
    try:
        bot.ws.close()
    except Exception:
        pass


if __name__ == "__main__":
    main()
