"""Unit tests for Redroid realism, trust root-lookup, and GPU/network hardening."""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from emu import fingerprint, hooks, proxy_pool, proxy_relay, realism, trust  # noqa: E402


class _FakeDevice:
    def __init__(self, responses):
        self.responses = dict(responses)
        self.calls = []
        self.serial = "localhost:5561"

    def shell(self, cmd, timeout=15):
        self.calls.append(cmd)
        return self.responses.get(cmd, (0, "", ""))


class TestEmuRealism(unittest.TestCase):
    def test_parse_wm_physical_and_override(self):
        self.assertEqual(
            realism._parse_wm("Physical size: 1080x2400\nOverride size: 1080x2400\n"),
            ("1080x2400", "1080x2400"),
        )
        self.assertEqual(
            realism._parse_wm("Physical density: 409\nOverride density: 411\n"),
            ("409", "411"),
        )
        self.assertEqual(realism._parse_wm("Physical density: 409\n"), ("409", ""))

    def test_apply_screen_clears_stale_override_when_physical_matches(self):
        ident = SimpleNamespace(width=1080, height=2400, dpi=409, fps=90)
        dev = _FakeDevice({
            "wm size": (0, "Physical size: 1080x2400\nOverride size: 1080x2400\n", ""),
            "wm density": (0, "Physical density: 409\nOverride density: 411\n", ""),
        })
        applied = realism.apply_screen(dev, ident, log=lambda *_: None)
        self.assertIn("size=reset", applied)
        self.assertIn("density=reset", applied)
        self.assertIn("wm size reset", dev.calls)
        self.assertIn("wm density reset", dev.calls)

    def test_boot_hw_for_soc_vendor(self):
        self.assertEqual(realism._boot_hw_for(None), "qcom")
        self.assertEqual(
            realism._boot_hw_for(SimpleNamespace(soc_manufacturer="Qualcomm", platform="kona")),
            "qcom",
        )
        self.assertEqual(
            realism._boot_hw_for(SimpleNamespace(soc_manufacturer="MediaTek", platform="mt6895")),
            "mt6895",
        )
        self.assertEqual(
            realism._boot_hw_for(SimpleNamespace(soc_manufacturer="Samsung", platform="exynos2200")),
            "exynos2200",
        )

    def test_trust_exists_prefers_docker_root_without_su_toast(self):
        dev = _FakeDevice({})
        with mock.patch.object(
            hooks, "_docker_root",
            return_value=(0, "/data/data/com.google.android.gsf/databases/gservices.db\n", ""),
        ) as m_dr:
            self.assertTrue(trust._exists(dev, "/data/data/com.google.android.gsf/databases/gservices.db"))
            m_dr.assert_called_once()
            self.assertFalse(any("su 0" in c for c in dev.calls))

    def test_gpu_flags_when_dri_present_and_absent(self):
        with mock.patch("os.path.exists", return_value=True):
            dflags, props = fingerprint._gpu_flags()
            self.assertEqual(dflags, ["--device", "/dev/dri"])
            self.assertEqual(props, ["androidboot.redroid_gpu_mode=host"])
        with mock.patch("os.path.exists", return_value=False):
            dflags, props = fingerprint._gpu_flags()
            self.assertEqual(dflags, [])
            self.assertEqual(props, [])

    def test_battery_for_and_boot_persist_writes_battery_env(self):
        lvl, temp, volt = realism._battery_for("seed123")
        self.assertTrue(63 <= lvl <= 94)
        self.assertTrue(285 <= temp <= 334)
        self.assertTrue(3950 <= volt <= 4249)
        self.assertEqual(realism._battery_for("seed123"), (lvl, temp, volt))

        ident = SimpleNamespace(
            serial="seed123", android_id="aid123", brand="samsung",
            model="SM-S918B", mac_oui="14:49:E0",
            soc_manufacturer="Qualcomm", platform="kalama",
            bootloader="S918BXXU3AWF1", baseband="S918BXXU3AWF1",
        )
        puts = {}
        dexec_calls = []

        def fake_dexec(container, cmd, stdin_bytes=None):
            dexec_calls.append((cmd, stdin_bytes.decode() if stdin_bytes else None))
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        def fake_put(container, remote_path, content):
            puts[remote_path] = content
            return True

        with mock.patch.object(realism, "_dexec", side_effect=fake_dexec), \
             mock.patch.object(realism, "_put", side_effect=fake_put):
            res = realism.install_boot_persist("ig_test", ident)

        self.assertEqual(res, ["boot-persist"])
        bat_env = puts.get(f"{realism.REMOTE_DIR}/battery.env", "")
        self.assertIn(f"LEVEL={lvl}", bat_env)
        self.assertIn(f"TEMP={temp}", bat_env)
        self.assertIn(f"VOLT={volt}", bat_env)
        cmd_line = puts.get(f"{realism.REMOTE_DIR}/cmdline", "")
        self.assertIn("androidboot.hardware=qcom", cmd_line)
        self.assertNotIn("vmlinuz", cmd_line)
        post_scripts = [s for c, s in dexec_calls if "post-fs-data.d/99-emu-realism.sh" in c and s]
        self.assertEqual(len(post_scripts), 1)
        self.assertIn("/proc/cmdline", post_scripts[0])
        self.assertIn("/sys/devices/virtual/dmi/id", post_scripts[0])
        self.assertNotIn("--delete", post_scripts[0])
        service_scripts = [s for c, s in dexec_calls if "service.d/99-emu-realism.sh" in c and s]
        self.assertEqual(len(service_scripts), 1)
        self.assertIn("battery.env", service_scripts[0])
        self.assertIn("dumpsys battery set level", service_scripts[0])
        self.assertIn("--delete", service_scripts[0])
        self.assertIn("chmod 0700 /sbin", service_scripts[0])

    def test_hooks_status_uses_root_shell_when_sbin_hidden(self):
        dev = _FakeDevice({})
        seen = []

        def fake_sh_root(device, cmd, timeout=15):
            seen.append(cmd)
            if "magisk -v" in cmd:
                return "30.4:MAGISK:R\n"
            if "--sqlite" in cmd:
                return "value=1\n"
            if "pidof zygiskd" in cmd:
                return "1234\n"
            return ""

        with mock.patch.object(hooks, "_sh_root", side_effect=fake_sh_root), \
             mock.patch.object(hooks, "_zygote_exe", return_value="/system/bin/app_process64"), \
             mock.patch.object(hooks, "_docker_root", return_value=(1, "", "")):
            st = hooks.status(dev)

        self.assertEqual(st["magisk"], "30.4:MAGISK:R")
        self.assertEqual(st["zygisk_setting"], "1")
        self.assertEqual(st["zygiskd_pid"], "1234")
        self.assertTrue(any("/data/adb/magisk/magisk -v" in c for c in seen))

    def test_samsung_identity_includes_oneui_prop(self):
        s_ident = fingerprint.DeviceIdentity(
            key="samsung/dm3q", brand="samsung", manufacturer="samsung",
            device="dm3q", product="dm3qxxx", model="SM-S918B",
            build_id="TP1A.220624.014", incremental="S918BXXU3AWF1",
            soc_manufacturer="Qualcomm", soc_model="SM8550",
            width=1440, height=3088, dpi=450,
            serial="SEED0001", android_id="0123456789abcdef",
            host="swdg", build_user="dpi",
            build_date="Fri Mar  1 00:00:00 UTC 2024",
            security_patch="2024-03-01",
            board="kalama", platform="kalama", chipname="kalama",
            bootloader="S918BXXU3AWF1", baseband="S918BXXU3AWF1",
            vendor_patch="2024-03-01",
        )
        props = fingerprint.identity_props(s_ident)
        self.assertEqual(props.get("ro.build.version.oneui"), "50100")

        p_ident = fingerprint.DeviceIdentity(
            key="google/panther", brand="google", manufacturer="Google",
            device="panther", product="panther", model="Pixel 7",
            build_id="TD1A.220804.031", incremental="9071314",
            soc_manufacturer="Google", soc_model="Tensor G2",
            width=1080, height=2400, dpi=420,
            serial="SEED0002", android_id="fedcba9876543210",
            host="abfarm", build_user="android-build",
            build_date="Fri Mar  1 00:00:00 UTC 2024",
            security_patch="2024-03-01",
            board="panther", platform="gs201", chipname="gs201",
            bootloader="cloudripper", baseband="g5300q",
            vendor_patch="2024-03-01",
        )
        self.assertNotIn("ro.build.version.oneui", fingerprint.identity_props(p_ident))

    def test_fix_play_installers_reattributes_sideloaded_ig(self):
        calls = []

        def fake_dexec(container, cmd, stdin=None, timeout=60):
            calls.append((cmd, stdin.decode() if stdin else None))
            if cmd.startswith("pm path com.android.vending"):
                return SimpleNamespace(returncode=0, stdout=b"package:/system/app/Vending.apk\n", stderr=b"")
            if cmd.startswith("pm list packages -i com.instagram.android"):
                return SimpleNamespace(returncode=0, stdout=b"package:com.instagram.android  installer=null\n", stderr=b"")
            if cmd.startswith("pm list packages -i "):
                return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        with mock.patch.object(realism, "_dexec", side_effect=fake_dexec):
            fixed = realism.fix_play_installers("ig_test", log=lambda *_: None)

        self.assertEqual(fixed, ["com.instagram.android"])
        reinst_scripts = [s for cmd, s in calls if cmd == "sh -s" and s]
        self.assertEqual(len(reinst_scripts), 1)
        self.assertIn("pm install-create -r -g -i com.android.vending", reinst_scripts[0])

    def test_realism_env_and_apply_deep_hooks(self):
        q_ident = fingerprint.DeviceIdentity(
            key="oneplus/cph2449", brand="OnePlus", manufacturer="OnePlus",
            device="OP594DL1", product="CPH2449", model="CPH2449",
            build_id="TP1A.220905.001", incremental="168",
            soc_manufacturer="Qualcomm", soc_model="SM8550",
            width=1440, height=3216, dpi=560,
            serial="SEED0003", android_id="abcdef0123456789",
            host="dg", build_user="root",
            build_date="Fri Mar  1 00:00:00 UTC 2024",
            security_patch="2024-03-01",
            board="kalama", platform="kalama", chipname="kalama",
            gpu="Adreno 740", mac_oui=("14:49:e0",),
            sim={"mcc_mnc": "23410", "operator": "O2-UK", "iso": "gb", "iccid": "89441000"},
        )
        props = fingerprint.identity_props(q_ident)
        self.assertEqual(props.get("ro.build.version.oplusrom"), "V13.1.0")
        self.assertEqual(props.get("ro.boot.hardware.platform"), "kalama")
        self.assertEqual(props.get("ro.boot.board_id"), "kalama")

        env = realism.realism_env_for(q_ident)
        self.assertIn("GL_VENDOR=Qualcomm", env)
        self.assertIn("GL_RENDERER=Adreno (TM) 740", env)
        self.assertIn("MCC_MNC=23410", env)
        self.assertIn("CARRIER=O2-UK", env)

        uploads = {}
        dexecs = []

        def fake_dexec(container, cmd, stdin=None, timeout=60):
            dexecs.append(cmd)
            if stdin is not None:
                uploads[cmd.split()[2]] = len(stdin)
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        puts = {}
        with mock.patch.object(realism, "_dexec", side_effect=fake_dexec), \
             mock.patch.object(realism, "_put", side_effect=lambda c, p, t: puts.update({p: t}) or True):
            out = realism.apply_deep_hooks("ig_test", q_ident, log=lambda *_: None)

        self.assertEqual(out, ["deep-hooks"])
        self.assertIn(f"{realism.REMOTE_DIR}/libigrealism64.so.tmp", uploads)
        self.assertIn(f"{realism.REMOTE_DIR}/libigrealism32.so.tmp", uploads)
        self.assertIn(f"{realism.REMOTE_DIR}/ig_realism.dex.tmp", uploads)
        self.assertTrue(any(f"mv -f {realism.REMOTE_DIR}/libigrealism64.so.tmp {realism.REMOTE_DIR}/libigrealism64.so" in c for c in dexecs))
        self.assertIn(f"{realism.REMOTE_DIR}/realism.env", puts)
        self.assertTrue(any("zygisk" in c for c in dexecs))

    def test_mediatek_identity_props(self):
        m_ident = fingerprint.DeviceIdentity(
            key="xiaomi/ruby", brand="Redmi", manufacturer="Xiaomi",
            device="ruby", product="ruby_global", model="22101316G",
            build_id="TP1A.220624.014", incremental="V14",
            soc_manufacturer="MediaTek", soc_model="MT6877",
            width=1080, height=2400, dpi=395,
            serial="SEED0004", android_id="1122334455667788",
            host="m1", build_user="builder",
            build_date="Fri Mar  1 00:00:00 UTC 2024",
            security_patch="2024-03-01",
            board="mt6877", platform="mt6877", chipname="mt6877",
        )
        props = fingerprint.identity_props(m_ident)
        self.assertEqual(props.get("ro.mediatek.platform"), "mt6877")
        self.assertEqual(props.get("ro.mediatek.hardware"), "mt6877")


