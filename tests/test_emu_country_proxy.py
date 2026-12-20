import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from emu import fingerprint as FP
from emu import proxy_hold as PH
from emu import proxy_relay as PR


class FakeDev:
    def __init__(self, responses):
        self.serial = "localhost:5559"
        self._responses = responses
        self.calls = []

    def shell(self, cmd, timeout=10):
        self.calls.append(cmd)
        for pat, val in self._responses:
            if pat in cmd:
                return val
        return (0, "", "")


class GatewayAndCountryTests(unittest.TestCase):
    def test_gateway_uses_ip_route_get_on_redroid_lan(self):
        dev = FakeDev([
            ("ip route get 8.8.8.8", (0, "192.168.60.1\n", "")),
            ("ip route | awk", (0, "", "")),
        ])
        self.assertEqual(PR.gateway(dev), "192.168.60.1")

    def test_gateway_falls_back_to_table_all_then_bridge(self):
        dev = FakeDev([
            ("ip route get 8.8.8.8", (1, "", "")),
            ("ip route show table all", (0, "192.168.60.1\n", "")),
        ])
        self.assertEqual(PR.gateway(dev), "192.168.60.1")

        dev_empty = FakeDev([])
        self.assertEqual(PR.gateway(dev_empty), PR.BRIDGE_GW)

    def test_attach_sets_triplet_before_http_proxy_and_disables_private_dns(self):
        dev = FakeDev([("ip route get 8.8.8.8", (0, "192.168.60.1\n", ""))])
        with patch.object(PR, "_toggle_quic_block") as qmock:
            gw = PR.attach(dev, 43210)
        self.assertEqual(gw, "192.168.60.1")
        qmock.assert_called_once_with(dev, True)
        joined = "\n".join(dev.calls)
        self.assertLess(joined.index("global_http_proxy_host 192.168.60.1"), joined.index("http_proxy 192.168.60.1:43210"))
        self.assertIn("private_dns_mode off", joined)

    def test_all_countries_produce_coherent_15_digit_imsi_and_luhn_iccid(self):
        with open(FP.COUNTRIES_FILE, encoding="utf-8") as fh:
            countries = json.load(fh)["countries"]
        self.assertGreaterEqual(len(countries), 15)
        for c in countries:
            for ca in c["carriers"]:
                b = FP.sim_for_country(c["iso"], seed="unit-seed", carrier_id=ca["id"])
                sim = b["sim"]
                self.assertEqual(sim["iso"], c["iso"])
                self.assertEqual(sim["mcc"], ca["mcc"])
                self.assertEqual(sim["mnc"], ca["mnc"])
                self.assertRegex(sim["imsi"], r"^\d{15}$")
                self.assertTrue(sim["imsi"].startswith(sim["mcc"] + sim["mnc"]))
                self.assertRegex(sim["iccid"], r"^\d{19}$")
                self.assertTrue(sim["iccid"].startswith(ca["iin"]))
                self.assertEqual(FP._luhn_complete(sim["iccid"][:-1]), sim["iccid"][-1])
                self.assertTrue(sim["phone"].startswith(c["dial_code"]))
                self.assertEqual(b["locale"]["timezone"], c["timezone"])
                self.assertEqual(b["locale"]["locale"], c["locale"])

    def test_apply_country_writes_profile_without_clobbering_proxy(self):
        with tempfile.TemporaryDirectory() as tmp:
            prof_path = os.path.join(tmp, "ig4.json")
            with open(prof_path, "w", encoding="utf-8") as fh:
                json.dump({"proxy": {"host": "1.2.3.4", "port": 8080}, "ids": {"androidId": "0123456789abcdef"}}, fh)
            with patch.object(FP, "DATA_ROOT_PROFILES", tmp):
                res = FP.apply_country("ig4", "fr", apply_live=False)
                with open(prof_path, encoding="utf-8") as fh:
                    saved = json.load(fh)
            self.assertEqual(saved["proxy"], {"host": "1.2.3.4", "port": 8080})
            self.assertEqual(saved["sim"]["iso"], "fr")
            self.assertEqual(saved["locale"]["timezone"], "Europe/Paris")
            self.assertEqual(saved["locale"]["locale"], "fr-FR")
            self.assertRegex(saved["sim"]["imsi"], r"^20801\d{10}$")
            self.assertEqual(res["instance"], "ig4")


if __name__ == "__main__":
    unittest.main()
