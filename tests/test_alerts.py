"""telegram alerts: text, watch list, signal filter, cooldown (python -m tests.test_alerts; no network)"""

from btcgate import BTCGateAlerts, btcgate_alert_text

sent = []
alerts = BTCGateAlerts({"enabled": True, "telegram_token": "x", "chat_id": "1", "coins": ["KAITO"],
                   "signals": ["forced_dump", "lock"], "cooldown_min": 60})
alerts._send = lambda text, keyboard=False: sent.append(text)
import threading
threading.Thread = lambda target, args, daemon: type("T", (), {"start": lambda self: target(*args)})()
assert alerts.alert("KAITO/USDT:USDT", "forced_dump", 0.3349)
assert not alerts.alert("KAITO/USDT:USDT", "forced_dump", 0.33)  # cooldown
assert not alerts.alert("SOL/USDT:USDT", "forced_dump", 120)  # not watched
assert not alerts.alert("KAITO/USDT:USDT", "catchup", 0.33)  # signal not chosen
assert alerts.alert("KAITO/USDT:USDT", "lock", kind="delist")
assert len(sent) == 2 and "KAITO</b>  0.3349" in sent[0] and "(delist)" in sent[1], sent
off = BTCGateAlerts({"enabled": True, "telegram_token": "", "chat_id": "1", "signals": ["lock"]})
assert not off.alert("KAITO/USDT:USDT", "lock")  # no token -> off
assert "not advice" in btcgate_alert_text("catchup", "X/USDT:USDT")
print("[alerts] watch list, signal filter, cooldown, text, off without a token: ok")

# commands: only your own chat is answered, the offset moves past every update
import io, json, urllib.request
from btcgate import BTCGateCommands
bot = BTCGateAlerts({"enabled": True, "telegram_token": "x", "chat_id": "42", "signals": []})
replies = []
bot._send = lambda text, keyboard=False: replies.append(text)
updates = [{"update_id": 7, "message": {"chat": {"id": 42}, "text": "KAITO"}},
           {"update_id": 8, "message": {"chat": {"id": 99}, "text": "KAITO"}}]  # a stranger
calls = []
def fake_urlopen(url, timeout=0):
  calls.append(url)
  if len(calls) > 1:
    raise SystemExit  # stop the poll loop after one round
  return io.BytesIO(json.dumps({"ok": True, "result": updates}).encode())
urllib.request.urlopen = fake_urlopen
cmd = BTCGateCommands(bot, lambda text: f"report {text}")
try:
  cmd._run()
except SystemExit:
  pass
assert replies == ["report KAITO"] and cmd._offset == 9 and "offset=9" in calls[1], (replies, cmd._offset)
print("[commands] own chat only, offset advances: ok")

layout = json.loads(BTCGateAlerts({"coins": ["KAITO"]}).keyboard())
assert layout["keyboard"] == [["/coin", "/watch", "/unwatch"], ["/watching", "/locks", "/help"]] and layout["is_persistent"]
pick = json.loads(BTCGateAlerts.picker("/watch", [f"C{i}" for i in range(70)], page=0))["inline_keyboard"]
assert pick[0][0] == {"text": "C0", "callback_data": "/watch C0"} and pick[-1] == [{"text": "more ▶", "callback_data": "/watch PAGE 1"}]
last = json.loads(BTCGateAlerts.picker("/watch", [f"C{i}" for i in range(70)], page=1))["inline_keyboard"]
assert last[-1] == [{"text": "◀ back", "callback_data": "/watch PAGE 0"}] and sum(len(row) for row in last[:-1]) == 10
custom = json.loads(BTCGateAlerts({"keyboard": [["/coin"], ["/help"]]}).keyboard())["keyboard"]
assert custom == [["/coin"], ["/help"]]
print("[commands] keyboard (default + from settings) + paged coin picker: ok")

# a button tap arrives as callback_query: handled like typed text, from your chat only
replies.clear(); calls.clear()
updates[:] = [{"update_id": 20, "callback_query": {"id": "q1", "data": "/watch SOL", "message": {"chat": {"id": 42}}}},
              {"update_id": 21, "callback_query": {"id": "q2", "data": "/watch SOL", "message": {"chat": {"id": 99}}}}]
cmd2 = BTCGateCommands(bot, lambda text: f"did {text}")
cmd2._answer_tap = lambda tap_id: None
try:
  cmd2._run()
except SystemExit:
  pass
assert replies == ["did /watch SOL"] and cmd2._offset == 22, replies
print("[commands] button taps: ok")

# setup mode: a token but no chat id -> anyone who writes gets THEIR OWN chat id, once, and nothing else
setup = BTCGateAlerts({"telegram_token": "x", "chat_id": ""})
assert setup.setup and not setup.on
told = []
setup._send = lambda text, keyboard=False, chat=None: told.append((chat, text))
calls.clear()
updates[:] = [{"update_id": 30, "message": {"chat": {"id": 555}, "text": "hi"}},
              {"update_id": 31, "message": {"chat": {"id": 555}, "text": "KAITO"}},
              {"update_id": 32, "message": {"chat": {"id": 777}, "text": "/start"}}]
cmd3 = BTCGateCommands(setup, lambda text: "DATA " + text)
try:
  cmd3._run()
except SystemExit:
  pass
assert [chat for chat, _ in told] == ["555", "777"] and all("DATA" not in text and chat in text for chat, text in told), told
print("[commands] setup mode: own chat id once per chat, no data: ok")

from btcgate.alerts import btcgate_split_message  # noqa: E402

long_text = "\n".join(f"line {i} " + "x" * 90 for i in range(200))
parts = btcgate_split_message(long_text)
assert len(parts) == 5 and all(len(part) <= 4000 for part in parts) and "\n".join(parts) == long_text
assert btcgate_split_message("short") == ["short"] and all(len(part) <= 4000 for part in btcgate_split_message("y" * 9000))
print("[send] over 4096 characters: split at line breaks, nothing lost: ok")
