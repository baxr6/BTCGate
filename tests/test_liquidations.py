"""liquidation recorder: message parsing and storage (python -m tests.test_liquidations; --live records 60 s per venue)"""

import os
import sys
import tempfile
import time

from btcgate import (
  BTCGateLiqRecorder,
  btcgate_liq_load,
  btcgate_liq_parse,
  btcgate_liq_parse_gate,
  btcgate_liq_parse_okx,
  btcgate_liq_store,
  btcgate_liq_symbol,
)

msg = {
  "topic": "allLiquidation.ETHUSDT",
  "type": "snapshot",
  "ts": 1759057297076,
  "data": [
    {"T": 1759057297076, "s": "ETHUSDT", "S": "Sell", "v": "1.00", "p": "2668.78"},
    {"T": 1759057297080, "s": "ETHUSDT", "S": "Buy", "v": "0.5"},  # missing price: skipped
  ],
}
rows = btcgate_liq_parse(msg)
assert rows == [(1759057297076, "ETHUSDT", "Sell", 1.0, 2668.78)], rows
assert btcgate_liq_parse({"op": "pong"}) == []
assert btcgate_liq_symbol("1000PEPE/USDT:USDT") == "1000PEPEUSDT"
db = os.path.join(tempfile.mkdtemp(), "liq.sqlite")
assert btcgate_liq_store(db, rows) == 1 and btcgate_liq_store(db, rows) == 0  # duplicates ignored
stored = btcgate_liq_load(db)
assert len(stored) == 1 and abs(stored.notional.iloc[0] - 2668.78) < 1e-9
print("[liq] parse, symbols, store (no duplicates), load: ok")

okx = {"arg": {"channel": "liquidation-orders", "instType": "SWAP"}, "data": [{"instId": "SOL-USDT-SWAP", "details": [
  {"bkLoss": "0", "bkPx": "119.26", "posSide": "long", "side": "sell", "sz": "0.31", "ts": "1790678242960"}]}]}
assert btcgate_liq_parse_okx(okx) == [(1790678242960, "SOL-USDT-SWAP", "long", 0.31, 119.26)]
assert btcgate_liq_parse_okx({"event": "subscribe", "arg": {"channel": "liquidation-orders"}}) == []
gate = {"channel": "futures.public_liquidates", "event": "update",
  "result": [{"contract": "MARSCOIN_USDT", "price": "0.1445", "time": 1790678240080, "size": -1}]}
assert btcgate_liq_parse_gate(gate) == [(1790678240080, "MARSCOIN_USDT", "-", 1.0, 0.1445)]
assert btcgate_liq_parse_gate({"channel": "futures.pong", "event": "", "result": None}) == []
assert btcgate_liq_store(db, btcgate_liq_parse_okx(okx), "liquidations_okx") == 1
assert len(btcgate_liq_load(db, venue="okx")) == 1
print("[liq] okx + gate parse, store, load: ok")

if "--live" in sys.argv:
  recorder = BTCGateLiqRecorder(db)
  recorder.set_symbols(["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT"])
  time.sleep(60)
  print(f"[liq] live: {recorder.n_written} liquidations in 60 s, last message {time.time() - recorder.last_message:.0f} s ago")
  for venue in ("okx", "gate"):
    venue_recorder = BTCGateLiqRecorder(db, venue=venue)
    venue_recorder.set_symbols(["ALL"])
  time.sleep(90)
  import sqlite3
  con = sqlite3.connect(db)
  for venue in ("okx", "gate"):
    n_liqs = con.execute(f"select count(*) from liquidations_{venue}").fetchone()[0]
    n_multipliers = con.execute("select count(*) from liq_contracts where venue = ?", (venue,)).fetchone()[0]
    print(f"[liq] live {venue}: {n_liqs} liquidations in 90 s, {n_multipliers} contract multipliers")
  con.close()
