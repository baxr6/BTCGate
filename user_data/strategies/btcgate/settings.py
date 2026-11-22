"""btcgate settings: one section per module, defaults here, the json (user_data/btcgate_config/btcgate.json) only overrides

load it in any bot config with "add_config_files": ["btcgate_config/btcgate.json"]. keys (coinalyze) go in a private file of their own
or the COINALYZE_API_KEY env var, never in btcgate.json. the old flat keys (flow_taker, test_signals, ...) are still
read for one release.
"""

from __future__ import annotations

import copy

DEFAULTS = {
  "trend": {"enabled": True},
  "turbulence": {"enabled": True, "rolling": True},
  "flow": {
    "liquidations": True,
    "crowd": True,
    "taker": True,
    "oi": False,
    "source": "coinalyze",
    "coinalyze_exchanges": None,
    "coinalyze_api_key": None,
    "funding_history": True,
    "funding_history_days": 200,
  },
  "fast": {"enabled": True, "vol_z": 3.0, "vol_days": 25, "oi": True, "oi_z": 3.0, "oi_days": 30, "dir": True},
  # locks are bearish news: block new longs, keep open trades (the exit was 3 saves / 1 cost on 4 trades, unproven)
  "announcements": {
    "enabled": True,
    "poll_secs": 60,
    "upbit": True,
    "hacks": True,
    "flags": True,  # bybit / mexc warning flags from the instrument lists (information only)
    "exploit_news": True,  # crypto news headlines about exploits, matched to coins (information only)
    "news_poll_secs": 300,
    "block_longs": True,
    "block_shorts": False,
    "exit_longs": False,
    "exit_shorts": False,
  },
  # where signals are measured: "binance" (public data, what the research used; pairs not on binance fall back to the
  # bot's exchange) or "exchange". trading always stays on the bot's exchange
  "source": {"signals": "binance"},
  "footprint": {"enabled": True, "contested_cut": 0.0764, "forced": True},
  "liquidations": {"record": True, "okx": True, "gate": True},  # okx / gate: all symbols, whatever the bot trades
  "dvol": {"enabled": True, "currency": "BTC", "hours": 6, "jump": 0.05},
  "calendar": {"fomc": True, "us_open": True, "unlocks": True, "unlock_min": 0.05},
  "risk": {"enabled": True},
  "scanner": {"enabled": True, "every_minutes": 30, "recovery_hour_utc": 22, "buyback": True},  # telegram coin scan, only new coins; recovery list daily; buyback = holder revenue line
  # book concentration (/book, hourly row, alert): this bot's own open trades, plus bots that don't load btcgate read
  # through their REST api (GET /api/v1/status only): {"name", "config": that bot's config file(s), "host": its container}
  # takes the login from the bot's own config; {"name", "url", "user", "password"} as given. 0 = that alert off
  "book": {"enabled": True, "every_minutes": 60, "bots": [], "max_swing_usd": 0, "min_bets": 0, "alert_hours": 6},
  "calls": {"enabled": True, "expire_hours": 24, "pending_hours": 4, "random_n": 50},  # your own /call trades, scored  # btcgate_risk_prob: needs fast (volume), dvol and calendar us_open
  "efficacy": {"enabled": True},
  "hl_archive": {"enabled": True},
  "probes": {"enabled": True},
  "ledger": {"test_signals": False, "test_trades": False},
  # telegram alerts for a watch list (empty coins = every pair the bot watches). token + chat_id belong in a secret
  # config file of your own. signals: forced_dump, forced_squeeze, catchup, lock
  "alerts": {
    "enabled": False,
    "telegram_token": "",
    "chat_id": "",
    "coins": [],
    "signals": ["forced_dump", "catchup", "lock"],
    "cooldown_min": 60,
    "keyboard": [["/coin", "/watch", "/unwatch"], ["/watching", "/locks", "/help"]],  # button rows
  },
}

# old flat key -> (section, key)
LEGACY = {
  "trend": ("trend", "enabled"),
  "rolling_turbulence": ("turbulence", "rolling"),
  "hourly_turbulence": ("turbulence", "rolling"),
  "flow_liquidations": ("flow", "liquidations"),
  "flow_crowd": ("flow", "crowd"),
  "flow_taker": ("flow", "taker"),
  "flow_oi": ("flow", "oi"),
  "flow_source": ("flow", "source"),
  "coinalyze_exchanges": ("flow", "coinalyze_exchanges"),
  "coinalyze_api_key": ("flow", "coinalyze_api_key"),
  "funding_history": ("flow", "funding_history"),
  "funding_history_days": ("flow", "funding_history_days"),
  "fomc": ("calendar", "fomc"),
  "efficacy": ("efficacy", "enabled"),
  "hl_archive": ("hl_archive", "enabled"),
  "probe_trades": ("probes", "enabled"),
  "test_signals": ("ledger", "test_signals"),
  "test_trades": ("ledger", "test_trades"),
}


def btcgate_settings(raw: dict | None) -> tuple[dict, list[str]]:
  """the bot config's "btcgate" block -> (full settings, keys it didn't know). sections win over old flat keys"""
  out = copy.deepcopy(DEFAULTS)
  unknown = []
  raw = raw or {}
  for key, value in raw.items():  # old flat keys first
    if key in LEGACY and not (key in DEFAULTS and isinstance(value, dict)):
      section, name = LEGACY[key]
      out[section][name] = value
  for key, value in raw.items():  # then sections
    if key not in DEFAULTS:
      if key not in LEGACY:
        unknown.append(key)
      continue
    if isinstance(value, bool):  # "fast": false switches a whole module
      if "enabled" in out[key]:
        out[key]["enabled"] = value
      else:
        unknown.append(key)
    elif isinstance(value, dict):
      for name, setting in value.items():
        if name in out[key]:
          out[key][name] = setting
        else:
          unknown.append(f"{key}.{name}")
    elif key not in LEGACY:
      unknown.append(key)
  return out, unknown
