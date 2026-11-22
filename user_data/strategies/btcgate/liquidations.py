"""records public liquidation streams to sqlite, for testing forced-flow ideas later: bybit (allLiquidation, per symbol),
binance (forceOrder, all symbols), okx (liquidation-orders, all swaps), gate (public_liquidates, all usdt contracts).
the streams have no history, so recording has to start before anything can be tested. public, no key.
units are each venue's own: bybit / binance size in coins; okx / gate size in CONTRACTS (multiplier per day in
table liq_contracts). side is the venue's raw field, see each parser"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time

import pandas as pd
from .db import btcgate_db

log = logging.getLogger(__name__)
BYBIT_PUBLIC_LINEAR = "wss://stream.bybit.com/v5/public/linear"
BINANCE_FORCE_ORDERS = "wss://fstream.binance.com/market/ws/!forceOrder@arr"  # all symbols, max one per symbol per second (the old /ws/ path connects but stays silent)
OKX_PUBLIC = "wss://ws.okx.com:8443/ws/v5/public"
GATE_USDT_FUTURES = "wss://fx-ws.gateio.ws/v4/ws/usdt"
OKX_INSTRUMENTS = "https://www.okx.com/api/v5/public/instruments?instType=SWAP"
GATE_CONTRACTS = "https://api.gateio.ws/api/v4/futures/usdt/contracts"
TABLES = {"bybit": "liquidations", "binance": "liquidations_binance", "okx": "liquidations_okx", "gate": "liquidations_gate"}
SUBSCRIBE_CHUNK = 10  # topics per subscribe request


def btcgate_liq_symbol(pair: str) -> str:
  """freqtrade pair -> bybit symbol, 'BTC/USDT:USDT' -> 'BTCUSDT'"""
  base, quote = pair.split(":")[0].split("/")
  return f"{base}{quote}"


def btcgate_liq_store(db_path: str, rows: list[tuple], table: str = "liquidations") -> int:
  """rows (ts ms, symbol, side, size, price) -> table (liquidations = bybit, liquidations_binance), duplicates ignored"""
  with btcgate_db(db_path) as con:
    con.execute(
      f"create table if not exists {table} (ts int, symbol text, side text, size real, price real,"
      " primary key (ts, symbol, side, size, price))"
    )
    before = con.total_changes
    con.executemany(f"insert or ignore into {table} values (?,?,?,?,?)", rows)
    return con.total_changes - before


def btcgate_liq_load(
  db_path: str, symbol: str | None = None, since: pd.Timestamp | None = None, venue: str = "bybit"
) -> pd.DataFrame:
  """recorded liquidations of one venue. bybit side is 'S': Buy = a long position was liquidated, Sell = a short
  (bybit docs). notional is size * price, so it is in contracts x price for okx / gate (see liq_contracts)"""
  query, args = f"select ts, symbol, side, size, price from {TABLES[venue]} where 1=1", []
  if symbol:
    query, args = query + " and symbol = ?", [*args, symbol]
  if since is not None:
    query, args = query + " and ts >= ?", [*args, int(since.timestamp() * 1000)]
  try:
    with btcgate_db(db_path) as con:
      out = pd.read_sql(query + " order by ts", con, params=args)
  except Exception:  # noqa: BLE001
    return pd.DataFrame(columns=["ts", "symbol", "side", "size", "price", "date", "notional"])
  out["date"] = pd.to_datetime(out["ts"], unit="ms", utc=True)
  out["notional"] = out["size"] * out["price"]
  return out


def btcgate_liq_parse_binance(message: dict) -> list[tuple]:
  """binance forceOrder: side SELL = a long was liquidated (the forced order sells), BUY = a short"""
  order = message.get("o") if message.get("e") == "forceOrder" else None
  if not order or not {"T", "s", "S", "q"} <= set(order):
    return []
  price = float(order.get("ap") or 0) or float(order.get("p") or 0)
  return [(int(order["T"]), str(order["s"]), str(order["S"]), float(order["q"]), price)]


def btcgate_liq_parse_okx(message: dict) -> list[tuple]:
  """okx liquidation-orders: side = posSide of the liquidated position (long / short), size in contracts, bankruptcy px"""
  if (message.get("arg") or {}).get("channel") != "liquidation-orders":
    return []
  return [
    (int(detail["ts"]), str(inst["instId"]), str(detail.get("posSide") or detail.get("side")), float(detail["sz"]), float(detail["bkPx"]))
    for inst in message.get("data") or []
    for detail in inst.get("details") or []
    if {"ts", "sz", "bkPx"} <= set(detail)
  ]


def btcgate_liq_parse_gate(message: dict) -> list[tuple]:
  """gate futures.public_liquidates: raw signed size kept as side '+' / '-' (sign meaning not verified yet), size in
  contracts (absolute)"""
  if message.get("channel") != "futures.public_liquidates" or message.get("event") != "update":
    return []
  return [
    (int(entry["time"]), str(entry["contract"]), "+" if float(entry["size"]) > 0 else "-", abs(float(entry["size"])), float(entry["price"]))
    for entry in message.get("result") or []
    if {"time", "contract", "size", "price"} <= set(entry)
  ]


def btcgate_liq_contracts(db_path: str, venue: str) -> int:
  """today's contract multipliers (coins per contract) for okx / gate into liq_contracts, so sizes convert later"""
  from .oi import btcgate_oi_get

  day = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d")
  if venue == "okx":
    data = (btcgate_oi_get(OKX_INSTRUMENTS) or {}).get("data") or []
    rows = [(venue, str(instrument["instId"]), float(instrument["ctVal"]), day) for instrument in data if instrument.get("ctVal")]
  elif venue == "gate":
    data = btcgate_oi_get(GATE_CONTRACTS) or []
    rows = [(venue, str(instrument["name"]), float(instrument["quanto_multiplier"]), day) for instrument in data if instrument.get("quanto_multiplier")]
  else:
    return 0
  with btcgate_db(db_path) as con:
    con.execute(
      "create table if not exists liq_contracts (venue text, symbol text, mult real, day text, primary key (venue, symbol, day))"
    )
    before = con.total_changes
    con.executemany("insert or ignore into liq_contracts values (?,?,?,?)", rows)
    return con.total_changes - before


