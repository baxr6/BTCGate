"""telegram alerts for a watch list of coins: the moments BTCGate can say something about, sent to a chat of your own.
risk information, not trade advice. each alert states how strong the evidence behind it is"""

from __future__ import annotations

import html
import json
import logging
import threading
import time
import urllib.parse
import urllib.request

log = logging.getLogger(__name__)
TELEGRAM_SEND = "https://api.telegram.org/bot{token}/sendMessage"

# signal -> (headline, what it means, evidence)
ALERTS = {
  "forced_dump": (
    "🟢 forced dump",
    "a sharp drop made while positions were forced out (open interest draining). these tend to snap back within the hour",
    "passed its pre-registered test, small edge (about +9 bp more reversal than other drops)",
  ),
  "forced_squeeze": (
    "🔴 forced squeeze",
    "a sharp rise made while shorts were forced out. these tend to fade within the hour",
    "passed its pre-registered test, small edge",
  ),
  "catchup": (
    "🟢 catch-up",
    "BTC is rising and this coin has lagged it; its first volume spike in 24 h. leans up over the next days",
    "up about 58 % of the time vs 50 %, confirmed on 638 unseen coins",
  ),
  "lock": (
    "⛔ lock",
    "exchange news against the coin ({kind}). locked coins tend to keep falling: avoid adding longs",
    "delisting / monitoring tag / small-chain hack confirmed out of sample; Upbit warning small sample",
  ),
}


def btcgate_alert_text(signal: str, pair: str, price: float | None = None, kind: str = "") -> str:
  """telegram html: bold headline, what it means, how strong the evidence is"""
  headline, meaning, evidence = ALERTS[signal]
  coin = html.escape(pair.split("/")[0])
  price_text = f"  {price:.6g}" if price else ""
  return (
    f"<b>{headline}: {coin}</b>{price_text}\n\n{html.escape(meaning.format(kind=kind))}\n\n"
    f"📚 <i>evidence: {html.escape(evidence)}</i>\n<i>BTCGate risk info, not advice</i>"
  )


class BTCGateAlerts:
  """sends at most one alert per coin and signal per cooldown. sending runs in a thread and never raises"""

  def __init__(self, cfg: dict):
    self.token, self.chat = cfg.get("telegram_token") or "", str(cfg.get("chat_id") or "")
    self.coins = {coin.upper() for coin in cfg.get("coins") or []}
    self.signals = set(cfg.get("signals") or [])
    self.cooldown = float(cfg.get("cooldown_min", 60)) * 60
    self.buttons = cfg.get("keyboard") or [["/coin", "/watch", "/unwatch"], ["/watching", "/locks", "/help"]]
    self.on = bool(cfg.get("enabled")) and bool(self.token) and bool(self.chat)
    self.setup = bool(self.token) and not self.chat  # token but no chat id yet: tell whoever writes their chat id
    self._last: dict[tuple[str, str], float] = {}

  def wants(self, pair: str, signal: str) -> bool:
    coin = pair.split("/")[0].upper()
    return self.on and signal in self.signals and (not self.coins or coin in self.coins)

  def alert(self, pair: str, signal: str, price: float | None = None, kind: str = "") -> bool:
    if not self.wants(pair, signal):
      return False
    key, now = (pair, signal), time.time()
    if now - self._last.get(key, 0) < self.cooldown:
      return False
    self._last[key] = now
    text = btcgate_alert_text(signal, pair, price, kind)
    threading.Thread(target=self._send, args=(text,), daemon=True).start()
    return True

  def keyboard(self) -> str:
    """reply keyboard (settings alerts.keyboard): the commands, so nothing needs typing"""
    return json.dumps({"keyboard": self.buttons, "resize_keyboard": True, "is_persistent": True})

  @staticmethod
  def picker(command: str, coins: list[str], page: int = 0, per_page: int = 60) -> str:
    """inline buttons like freqtrade's /forceenter: one per coin, tapping sends '<command> <coin>', paged"""
    chunk = coins[page * per_page : (page + 1) * per_page]
    rows = [[{"text": coin, "callback_data": f"{command} {coin}"} for coin in chunk[i : i + 5]] for i in range(0, len(chunk), 5)]
    nav = []
    if page > 0:
      nav.append({"text": "◀ back", "callback_data": f"{command} PAGE {page - 1}"})
    if (page + 1) * per_page < len(coins):
      nav.append({"text": "more ▶", "callback_data": f"{command} PAGE {page + 1}"})
    return json.dumps({"inline_keyboard": rows + ([nav] if nav else [])})

  def _send(self, text: str, keyboard: bool | str = False, chat: str | None = None) -> None:
    """keyboard: True = the command keyboard, a json string = that markup (e.g. a picker). Longer than telegram's
    4096 characters: sent in parts split at line breaks, the keyboard on the last one"""
    parts = btcgate_split_message(text)
    for part in parts[:-1]:
      self._send_one(part, False, chat)
    self._send_one(parts[-1], keyboard, chat)

  def _send_one(self, text: str, keyboard: bool | str, chat: str | None) -> None:
    fields = {"chat_id": chat or self.chat, "text": text, "parse_mode": "HTML"}
    if keyboard:
      fields["reply_markup"] = keyboard if isinstance(keyboard, str) else self.keyboard()
    data = urllib.parse.urlencode(fields).encode()
    try:
      with urllib.request.urlopen(TELEGRAM_SEND.format(token=self.token), data=data, timeout=20) as response:
        if not json.loads(response.read()).get("ok"):
          log.warning("BTCGate alerts: telegram refused the message")
    except Exception as e:  # noqa: BLE001
      log.warning(f"BTCGate alerts: send failed ({type(e).__name__})")  # never log the url, it holds the token


