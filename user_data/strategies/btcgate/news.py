"""exploit news: crypto news headlines about hacks and exploits, matched to coins by name. Information only, never a lock
(an exploit-by-name lock would need its own test). CoinDesk had the 01/10 NEAR Intents exploit at 14:18 UTC, the minute
it happened; DeFiLlama's hack list had it at 18:11 under BSC."""

from __future__ import annotations

import logging
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from .announcements import LLAMA_CHAINS, LLAMA_PROTOCOLS, btcgate_ann_archive, btcgate_ann_get

log = logging.getLogger(__name__)

FEEDS = {  # public RSS, checked 02/10 (The Block refuses scripts)
  "coindesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
  "decrypt": "https://decrypt.co/feed",
  "cointelegraph": "https://cointelegraph.com/rss",
  "rekt": "https://rekt.news/rss/feed.xml",
}
EXPLOIT = re.compile(r"\b(exploit\w*|hack(ed|s|er|ers)?|drain(ed|s)?|attack(ed|er|ers)?|breach(ed|es)?|stolen|compromis\w*|"
                     r"vulnerab\w*|rug ?pull\w*)\b", re.I)
# ticker-looking words in headlines that are not coins
UPPER_SKIP = {"THE", "AND", "FOR", "USD", "CEO", "CFO", "SEC", "ETF", "ETFS", "DAO", "NFT", "NFTS", "API", "DEX", "CEX", "TVL",
              "USDT", "USDC", "FBI", "DOJ", "IRS", "IPO", "AML", "KYC", "OTC", "ATH", "APR", "APY", "FUD", "RWA", "BTC", "ETH",
              "UTC", "NEW", "TOP", "WAR", "RUG", "TAX", "LAW", "BAN", "ALL", "ONE", "OUT", "BIG", "HOT", "GAS", "AI"}
# names that are ordinary words: only matched in capitals (NEAR in "NEAR Intents", never "near-record")
COMMON = {"near", "base", "one", "gas", "link", "sun", "maker", "compound", "balancer", "curve", "flow", "core", "pulse",
          "sonic", "story", "mode", "scroll", "blast", "venus", "ref", "harmony", "mantle", "celo", "zora", "orca"}
# big chains: an app hack on them does not move their token (as HACK_BUSY for the DeFiLlama lock), never matched by name
BIG_CHAINS = {"Ethereum", "Bitcoin", "Solana", "BSC", "Binance", "Arbitrum", "Polygon", "Avalanche", "Optimism", "Tron", "Base",
              "Sui", "Aptos", "TON", "Hyperliquid", "Hyperliquid L1"}
FEED_SECS = 20


def btcgate_news_parse(xml_text: str, feed: str) -> list[dict]:
  """rss -> items (feed, link, title, t ms); items without a date are skipped"""
  out = []
  for item in ET.fromstring(xml_text).iter("item"):
    title, link, date = ((item.findtext(field) or "").strip() for field in ("title", "link", "pubDate"))
    try:
      timestamp = int(parsedate_to_datetime(date).timestamp() * 1000)
    except (TypeError, ValueError):
      continue
    if title and link:
      out.append({"feed": feed, "link": link, "title": title, "t": timestamp})
  return out


def btcgate_news_names() -> dict[str, str]:
  """chain and protocol names -> token symbol (DeFiLlama), longest names first so 'NEAR Intents' style phrases win"""
  names: dict[str, str] = {}
  for chain in btcgate_ann_get(LLAMA_CHAINS, 60) or []:
    if chain.get("tokenSymbol") and chain.get("name"):
      names[chain["name"]] = chain["tokenSymbol"].upper()
  for proto in btcgate_ann_get(LLAMA_PROTOCOLS, 120) or []:
    sym = (proto.get("symbol") or "").upper()
    if proto.get("name") and sym and sym != "-":
      names.setdefault(proto["name"], sym)
  return dict(sorted(names.items(), key=lambda item: -len(item[0])))


def btcgate_news_coins(title: str, symbols: set[str], names: dict[str, str]) -> list[str]:
  """coins a headline names: a ticker in capitals, or a chain / protocol name (ordinary words only in capitals).
  Only coins in `symbols` (the exchange's markets) are returned"""
  found = []
  for word in re.findall(r"\b[A-Z][A-Z0-9]{2,11}\b", title):
    if word in symbols and word not in UPPER_SKIP:
      found.append(word)
  for name, sym in names.items():
    if len(name) < 3 or sym not in symbols or name in BIG_CHAINS:
      continue
    if name.lower() in COMMON:
      hit = re.search(rf"\b{re.escape(name.upper())}\b", title)
    else:
      hit = re.search(rf"\b{re.escape(name)}\b", title)
      if not hit and " " in name:  # first word in capitals or title case: 'NEAR Intents' = 'Near Intents'
        first, rest = name.split(" ", 1)
        hit = any(re.search(rf"\b{re.escape(f'{variant} {rest}')}\b", title) for variant in {first.upper(), first.title()})
    if hit:
      found.append(sym)
  return list(dict.fromkeys(found))


def btcgate_news_rows(items: list[dict], symbols: set[str], names: dict[str, str]) -> list[dict]:
  """exploit headlines -> announcement rows (src news_exploit, title 'COINS|headline|feed'); unmatched ones keep no coin"""
  rows = []
  for item in items:
    if EXPLOIT.search(item["title"]):
      coins = btcgate_news_coins(item["title"], symbols, names)
      rows.append({"src": "news_exploit", "id": item["link"], "t": item["t"], "title": f"{','.join(coins)}|{item['title']}|{item['feed']}"})
  return rows


def btcgate_news_fetch(feed: str, url: str) -> list[dict]:
  req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 BTCGate"})
  with urllib.request.urlopen(req, timeout=FEED_SECS) as response:
    return btcgate_news_parse(response.read().decode("utf-8", "replace"), feed)


def btcgate_news_sync(db_path: str, symbols: set[str], names: dict[str, str]) -> list[dict]:
  """fetch every feed, archive the exploit headlines, return the new rows (a feed failing never stops the others)"""
  items = []
  for feed, url in FEEDS.items():
    try:
      items += btcgate_news_fetch(feed, url)
    except Exception as e:  # noqa: BLE001
      log.warning(f"BTCGate news: {feed} failed ({type(e).__name__})")
  rows = btcgate_news_rows(items, symbols, names)
  new = []
  for row in rows:  # archive one at a time so we know which ones are new
    if btcgate_ann_archive(db_path, [row]):
      new.append(row)
      log.info(f"BTCGate news: {row['title'][:160]} (published {time.strftime('%H:%M', time.gmtime(row['t'] / 1000))} UTC, "
               f"seen {(time.time() * 1000 - row['t']) / 60000:.0f} min later)")
  return new
