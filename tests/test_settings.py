"""settings: defaults, old flat keys == new sections, switches, unknown keys (python -m tests.test_settings)"""

import copy

from btcgate import SETTINGS_DEFAULTS, btcgate_settings

# the live monitor's block today (flat, pre-2.11)
flat = {
  "test_signals": True,
  "test_trades": True,
  "trend": True,
  "turbulence": True,
  "flow_liquidations": True,
  "flow_crowd": True,
  "flow_taker": True,
  "hourly_turbulence": True,
  "probe_trades": True,
  "coinalyze_api_key": "k",
}
# the same thing as btcgate.json sections + a private key file (freqtrade deep merges add_config_files)
sections = {
  "trend": {"enabled": True},
  "turbulence": {"enabled": True, "rolling": True},
  "flow": {"liquidations": True, "crowd": True, "taker": True, "coinalyze_api_key": "k"},
  "probes": {"enabled": True},
  "ledger": {"test_signals": True, "test_trades": True},
}

default_settings, default_unknown = btcgate_settings(None)
assert default_settings == SETTINGS_DEFAULTS and not default_unknown and default_settings is not SETTINGS_DEFAULTS
flat_settings, flat_unknown = btcgate_settings(flat)
section_settings, section_unknown = btcgate_settings(sections)
assert flat_settings == section_settings and not flat_unknown and not section_unknown, (flat_unknown, section_unknown)
assert (
  flat_settings["ledger"] == {"test_signals": True, "test_trades": True}
  and flat_settings["flow"]["coinalyze_api_key"] == "k"
)
print("[settings] flat block == sections: ok")

switched, _ = btcgate_settings(
  {"fast": False, "announcements": {"exit_longs": True}, "efficacy": False, "fomc": False}
)
assert (
  not switched["fast"]["enabled"]
  and switched["announcements"]["exit_longs"]
  and switched["announcements"]["block_longs"]
)
assert not switched["efficacy"]["enabled"] and not switched["calendar"]["fomc"]
print("[settings] module switches + partial sections: ok")

mixed, mixed_unknown = btcgate_settings(
  {"flow_taker": False, "flow": {"taker": True}, "fast": {"vol_zz": 4}, "bogus": 1, "calendar": True}
)
assert mixed["flow"]["taker"] is True, "sections win over old flat keys"
assert sorted(mixed_unknown) == ["bogus", "calendar", "fast.vol_zz"], mixed_unknown
print("[settings] sections win, unknown keys reported:", mixed_unknown)

before = copy.deepcopy(SETTINGS_DEFAULTS)
btcgate_settings({"fast": {"vol_z": 9}})
assert SETTINGS_DEFAULTS == before, "defaults must not be mutated"
print("[settings] defaults untouched: ok")