def btcgate_split_message(text: str, limit: int = 4000) -> list[str]:
  """telegram caps a message at 4096 characters: split at line breaks (a single over-long line is cut)"""
  parts, cur = [], ""
  for line in text.split("\n"):
    while len(line) > limit:
      parts += [cur] if cur else []
      parts.append(line[:limit]); line = line[limit:]; cur = ""
    if cur and len(cur) + 1 + len(line) > limit:
      parts.append(cur); cur = line
    else:
      cur = f"{cur}\n{line}" if cur else line
  return parts + [cur] if cur or not parts else parts


TELEGRAM_UPDATES = "https://api.telegram.org/bot{token}/getUpdates?timeout=25&offset={offset}"
TELEGRAM_ANSWER = "https://api.telegram.org/bot{token}/answerCallbackQuery"
SETUP_REPLY = (
  "👋 <b>BTCGate here.</b> Your chat id is <code>{chat}</code>\n\n"
  "Put it in <code>user_data/btcgate_config/btcgate_secret.json</code>:\n"
  "<code>\"chat_id\": \"{chat}\"</code>\n"
  "then restart the bot. Until then I answer nothing else."
)
HELP = (
  "/coin  pick a coin (or just send its name) for BTCGate's current reading\n"
  "/watch  /unwatch  pick coins for alerts\n/watching  alert list\n"
  "/locks  coins locked now\n/call COIN long|short [entry] [stop X] [target Y] [#tag note]  log your own call\n"
  "/close COIN (or call number)  your exit at this price\n/calls  open and recent calls\n/callstats  your calls vs random entries\n"
  "/scan  coins flagged now (pump, volatile, 7d moves, approaching your pairlist)\n/recovery  blacklisted coins that look tradable again\n/book  open trades per bot: real number of bets, likely 24h swing\n/version  running BTCGate version\n/help  this"
)


class BTCGateCommands:
  """answers your own chat only: a background thread long-polls the bot for messages and hands each one to
  handler(text) -> reply. anyone else who finds the bot gets nothing"""

  def __init__(self, alerts: BTCGateAlerts, handler):
    self.alerts, self.handler, self._offset, self._thread = alerts, handler, 0, None
    self._told: set[str] = set()

  def start(self) -> None:
    if (self.alerts.on or self.alerts.setup) and (self._thread is None or not self._thread.is_alive()):
      self._thread = threading.Thread(target=self._run, daemon=True, name="btcgate_commands")
      self._thread.start()

  def _run(self) -> None:
    while True:
      try:
        url = TELEGRAM_UPDATES.format(token=self.alerts.token, offset=self._offset)
        with urllib.request.urlopen(url, timeout=40) as response:
          updates = json.loads(response.read()).get("result") or []
        for update in updates:
          self._offset = update["update_id"] + 1
          tap = update.get("callback_query") or {}  # a picker button
          message = tap.get("message") or update.get("message") or {}
          text = tap.get("data") or message.get("text")
          chat = str((message.get("chat") or {}).get("id") or "")
          if self.alerts.setup:  # setup mode: only ever tells a person their own chat id, once per chat
            if chat and chat not in self._told:
              self._told.add(chat)
              self.alerts._send(SETUP_REPLY.format(chat=chat), chat=chat)
            continue
          if chat != self.alerts.chat or not text:
            continue
          if tap:
            self._answer_tap(tap.get("id"))
          self.sent = message.get("date")  # unix time the user sent it (a /call read late keeps its own time)
          try:
            reply = self.handler(text.strip())
          except Exception as e:  # noqa: BLE001
            reply = f"error: {type(e).__name__}"
            log.warning(f"BTCGate commands: {e}")
          text, markup = reply if isinstance(reply, tuple) else (reply, True)
          if text:
            self.alerts._send(text[:4000], keyboard=markup)
      except Exception as e:  # noqa: BLE001
        log.warning(f"BTCGate commands: poll failed ({type(e).__name__}), retrying in 30 s")
        time.sleep(30)

  def _answer_tap(self, tap_id) -> None:
    """stops the button's loading spinner"""
    try:
      data = urllib.parse.urlencode({"callback_query_id": tap_id}).encode()
      urllib.request.urlopen(TELEGRAM_ANSWER.format(token=self.alerts.token), data=data, timeout=10).close()
    except Exception:  # noqa: BLE001
      pass
