"""announcement locks: binance delistings + monitoring tags, upbit warnings, defillama hacks on small chains.
most of an exchange announcement's move is in the first hour. okx spot delistings are recorded as kind "okx_delist"
for the paper short only (not a lock: n 19 in the test, lab multiex_delist)"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request

import numpy as np
import pandas as pd
from .db import btcgate_db

log = logging.getLogger(__name__)

BINANCE_CMS = (
  "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query?type=1&catalogId={catalog}&pageNo={page}"
  "&pageSize=20"
)
BINANCE_CATALOGS = {161: "binance_delist", 49: "binance_news"}
UPBIT_NOTICES = "https://api-manager.upbit.com/api/v1/announcements?os=web&page={page}&per_page=20&category=trade"
OKX_DELISTINGS = "https://www.okx.com/api/v5/support/announcements?annType=announcements-delistings&page={page}"
LOCK_KINDS = {0: "", 1: "warn", 2: "tag", 3: "delist", 4: "hack"}  # higher wins
LLAMA_HACKS = "https://api.llama.fi/hacks"
LLAMA_CHAINS = "https://api.llama.fi/v2/chains"
LLAMA_PROTOCOLS = "https://api.llama.fi/protocols"
HACK_DAYS = 7  # tested window: next UTC day open -> +7 days
HACK_BUSY = 50  # chains with more hacks than this are too big for one hack to move their token
HACK_POLL_SECS = 900
HACK_SKIP = {"WBTC", "WETH", "DAI", "UST", "USTC", "USDD", "PYUSD", "USDE", "FRAX", "-"}
ANN_SKIP = {
  "USD",
  "USDT",
  "USDC",
  "BUSD",
  "TUSD",
  "FDUSD",
  "USDP",
  "DAI",
  "BNB",
  "BTC",
  "ETH",
  "EUR",
  "GBP",
  "AUD",
  "TRY",
  "BRL",
  "UAH",
  "KRW",
  "ID",
}


def btcgate_ann_get(url: str, timeout: int = 20):
  """get json, backs off on 429, None on failure"""
  for attempt in range(3):
    try:
      request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
      with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())
    except urllib.error.HTTPError as e:
      if e.code != 429:
        return None
      time.sleep(30)
    except Exception:  # noqa: BLE001
      time.sleep(2 * (attempt + 1))
  return None


def btcgate_ann_fetch_binance(catalog: int, pages: int = 1, stop_before: pd.Timestamp | None = None) -> list[dict]:
  """161 = delisting, 49 = latest news (monitoring tags). newest first, stops at stop_before"""
  rows = []
  for page in range(1, pages + 1):
    response = btcgate_ann_get(BINANCE_CMS.format(catalog=catalog, page=page))
    data = (response or {}).get("data", {}) or {}
    articles = data["catalogs"][0]["articles"] if data.get("catalogs") else []
    if not articles:
      break
    for article in articles:
      rows.append(
        {
          "src": BINANCE_CATALOGS[catalog],
          "id": str(article.get("code") or article.get("id")),
          "t": int(article["releaseDate"]),
          "title": article["title"],
        }
      )
    oldest_ms = min(int(article["releaseDate"]) for article in articles)
    if stop_before is not None and oldest_ms < stop_before.value // 10**6:
      break
    time.sleep(0.4)
  return rows


def btcgate_ann_fetch_upbit(pages: int = 1, stop_before: pd.Timestamp | None = None, pause: float = 4.0) -> list[dict]:
  """upbit trade notices (kst times -> utc ms). upbit rate limits hard, hence the pause"""
  rows = []
  for page in range(1, pages + 1):
    response = btcgate_ann_get(UPBIT_NOTICES.format(page=page))
    notices = ((response or {}).get("data") or {}).get("notices") or []
    if not notices:
      break
    for notice in notices:
      released = pd.Timestamp(notice["first_listed_at"]).tz_convert("UTC")
      rows.append(
        {"src": "upbit", "id": str(notice["id"]), "t": int(released.value // 10**6), "title": notice["title"]}
      )
    if stop_before is not None and min(row["t"] for row in rows[-len(notices) :]) < stop_before.value // 10**6:
      break
    time.sleep(pause)
  return rows


def btcgate_ann_fetch_okx(pages: int = 1, stop_before: pd.Timestamp | None = None) -> list[dict]:
  """okx delisting announcements, newest first (the api only keeps about 2 years)"""
  rows = []
  for page in range(1, pages + 1):
    data = (btcgate_ann_get(OKX_DELISTINGS.format(page=page)) or {}).get("data") or []
    items = data[0].get("details") or [] if data else []
    if not items:
      break
    rows += [
      {"src": "okx_delist", "id": str(item.get("url") or item["pTime"]), "t": int(item["pTime"]), "title": item["title"]}
      for item in items
    ]
    if stop_before is not None and min(int(item["pTime"]) for item in items) < stop_before.value // 10**6:
      break
    time.sleep(0.4)
  return rows


VENUE_POLL_SECS = 900  # the other venues' delisting notices: information only, never a lock (untested)
ZENDESK = "https://{host}/api/v2/help_center/en-us/articles.json?per_page=100&sort_by=created_at&sort_order=desc&page={page}"
VENUES = ("bybit_delist", "kucoin_delist", "bitget_delist", "htx_delist", "bitmart_delist", "bitvavo_delist", "kraken_status",
          "bybit_st", "bybit_perp_delist", "mexc_st")
FLAGS = ("bybit_st", "bybit_perp_delist", "mexc_st")  # exchange warning flags read from instrument lists, not announcements
DELIST_WORDS = re.compile(r"delist|discontinu|cease|remov\w* .*(token|trading|pair)", re.I)
VENUE_NOISE = {"UTC", "HTX", "BYBIT", "KUCOIN", "BITGET", "BITMART", "BITVAVO", "KRAKEN", "ST", "PERP", "SPOT", "EUR", "GBP", "CHF", "AUD", "CAD", "JPY"}
VENUE_SKIP = re.compile(r"margin|earn\b|lending|loan|copy trad|trading bot|delay|postpone|convert|staking", re.I)


def _since_ms(since: pd.Timestamp | None) -> int:
  return since.value // 10**6 if since is not None else 0


def btcgate_ann_fetch_venue(src: str, pages: int, since: pd.Timestamp | None) -> list[dict]:
  """one venue's delisting notices, newest first, back to `since` on a first run (rows: src, id, t ms, title)"""
  rows, stop = [], _since_ms(since)
  for page in range(1, pages + 1):
    if src == "bybit_delist":
      data = btcgate_ann_get(f"https://api.bybit.com/v5/announcements/index?locale=en-US&type=delistings&limit=50&page={page}")
      items = [(item["url"], item["dateTimestamp"], item["title"]) for item in ((data or {}).get("result") or {}).get("list") or []]
    elif src == "kucoin_delist":
      data = btcgate_ann_get("https://api.kucoin.com/api/v3/announcements?annType=delistings&pageSize=50&lang=en_US"
                             f"&currentPage={page}&startTime={stop or 1577836800000}")
      items = [(item["annId"], item["cTime"], item["annTitle"]) for item in ((data or {}).get("data") or {}).get("items") or []]
    elif src == "bitget_delist":  # the api keeps about a month: recorded from now on
      data = btcgate_ann_get("https://api.bitget.com/api/v2/public/annoucements?language=en_US&annType=symbol_delisting") if page == 1 else None
      items = [(item["annId"], item["cTime"], item["annTitle"]) for item in (data or {}).get("data") or []]
    elif src == "htx_delist":  # all notices: keep the delisting titles
      data = btcgate_ann_get("https://www.htx.com/-/x/support/public/getList/v2?language=en-us&limit=50"
                             f"&oneLevelId=360000031902&twoLevelId=360000039481&page={page}")
      items = [(item.get("id") or f"{item['showTime']}|{item['title']}", item["showTime"], item["title"]) for item in ((data or {}).get("data") or {}).get("list") or []]
    elif src in ("bitmart_delist", "bitvavo_delist"):
      host = {"bitmart_delist": "bitmart.zendesk.com", "bitvavo_delist": "bitvavo.zendesk.com"}[src]
      data = btcgate_ann_get(ZENDESK.format(host=host, page=page))
      items = [(item["id"], int(pd.Timestamp(item["created_at"]).value // 10**6), item["title"]) for item in (data or {}).get("articles") or []]
    else:
      return rows
    if not items:
      break
    rows += [{"src": src, "id": str(item_id), "t": int(timestamp), "title": title} for item_id, timestamp, title in items
             if src in ("bybit_delist", "kucoin_delist", "bitget_delist") or DELIST_WORDS.search(title)]
    if min(int(timestamp) for _, timestamp, _ in items) < stop or not stop:
      break
    time.sleep(0.4)
  return rows


def btcgate_ann_fetch_kraken() -> list[dict]:
  """kraken posts no delisting feed: a market switching to cancel_only (wind-down before removal) is the event"""
  pairs = ((btcgate_ann_get("https://api.kraken.com/0/public/AssetPairs") or {}).get("result")) or {}
  now = int(time.time() * 1000)
  return [{"src": "kraken_status", "id": f"{name}|{info.get('status')}", "t": now, "title": f"Kraken {info.get('wsname', name)} {info.get('status')}"}
          for name, info in pairs.items() if info.get("status") == "cancel_only"]


def btcgate_ann_fetch_flags(src: str, first_run: bool) -> list[dict]:
  """warning flags straight from the instrument lists, coin = the api's base asset (no title parsing). id = coin|flag,
  so each flag is recorded once, at the first poll that sees it; the first run marks flags that were already set"""
  now, rows = int(time.time() * 1000), []
  before = " (already flagged when recording started)" if first_run else ""
  if src == "bybit_st":
    items = ((btcgate_ann_get("https://api.bybit.com/v5/market/instruments-info?category=spot") or {}).get("result") or {}).get("list") or []
    rows = [{"src": src, "id": f"{item['baseCoin']}|st", "t": now, "title": f"Bybit ST warning ({item['baseCoin']}){before}"}
            for item in items if item.get("stTag") == "1" and item.get("quoteCoin") == "USDT"]
  elif src == "bybit_perp_delist":
    items = ((btcgate_ann_get("https://api.bybit.com/v5/market/instruments-info?category=linear&limit=1000") or {}).get("result") or {}).get("list") or []
    for item in items:
      when = int(item.get("deliveryTime") or 0)
      if when and item.get("contractType") == "LinearPerpetual":
        day = pd.Timestamp(when, unit="ms", tz="UTC")
        rows.append({"src": src, "id": f"{item['baseCoin']}|{when}", "t": now, "title": f"Bybit perpetual delisting ({item['baseCoin']}) {day:%d %b %Y}{before}"})
  elif src == "mexc_st":
    items = (btcgate_ann_get("https://api.mexc.com/api/v3/exchangeInfo", 60) or {}).get("symbols") or []
    rows = [{"src": src, "id": f"{item['baseAsset']}|st", "t": now, "title": f"MEXC ST warning ({item['baseAsset']}){before}"}
            for item in items if item.get("st") and item.get("quoteAsset") == "USDT"]
  return rows


def btcgate_ann_sync_venues(db_path: str, archived: pd.DataFrame, since: pd.Timestamp, flags: bool = True) -> int:
  """every VENUE_POLL_SECS: each venue's newest page, or its history back to `since` on the first run"""
  n_new = 0
  for src in VENUES:
    if src in FLAGS and not flags:
      continue
    if time.time() - btcgate_ann_last_fetch(db_path, src) < VENUE_POLL_SECS:
      continue
    first_run = not (archived["src"] == src).any()
    try:
      if src == "kraken_status":
        rows = btcgate_ann_fetch_kraken()
      elif src in FLAGS:
        rows = btcgate_ann_fetch_flags(src, first_run)
      else:
        rows = btcgate_ann_fetch_venue(src, 400 if first_run else 1, since if first_run else None)
    except Exception:  # noqa: BLE001  one venue changing its api never stops the others
      log.warning(f"BTCGate announcements: {src} fetch failed")
      continue
    n_new += btcgate_ann_archive(db_path, rows)
    btcgate_ann_mark(db_path, src)
  return n_new


def btcgate_ann_tickers(title: str) -> list[str]:
  """coins named in a title: (XXX), XXXUSDT, or the caps list before ' on yyyy-mm-dd'"""
  body = re.sub(r"\bon \d{4}-\d{2}-\d{2}.*", "", title)
  found = (
    re.findall(r"\(([A-Z0-9]{2,12})\)", body)
    or re.findall(r"\b(?:1000)?([A-Z0-9]{2,15})USDT\b", body)
    or re.findall(r"\b[A-Z0-9]{2,12}\b", body)
  )
  out = []
  for ticker in found:
    ticker = re.sub(r"^1000+", "", ticker)
    if ticker not in ANN_SKIP and ticker not in out and not ticker.isdigit():
      out.append(ticker)
  return out


def btcgate_ann_fetch_hacks() -> list[dict]:
  """every defillama hack as a row for the archive. title = chains|token|name (token only for a single chain), t = its UTC day.
  a hacked protocol with its own token also gets a defillama_hack_own row: chains|own token|name"""
  hacks, chains = btcgate_ann_get(LLAMA_HACKS, 60), btcgate_ann_get(LLAMA_CHAINS, 60)
  if not hacks or not chains:
    return []
  token = {chain["name"]: (chain.get("tokenSymbol") or "").upper() for chain in chains}
  own = {str(protocol.get("id")): (protocol.get("symbol") or "").upper() for protocol in btcgate_ann_get(LLAMA_PROTOCOLS, 120) or []}
  rows = []
  for hack in hacks:
    hack_chains = [str(chain).replace(",", " ").replace("|", "/") for chain in (hack.get("chain") or [])]
    name = str(hack.get("name", "")).replace("|", "/")
    coin = token.get(hack["chain"][0], "") if len(hack_chains) == 1 else ""
    row = {"id": f"{hack['date']}|{name}|{','.join(hack_chains)}", "t": int(hack["date"]) * 1000}
    rows.append({"src": "defillama_hack", **row, "title": f"{','.join(hack_chains)}|{coin}|{name}"})
    sym = own.get(str(hack.get("defillamaId")), "")
    if sym and sym != "-":
      rows.append({"src": "defillama_hack_own", **row, "title": f"{','.join(hack_chains)}|{sym}|{name}"})
  return rows


def btcgate_ann_parse(articles: pd.DataFrame | list[dict]) -> pd.DataFrame:
  """articles -> events (t, coin, kind, action). only the types tested: binance delist, monitoring tag, upbit warning,
  and a hack on a small chain: its native token is locked from the next UTC day for 7 days. the hacked protocol's own token
  is locked the same way on any chain (lab hacks D-own: +7d -6.5 % vs -2.1 % holdout, -7.7 % vs -1.9 % on unseen coins)"""
  rows = []
  frame = pd.DataFrame(articles)
  hacks = frame[frame["src"] == "defillama_hack"] if len(frame) else frame
  if len(hacks):
    chain = hacks["title"].str.split("|").str[0]
    counts = chain.str.split(",").explode().value_counts()  # busy = over every hack, multi-chain ones too
    for article, chains in zip(hacks.itertuples(index=False), chain, strict=True):
      _, coin, name = article.title.split("|", 2)
      if "," in chains or not chains or counts[chains] > HACK_BUSY or not coin or coin in ANN_SKIP or coin in HACK_SKIP:
        continue
      start = pd.Timestamp(int(article.t), unit="ms", tz="UTC").normalize() + pd.Timedelta(days=1)
      rows.append((start, coin, "hack", "on", article.src, f"{name} hack on {chains}"))
      rows.append((start + pd.Timedelta(days=HACK_DAYS), coin, "hack", "off", article.src, f"{name} hack on {chains}"))
  for article in frame[frame["src"] == "defillama_hack_own"].itertuples(index=False) if len(frame) else []:
    chains, coin, name = article.title.split("|", 2)
    if not coin or coin in ANN_SKIP or coin in HACK_SKIP:
      continue
    start = pd.Timestamp(int(article.t), unit="ms", tz="UTC").normalize() + pd.Timedelta(days=1)
    rows.append((start, coin, "hack", "on", article.src, f"{name} hack (own token)"))
    rows.append((start + pd.Timedelta(days=HACK_DAYS), coin, "hack", "off", article.src, f"{name} hack (own token)"))
  for article in frame[~frame["src"].isin(["defillama_hack", "defillama_hack_own"])].itertuples(index=False) if len(frame) else []:
    title = article.title.replace("유의종목", "유의 종목")
    kind, action = None, "on"
    # a coin delisting only. "Binance Futures Will Delist <X> ... Contract" removes one futures contract while the coin
    # keeps trading: 92 of 186 such notices 2022-26, with no delisting move (lab overnight_0929, item 4d/4e)
    if article.src == "binance_delist" and re.match(r"Binance Will Delist", title):
      kind = "delist"
    elif article.src == "binance_news" and re.search(r"monitoring tag", title, re.I):
      kind, action = "tag", ("off" if re.search(r"remov", title, re.I) else "on")
    elif article.src == "upbit" and "유의 종목 지정" in title:
      kind, action = "warn", ("off" if "해제" in title else "on")
    elif article.src == "okx_delist":
      # spot coin delistings only, coins named in the title ("several / selected" titles name none)
      spot = re.search(r"to delist (.+?) spot trading pairs?", title, re.I)
      if spot and not re.search(r"several|selected", spot.group(1), re.I):
        kind, title = "okx_delist", spot.group(1)
    elif article.src in ("bybit_st", "mexc_st"):
      kind = "venue_st"  # exchange warning flag: information only, not in LOCK_KINDS
    elif article.src == "news_exploit":
      coins = [ticker for ticker in title.split("|", 1)[0].split(",") if ticker]
      released = pd.Timestamp(int(article.t), unit="ms", tz="UTC")
      rows += [(released, coin, "exploit_news", "on", article.src, title.split("|")[1]) for coin in coins]
      continue
    elif article.src in VENUES and not VENUE_SKIP.search(title):
      kind = "venue_perp" if re.search(r"perpetual|futures|contract", title, re.I) else "venue_delist"
    if kind:
      released = pd.Timestamp(int(article.t), unit="ms", tz="UTC")
      coins = btcgate_ann_tickers(re.sub(r"\d{1,2}:\d{2}\s*(AM|PM)?", " ", title, flags=re.I) if article.src in VENUES else title)
      if article.src in VENUES:  # venue notices: drop exchange names and contract suffixes ("IPPERP" -> "IP")
        coins = list(dict.fromkeys(re.sub(r"(?<=.{2})PERP$", "", ticker) for ticker in coins if ticker not in VENUE_NOISE))
      rows += [(released, coin, kind, action, article.src, article.title) for coin in coins]
  events = pd.DataFrame(rows, columns=["t", "coin", "kind", "action", "src", "title"])
  return events.sort_values("t", kind="stable").reset_index(drop=True)


def btcgate_ann_archive(db_path: str, rows: list[dict]) -> int:
  """save raw articles to table announcements (kept forever), returns how many were new"""
  now = str(pd.Timestamp.now(tz="UTC"))
  with btcgate_db(db_path) as con:
    con.execute(
      "create table if not exists announcements (src text, id text, t int, title text, fetched text, primary key (src, id))"
    )
    before = con.total_changes
    con.executemany(
      "insert or ignore into announcements values (?,?,?,?,?)",
      [(row["src"], row["id"], row["t"], row["title"], now) for row in rows],
    )
    return con.total_changes - before


def btcgate_ann_load(db_path: str) -> pd.DataFrame:
  """raw articles back from the db"""
  try:
    with btcgate_db(db_path) as con:
      return pd.read_sql("select src, id, t, title from announcements order by t", con)
  except Exception:  # noqa: BLE001
    return pd.DataFrame(columns=["src", "id", "t", "title"])


def btcgate_ann_sync(
  db_path: str, upbit: bool = True, since: str = "2022-01-01", hacks: bool = True, okx: bool = True, venues: bool = True,
  flags: bool = True,
) -> int:
  """first run pulls history back to `since` (delists 2022+, monitoring tags 2023-10+), later only page 1 (+2 if all new).
  hacks: the whole defillama list (no paging) at most every 15 minutes"""
  archived = btcgate_ann_load(db_path)
  n_new = 0
  if hacks and time.time() - btcgate_ann_last_fetch(db_path, "defillama_hack") >= HACK_POLL_SECS:
    rows = btcgate_ann_fetch_hacks()
    n_new += btcgate_ann_archive(db_path, rows)
    if rows:
      btcgate_ann_mark(db_path, "defillama_hack")
  history_start = pd.Timestamp(since, tz="UTC")
  sources = list(BINANCE_CATALOGS.items()) + ([(None, "upbit")] if upbit else []) + ([("okx", "okx_delist")] if okx else [])
  for catalog, name in sources:
    first_run = not (archived["src"] == name).any()
    rows = btcgate_ann_fetch(catalog, 400 if first_run else 1, history_start if first_run else None)
    added = btcgate_ann_archive(db_path, rows)
    if not first_run and rows and added == len(rows):  # a whole page was new, grab the next one too
      added += btcgate_ann_archive(db_path, btcgate_ann_fetch(catalog, 2, None))
    n_new += added
  if venues:
    n_new += btcgate_ann_sync_venues(db_path, archived, history_start, flags)
  return n_new


def btcgate_ann_last_fetch(db_path: str, src: str) -> float:
  """unix time of the last successful fetch of a source, 0 if never"""
  try:
    with btcgate_db(db_path) as con:
      row = con.execute("select at from ann_polls where src = ?", (src,)).fetchone()
      return float(row[0]) if row else 0.0
  except Exception:  # noqa: BLE001
    return 0.0


def btcgate_ann_mark(db_path: str, src: str) -> None:
  with btcgate_db(db_path) as con:
    con.execute("create table if not exists ann_polls (src text primary key, at real)")
    con.execute("insert or replace into ann_polls values (?, ?)", (src, time.time()))


def btcgate_ann_fetch(catalog: int | str | None, pages: int, stop_before: pd.Timestamp | None) -> list[dict]:
  """binance catalog, upbit when catalog is None, okx when catalog is "okx" """
  if catalog is None:
    return btcgate_ann_fetch_upbit(pages, stop_before)
  if catalog == "okx":
    return btcgate_ann_fetch_okx(pages, stop_before)
  return btcgate_ann_fetch_binance(catalog, pages, stop_before)


def btcgate_ann_flag(
  dates: pd.Series, coin: str, events: pd.DataFrame, tf_minutes: int = 5, lag_secs: int = 60, prefix: str = "btcgate_"
) -> pd.DataFrame:
  """lock state at each candle's close, only events published lag_secs before it (a poll can't be faster)"""
  coin = re.sub(r"^1000+", "", coin.upper())
  candle_open = pd.DatetimeIndex(pd.to_datetime(dates, utc=True))
  cutoff_ns = (  # ns on both sides, event times arrive in ms
    (candle_open + pd.Timedelta(minutes=tf_minutes) - pd.Timedelta(seconds=lag_secs)).as_unit("ns").asi8
  )
  lock_kind = np.zeros(len(candle_open), dtype="int8")
  coin_events = events[events["coin"] == coin] if len(events) else events
  for code, name in LOCK_KINDS.items():
    kind_events = coin_events[coin_events["kind"] == name] if code and len(coin_events) else None
    if kind_events is None or not len(kind_events):
      continue
    event_ns = pd.DatetimeIndex(kind_events["t"]).as_unit("ns").asi8
    turns_on = (kind_events["action"] == "on").to_numpy()
    last = np.searchsorted(event_ns, cutoff_ns, side="right") - 1  # last event at or before each cutoff
    locked = np.where(last >= 0, turns_on[np.maximum(last, 0)], False)
    lock_kind = np.where(locked & (code > lock_kind), code, lock_kind).astype("int8")
  return pd.DataFrame(
    {prefix + "lock": (lock_kind > 0).astype("int8"), prefix + "lock_kind": lock_kind},
    index=dates.index if hasattr(dates, "index") else None,
  )


def btcgate_ann_locks(events: pd.DataFrame, now: pd.Timestamp | None = None) -> dict[str, tuple[str, pd.Timestamp]]:
  """coins locked right now -> (kind, since). hack beats delist beats tag beats warn"""
  now = now or pd.Timestamp.now(tz="UTC")
  active: dict[tuple[str, str], pd.Timestamp] = {}
  rank = {name: code for code, name in LOCK_KINDS.items()}
  for event in events[(events["t"] <= now) & events["kind"].isin(list(rank))].itertuples(index=False):
    if event.action == "on":
      active.setdefault((event.coin, event.kind), event.t)
    else:
      active.pop((event.coin, event.kind), None)
  out: dict[str, tuple[str, pd.Timestamp]] = {}
  for (coin, kind), since in active.items():
    if coin not in out or rank[kind] > rank[out[coin][0]]:
      out[coin] = (kind, since)
  return out
