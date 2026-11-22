#!/usr/bin/env bash
# release zips for people without a terminal: dist/BTCGate-<version>-install.zip (the whole user_data/: code + settings
# templates, unzip into the freqtrade folder once) and -update.zip (user_data/strategies/ only: code, settings untouched)
set -euo pipefail
cd "$(dirname "$0")/.."
v=$(grep -oE '__version__ = "[^"]+"' user_data/strategies/btcgate/__init__.py | cut -d'"' -f2)
mkdir -p dist
rm -f "dist/BTCGate-$v-install.zip" "dist/BTCGate-$v-update.zip"
zip -qr "dist/BTCGate-$v-install.zip" user_data -x '*__pycache__*'
zip -qr "dist/BTCGate-$v-update.zip" user_data/strategies -x '*__pycache__*'
ls -la dist/BTCGate-$v-*.zip | awk '{print $5, $9}'
