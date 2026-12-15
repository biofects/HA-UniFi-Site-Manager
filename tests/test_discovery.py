"""Run with python3 -m unittest discover -s tests."""
from pathlib import Path
import runpy
import unittest

helpers = runpy.run_path(str(Path(__file__).resolve().parents[1] /
    "custom_components/ha_unifi_site_manager/discovery.py"))
keep = helpers["belongs_to_selection"]
discover = helpers["new_configs"]


class DiscoveryTest(unittest.TestCase):
    def test_selected(self):
        for key in ("site_west", "west", "west_mac", "west_isp_metrics"):
            self.assertTrue(keep(key, {"west"}))
            self.assertFalse(keep(key, {"east"}))
        self.assertFalse(keep("western", {"west"}))
        self.assertTrue(keep("sdwan_config_1", set()))

    def test_late_config(self):
        seen = set()
        self.assertEqual(list(discover(None, seen)), [])
        item = {"id": "one"}
        self.assertEqual(list(discover([None, {}, item, item], seen)), [item])
        self.assertEqual(list(discover([item], seen)), [])
        self.assertEqual(list(discover([item], set())), [item])
