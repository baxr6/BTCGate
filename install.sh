#!/usr/bin/env bash
# BTCGate install / update: ./install.sh /path/to/freqtrade
# code (user_data/strategies/BTCGateMonitor.py + btcgate/) is always replaced; settings are only copied when missing,
# so your btcgate.json and keys are never overwritten. nothing outside user_data/ is touched.
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)/user_data"
dst="${1:-}"
if [ -z "$dst" ] || [ ! -d "$dst/user_data" ]; then
  echo "usage: $0 /path/to/freqtrade   (the folder that holds user_data/)" >&2
  exit 1
fi
ud="$(cd "$dst/user_data" && pwd)"
if [ ! -w "$ud" ] || { [ -e "$ud/strategies" ] && [ ! -w "$ud/strategies" ]; }; then
  echo "no write access to $ud (docker may have made it root-owned): rerun with sudo, or fix ownership" >&2
  exit 1
fi
version=$(grep -oE '__version__ = "[^"]+"' "$src/strategies/btcgate/__init__.py" | cut -d'"' -f2)
old=$(grep -oE '__version__ = "[^"]+"' "$ud/strategies/btcgate/__init__.py" 2>/dev/null | cut -d'"' -f2 || true)

# code: a clean replace, so files removed upstream do not linger
mkdir -p "$ud/strategies"
rm -rf "$ud/strategies/btcgate"
cp -r "$src/strategies/btcgate" "$ud/strategies/btcgate"
rm -rf "$ud/strategies/btcgate/__pycache__"
cp "$src/strategies/BTCGateMonitor.py" "$ud/strategies/BTCGateMonitor.py"
echo "code: BTCGate ${old:+$old -> }$version"

# settings: only when missing
mkdir -p "$ud/btcgate_config"
for f in config_btcgate.json config_btcgate_light.json btcgate_config/btcgate.json btcgate_config/btcgate_secret.json; do
  if [ -e "$ud/$f" ]; then
    echo "kept:  user_data/$f (yours, not changed)"
  else
    cp "$src/$f" "$ud/$f"
    echo "added: user_data/$f"
  fi
done
chmod 600 "$ud/btcgate_config/btcgate_secret.json" 2>/dev/null || true

# settings added since your copy: listed, never written
if command -v python3 >/dev/null; then
  python3 - "$src/btcgate_config/btcgate.json" "$ud/btcgate_config/btcgate.json" <<'PY' || true
import json, sys
new, mine = (json.load(open(p)).get("btcgate", {}) for p in sys.argv[1:3])
missing = [s for s in new if s not in mine] + [f"{s}.{k}" for s in new if isinstance(new[s], dict) and isinstance(mine.get(s), dict) for k in new[s] if k not in mine[s]]
if missing:
  print("new settings you don't have yet (defaults apply until you add them):", ", ".join(missing))
PY
fi

cat <<MSG
next:
  - exchange keys:  user_data/config_btcgate.json (or load btcgate_config/ from your own bot config)
  - switches:       user_data/btcgate_config/btcgate.json
  - telegram / coinalyze keys: user_data/btcgate_config/btcgate_secret.json
  - keep user_data/btcgate_config/ out of git (it holds your keys)
  - restart the bot that runs BTCGateMonitor to load the new code
MSG