def btcgate_liq_parse(message: dict) -> list[tuple]:
  if not str(message.get("topic", "")).startswith("allLiquidation."):
    return []
  return [
    (int(entry["T"]), str(entry["s"]), str(entry["S"]), float(entry["v"]), float(entry["p"]))
    for entry in message.get("data") or []
    if {"T", "s", "S", "v", "p"} <= set(entry)
  ]


class BTCGateLiqRecorder:
  """background thread: one websocket, reconnects on error, writes every few seconds. set_symbols() when the
  whitelist changes (it resubscribes)"""

  URLS = {"bybit": BYBIT_PUBLIC_LINEAR, "binance": BINANCE_FORCE_ORDERS, "okx": OKX_PUBLIC, "gate": GATE_USDT_FUTURES}
  PARSE = {
    "bybit": btcgate_liq_parse,
    "binance": btcgate_liq_parse_binance,
    "okx": btcgate_liq_parse_okx,
    "gate": btcgate_liq_parse_gate,
  }

  def __init__(self, db_path: str, url: str | None = None, flush_secs: float = 5.0, venue: str = "bybit"):
    self.db_path, self.url, self.flush_secs, self.venue = db_path, url or self.URLS[venue], flush_secs, venue
    self.table, self.parse = TABLES[venue], self.PARSE[venue]
    self._contracts_day = ""
    self.symbols: list[str] = []
    self._changed = False
    self._thread: threading.Thread | None = None
    self.n_written, self.last_message = 0, 0.0

  def set_symbols(self, symbols: list[str]) -> None:
    symbols = sorted(set(symbols))
    if symbols != self.symbols:
      self.symbols, self._changed = symbols, True
    if self._thread is None or not self._thread.is_alive():
      self._thread = threading.Thread(target=lambda: asyncio.run(self._run()), daemon=True, name="btcgate_liq")
      self._thread.start()

  async def _run(self) -> None:
    import websockets

    backoff = 5
    while True:
      try:
        async with websockets.connect(
          self.url, ping_interval=None if self.venue != "binance" else 60, open_timeout=20
        ) as socket:
          self._changed = False
          if self.venue == "bybit":
            topics = [f"allLiquidation.{symbol}" for symbol in self.symbols]
            for i in range(0, len(topics), SUBSCRIBE_CHUNK):
              await socket.send(json.dumps({"op": "subscribe", "args": topics[i : i + SUBSCRIBE_CHUNK]}))
            log.info(f"BTCGate liquidations: recording {len(topics)} bybit symbols")
          elif self.venue == "okx":
            await socket.send(json.dumps({"op": "subscribe", "args": [{"channel": "liquidation-orders", "instType": "SWAP"}]}))
            log.info("BTCGate liquidations: recording okx (all swaps)")
          elif self.venue == "gate":
            await socket.send(
              json.dumps(
                {"time": int(time.time()), "channel": "futures.public_liquidates", "event": "subscribe", "payload": ["!all"]}
              )
            )
            log.info("BTCGate liquidations: recording gate (all usdt contracts)")
          else:
            log.info("BTCGate liquidations: recording binance (all symbols)")
          backoff, pending, last_flush, last_ping = 5, [], time.time(), time.time()
          while not self._changed:
            try:
              raw = await asyncio.wait_for(socket.recv(), timeout=5)
              self.last_message = time.time()
              if raw != "pong":  # okx answers a text ping with a text pong
                pending += self.parse(json.loads(raw))
            except asyncio.TimeoutError:
              pass
            now = time.time()
            if self.venue != "binance" and now - last_ping >= 20:  # bybit / okx / gate drop idle connections
              ping = {
                "bybit": json.dumps({"op": "ping"}),
                "okx": "ping",
                "gate": json.dumps({"time": int(now), "channel": "futures.ping"}),
              }[self.venue]
              await socket.send(ping)
              last_ping = now
            day = time.strftime("%Y-%m-%d", time.gmtime(now))
            if self.venue in ("okx", "gate") and day != self._contracts_day:
              self._contracts_day = day
              await asyncio.to_thread(btcgate_liq_contracts, self.db_path, self.venue)
            if pending and now - last_flush >= self.flush_secs:
              self.n_written += btcgate_liq_store(self.db_path, pending, self.table)
              pending, last_flush = [], now
          if pending:
            self.n_written += btcgate_liq_store(self.db_path, pending, self.table)
      except Exception as e:  # noqa: BLE001
        log.warning(f"BTCGate liquidations: stream error ({e}), reconnecting in {backoff}s")
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 300)
