"""binance rate guard: a 418 ban stops every binance call until it ends, no retries; the weight budget holds
(python -m tests.test_binance_guard, no network)"""

import io
import time
import urllib.error
import urllib.request

import btcgate.oi as oi

calls = []


def fake_urlopen(url, timeout=20):
  calls.append(url)
  body = b'{"code":-1003,"msg":"Way too many requests; IP(1.2.3.4) banned until %d. Please use websocket"}' % int(
    (time.time() + 600) * 1000
  )
  raise urllib.error.HTTPError(url, 418, "I'm a teapot", {}, io.BytesIO(body))


oi.urllib.request.urlopen = fake_urlopen
url = "https://fapi.binance.com/fapi/v1/klines?symbol=BTCUSDT&interval=5m&limit=2"
assert oi.btcgate_oi_get(url) is None and len(calls) == 1, calls  # no retry into a ban
left = oi._BINANCE["blocked_until"] - time.time()
assert 590 < left < 610, left  # "banned until" from binance's message
for _ in range(50):
  assert oi.btcgate_oi_get(url) is None
assert len(calls) == 1, f"{len(calls)} calls made during the ban"
print(f"[guard] 418: 1 call, then blocked {left:.0f} s, 50 more attempts made no request")

oi._BINANCE.update(blocked_until=0.0, window=[])
assert oi.btcgate_binance_weight("https://fapi.binance.com/fapi/v1/klines?symbol=X&interval=5m&limit=2") == 1
assert oi.btcgate_binance_weight("https://fapi.binance.com/fapi/v1/klines?symbol=X&interval=5m&limit=1500") == 10
oi.BINANCE_WEIGHT_PER_MIN = 30
started = time.time()
granted = sum(oi.btcgate_binance_wait("https://fapi.binance.com/fapi/v1/klines?limit=1500") for _ in range(3))
assert granted == 3 and oi._BINANCE["window"] and sum(weight for _, weight in oi._BINANCE["window"]) == 30
print(f"[guard] weight budget: 3 x weight 10 fit a 30/min budget in {time.time() - started:.2f} s; kline weights 1..10 by limit")
