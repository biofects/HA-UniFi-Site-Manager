"""Tests for removing stale devices from the UniFi Site Manager integration.

Run from the repository root inside a Home Assistant Python environment:
    python3 -m unittest discover -s tests -v
"""

import importlib
import pathlib
import sys
import unittest
from unittest.mock import AsyncMock
from types import SimpleNamespace

from homeassistant.config_entries import ConfigEntryState

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from custom_components.ha_unifi_site_manager.const import (  # noqa: E402
    CONF_SITES,
    DOMAIN,
)

ENTRY_ID = "entry_1"
MODULE = "custom_components.ha_unifi_site_manager"

# Coordinator data as the API returns it: a selected site ("west") on host_a
# with one access point, a site that is not selected ("north") on host_b with
# its own access point, and one SD-WAN config.
COORDINATOR_DATA = {
    "data": [
        {"id": "host_a", "reportedState": {"hostname": "gateway-a"}},
        {"id": "host_b", "reportedState": {"hostname": "gateway-b"}},
    ],
    "sites": [
        {"siteId": "west", "hostId": "host_a"},
        {"siteId": "north", "hostId": "host_b"},
    ],
    "devices": [
        {
            "hostId": "host_a",
            "devices": [{"id": "dev_a", "name": "ap-a", "mac": "00:11:22:33:44:55"}],
        },
        {
            "hostId": "host_b",
            "devices": [{"id": "dev_b", "name": "ap-b", "mac": "11:22:33:44:55:66"}],
        },
    ],
    "isp_metrics": {"west": {}, "north": {}},
    "sdwan_configs": [{"id": "cfg1", "name": "config-1"}],
}
SELECTED_SITES = {"west": "West"}

# Device identifiers as the sensor platform builds them, for things it creates
# from that data: the selected site, its device, its ISP metrics, the SD-WAN
# config.
PRESENT_KEYS = ["site_west", "west_00:11:22:33:44:55", "west", "sdwan_config_cfg1"]
# The same shapes for things it no longer creates: an access point removed from
# the selected site, an access point of another host, a deleted site, a site
# still reported but not selected, and a deleted SD-WAN config.
STALE_KEYS = [
    "west_aa:bb:cc:dd:ee:ff",
    "west_11:22:33:44:55:66",
    "site_east",
    "east_00:11:22:33:44:55",
    "east",
    "site_north",
    "north_11:22:33:44:55:66",
    "north",
    "sdwan_config_cfg2",
]


def _device(*keys, other=()):
    identifiers = {(DOMAIN, key) for key in keys} | set(other)
    return SimpleNamespace(
        id="device_1", identifiers=identifiers, config_entries={ENTRY_ID}
    )


class RemoveConfigEntryDeviceTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.module = importlib.import_module(MODULE)
        self.entry = SimpleNamespace(
            entry_id=ENTRY_ID,
            data={CONF_SITES: SELECTED_SITES},
            state=ConfigEntryState.LOADED,
        )

    def _hass(self, data=COORDINATOR_DATA, loaded=True, last_update_success=True):
        coordinators = {}
        if loaded:
            coordinators[ENTRY_ID] = SimpleNamespace(
                data=data, last_update_success=last_update_success
            )
        return SimpleNamespace(data={DOMAIN: coordinators})

    async def _remove(self, hass, device):
        remove = getattr(self.module, "async_remove_config_entry_device", None)
        self.assertIsNotNone(
            remove,
            "async_remove_config_entry_device is missing, so Home Assistant "
            "refuses to delete any of this integration's devices",
        )
        return await remove(hass, self.entry, device)

    async def test_allows_removing_devices_no_longer_reported(self):
        for key in STALE_KEYS:
            with self.subTest(key=key):
                self.assertTrue(await self._remove(self._hass(), _device(key)))

    async def test_refuses_removing_devices_still_reported(self):
        for key in PRESENT_KEYS:
            with self.subTest(key=key):
                self.assertFalse(await self._remove(self._hass(), _device(key)))

    async def test_refuses_when_any_identifier_is_still_reported(self):
        device = _device("site_east", "west", other=[("other_domain", "west_x")])
        self.assertFalse(await self._remove(self._hass(), device))

    async def test_ignores_identifiers_of_other_domains(self):
        device = _device("east", other=[("other_domain", "west")])
        self.assertTrue(await self._remove(self._hass(), device))

    async def test_refuses_when_entry_not_loaded_or_no_data(self):
        unavailable = (
            SimpleNamespace(data={}),
            self._hass(loaded=False),
            self._hass(data=None),
            self._hass(data={}),
            self._hass(last_update_success=False),
        )
        for hass in unavailable:
            with self.subTest(hass=hass):
                self.assertFalse(await self._remove(hass, _device("site_east")))
        stale_hass = self._hass(last_update_success=False)
        self.assertFalse(
            await self._remove(stale_hass, _device("west_aa:bb:cc:dd:ee:ff"))
        )

    async def test_refuses_when_config_entry_state_not_loaded(self):
        states = (
            ConfigEntryState.SETUP_IN_PROGRESS,
            ConfigEntryState.NOT_LOADED,
            ConfigEntryState.SETUP_RETRY,
            ConfigEntryState.UNLOAD_IN_PROGRESS,
            ConfigEntryState.FAILED_UNLOAD,
        )
        hass = self._hass()
        for state in states:
            with self.subTest(state=state):
                self.entry.state = state
                self.assertFalse(await self._remove(hass, _device("site_east")))

    async def test_refuses_device_reported_with_mac_only(self):
        data = {
            "sites": [{"siteId": "west", "hostId": "host_a"}],
            "devices": [
                {"hostId": "host_a", "devices": [{"mac": "00:11:22:33:44:55"}]}
            ],
        }
        self.assertFalse(
            await self._remove(
                self._hass(data=data), _device("west_00:11:22:33:44:55")
            )
        )

    async def test_tolerates_null_selected_sites(self):
        self.entry.data = {CONF_SITES: None}
        self.assertTrue(await self._remove(self._hass(), _device("site_west")))
        self.assertFalse(await self._remove(self._hass(), _device("sdwan_config_cfg1")))

    async def test_inventory_response_controls_removal(self):
        for endpoint, key in [(2, PRESENT_KEYS[1]), (3, "sdwan_config_cfg1")]:
            for response, allowed in [({}, False), ({"data": None}, False),
                                      ({"data": {}}, False), ({"data": []}, True)]:
                with self.subTest(endpoint=endpoint, response=response):
                    replies = [{"data": COORDINATOR_DATA[k]} for k in
                               ("sites", "data", "devices", "sdwan_configs")]
                    replies[endpoint] = response
                    coordinator = SimpleNamespace(
                        _fetch_data=AsyncMock(side_effect=replies),
                        _fetch_isp_metrics=AsyncMock(return_value={}),
                    )
                    cls = self.module.UniFiSiteManagerDataUpdateCoordinator
                    data = await cls._async_update_data(coordinator)
                    self.assertEqual(await self._remove(self._hass(data), _device(key)), allowed)

    async def test_incomplete_inventory_blocks_removal(self):
        for invalid in [
            {"sites": None}, {"devices": None}, {"sdwan_configs": None},
            {"sites": [{"siteId": "west"}]},
            {"devices": [{"devices": []}]},
            {"devices": [{"hostId": "host_a", "devices": None}]},
            {"devices": [{"hostId": "host_a", "devices": [{"id": "dev_y"}]}]},
            {"sdwan_configs": [{"name": "no-id"}]},
        ]:
            with self.subTest(invalid=invalid):
                hass = self._hass({**COORDINATOR_DATA, **invalid})
                self.assertFalse(await self._remove(hass, _device("site_east")))

    async def test_refuses_sdwan_config_with_missing_or_empty_id(self):
        # sensor.py creates sdwan_config_{config.get('id')} without filtering
        # out missing or empty IDs, so matching devices must be retained.
        self.assertFalse(
            await self._remove(
                self._hass(data={"sdwan_configs": [{"name": "no-id"}]}),
                _device("sdwan_config_None"),
            )
        )
        self.assertFalse(
            await self._remove(
                self._hass(data={"sdwan_configs": [{"id": "", "name": "empty-id"}]}),
                _device("sdwan_config_"),
            )
        )
        self.assertTrue(
            await self._remove(self._hass(), _device("sdwan_config_None"))
        )
        self.assertTrue(await self._remove(self._hass(), _device("sdwan_config_")))

if __name__ == "__main__":
    unittest.main()