class TestEmuProxyCountry(unittest.TestCase):
    def test_clean_and_extract_and_rewrite_country(self):
        self.assertEqual(proxy_relay.clean_country("it"), "IT")
        self.assertEqual(proxy_relay.clean_country("uk-1"), "UK")
        self.assertEqual(proxy_relay.clean_country("x"), "")
        self.assertEqual(proxy_relay.extract_country("user123-country-US"), "US")
        self.assertEqual(proxy_relay.extract_country("user123-region-fr-session-9"), "FR")
        self.assertEqual(proxy_relay.extract_country("plainuser"), "")
        self.assertEqual(
            proxy_relay.user_for_country("u1-country-US", "it"),
            "u1-country-IT",
        )
        self.assertEqual(
            proxy_relay.user_for_country("u1-region-GB-session-ab", "de"),
            "u1-region-DE-session-ab",
        )
        self.assertEqual(
            proxy_relay.user_for_country("plainuser", "fr"),
            "plainuser-country-FR",
        )
        self.assertEqual(proxy_relay.user_for_country("u1-country-US", ""), "u1-country-US")

    def test_proxy_pool_public_includes_country_field(self):
        rows = proxy_pool.public([{
            "id": "abc123", "host": "proxy.h143.xyz", "port": 8080,
            "user": "7f1v4p-country-US", "pass": "secret",
            "status": "ok", "checked_at": 100, "last_used": 90,
            "cooldown_until": 0, "streak_preblock": 0,
            "stats": {"tries": 2, "banked": 1, "bytes": 1024},
        }])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["country"], "US")


if __name__ == "__main__":
    unittest.main()
