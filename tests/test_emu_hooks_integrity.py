"""Hook / Play-Integrity capability logic — pure functions, no device.

The device-touching halves need a live redroid box; what is testable here is the
decision logic, which is the part that must never lie to the operator:

* ``hooks.verdict`` must say ``blocked`` when the marker module never ran, even
  if Magisk's own Zygisk switch is on (that exact state was observed live on a
  bootless redroid image: setting=1, zygote running stock ``app_process64``).
* ``integrity.verdict`` must never report DEVICE as reachable while the hook
  tier is dead or no keybox is present, because that combination cannot hide
  root or satisfy attestation.
"""
from __future__ import annotations

from emu import hooks, integrity


def _base_status(**over):
    rep = {
        "serial": "localhost:5564",
        "container": "ig9",
        "magisk": "30.4:MAGISK:R",
        "zygisk_setting": "1",
        "zygisk_active": False,
        "zygiskd_pid": "",
        "zygote_exe": "/system/bin/app_process64",
        "modules": ["emu_hookprobe"],
        "modules_pending_merge": [],
        "marker": {"post_fs_data": False, "service": False},
        "lsposed": False,
    }
    rep.update(over)
    return rep


def test_marker_ran_means_hooks_available():
    rep = hooks.verdict(_base_status(marker={"post_fs_data": True, "service": True}))
    assert rep["hooks"] == "available"
    assert rep["framework_hooks_possible"] is True


def test_zygisk_switch_without_injection_is_blocked():
    rep = hooks.verdict(_base_status())
    assert rep["hooks"] == "blocked"
    assert rep["framework_hooks_possible"] is False
    assert "app_process64" in rep["reason"]


def test_zygisk_active_without_marker_is_partial_not_available():
    rep = hooks.verdict(_base_status(zygisk_active=True, zygiskd_pid="42",
                                     zygote_exe="/sbin/magisk/app_process64"))
    assert rep["hooks"] == "partial"
    assert rep["framework_hooks_possible"] is True


def test_no_magisk_is_blocked_with_reason():
    rep = hooks.verdict(_base_status(magisk="", zygisk_setting="unset"))
    assert rep["hooks"] == "blocked"
    assert "no Magisk" in rep["reason"]


def _signals(**over):
    sig = {
        "debuggable": "1",
        "magisk": "30.4:MAGISK:R",
        "su": "",
        "emulator_markers": [],
        "gms": True,
        "play_store": True,
        "gsf": True,
        "keybox": [],
        "tee_modules": [],
        "verifiedbootstate": "green",
        "flash_locked": "1",
        "abi": "x86_64",
    }
    sig.update(over)
    return sig


BLOCKED = {"hooks": "blocked", "reason": "module lifecycle inert"}


def test_integrity_fails_everything_on_a_rooted_emulator():
    v = integrity.verdict(_signals(), BLOCKED)
    assert v["MEETS_BASIC_INTEGRITY"] == "fail"
    assert v["MEETS_DEVICE_INTEGRITY"] == "fail"
    assert v["MEETS_STRONG_INTEGRITY"] == "fail"
    assert v["realistic"] == "none"


def test_device_integrity_still_blocked_without_keybox_even_if_hooks_run():
    v = integrity.verdict(_signals(deboggable="0"), {"hooks": "available"})
    assert v["MEETS_DEVICE_INTEGRITY"] == "fail"
    assert any("keybox" in r for r in v["blocked_by"]["MEETS_DEVICE_INTEGRITY"])


def test_strong_integrity_is_never_reachable_on_redroid():
    v = integrity.verdict(_signals(keybox=["/data/adb/tricky_store/keybox.xml"],
                                   tee_modules=["tricky_store"]),
                          {"hooks": "available"})
    assert v["MEETS_STRONG_INTEGRITY"] == "fail"
    assert any("TEE" in r for r in v["blocked_by"]["MEETS_STRONG_INTEGRITY"])
