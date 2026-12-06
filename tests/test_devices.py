"""Which BlueStacks instance each mode may use (dsbot.devices)."""

from dataclasses import replace

from dsbot import config
from dsbot.cli import main as cli
from dsbot.devices import tap_candidates, watch_candidates

CONF = """bst.instance.Pie64.adb_port="5555"
bst.instance.Pie64.display_name="BlueStacks App Player"
bst.instance.Pie64_1.adb_port="5565"
bst.instance.Pie64_1.display_name="BlueStacks App Player 1"
bst.instance.Pie64_2.adb_port="5575"
bst.instance.Pie64_2.display_name="Spare"
"""


def settings(tmp_path, **kw):
    conf = tmp_path / "bluestacks.conf"
    conf.write_text(CONF)
    return replace(config.Settings(adb="adb", bluestacks_conf=conf), **kw)


def test_collector_refuses_a_protected_device_without_main(tmp_path):
    s = settings(tmp_path, protect=("Pie64_1",))
    serials, error = tap_candidates("BlueStacks App Player 1", s, main=False)
    assert serials == [] and "protected" in error and "--main" in error
    assert tap_candidates("5565", s, main=False)[0] == []
    assert tap_candidates("BlueStacks App Player 1", s, main=True) == (["127.0.0.1:5565"], None)


def test_main_is_only_for_protected_instances(tmp_path):
    s = settings(tmp_path, protect=("Pie64_1",))
    serials, error = tap_candidates("Spare", s, main=True)
    assert serials == [] and "not one" in error
    assert tap_candidates(None, s, main=True) == (["127.0.0.1:5565"], None)
    assert tap_candidates(None, settings(tmp_path), main=True)[0] == []


def test_device_setting_and_throwaway_and_fallback(tmp_path):
    s = settings(tmp_path, protect=("Pie64_1",), throwaway="Pie64")
    assert tap_candidates(None, s, main=False) == (["127.0.0.1:5555"], None)
    assert tap_candidates(None, replace(s, device="Spare"), main=False) == (["127.0.0.1:5575"], None)
    # With --main, the device setting is not used: that is for the everyday instance.
    assert tap_candidates(None, replace(s, device="Spare"), main=True) == (["127.0.0.1:5565"], None)
    # No throwaway: any unprotected instance.
    serials, _ = tap_candidates(None, replace(s, throwaway=None), main=False)
    assert serials == ["127.0.0.1:5555", "127.0.0.1:5575"]


def test_unknown_device_is_an_error(tmp_path):
    serials, error = tap_candidates("Nope", settings(tmp_path), main=False)
    assert serials == [] and "Nope" in error


def test_watching_may_use_any_instance_unprotected_first(tmp_path):
    s = settings(tmp_path, protect=("Pie64",))
    assert watch_candidates(None, s) == ["127.0.0.1:5565", "127.0.0.1:5575", "127.0.0.1:5555"]
    assert watch_candidates("Pie64", s) == ["127.0.0.1:5555"]
    assert watch_candidates(None, replace(s, device="Spare")) == ["127.0.0.1:5575"]


def test_cli_help_and_unknown_command(capsys):
    assert cli([]) == 0 and "dsbot collect" in capsys.readouterr().out
    assert cli(["nope"]) == 2
