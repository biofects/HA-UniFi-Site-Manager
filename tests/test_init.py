"""Tests for config entry unload cleanup in the UniFi Site Manager integration.

Run from the repository root inside a Home Assistant Python environment:
    python3 -m unittest discover -s tests -v
"""

import pathlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from custom_components.ha_unifi_site_manager import (  # noqa: E402
    async_unload_entry,
)
from custom_components.ha_unifi_site_manager.const import (  # noqa: E402
    CONF_SITES,
    DOMAIN,
)

ENTRY_ID = "entry_1"
MODULE = "custom_components.ha_unifi_site_manager"

# Keys as the sensor platform builds them for a selected site ("west"),
# a site that is no longer selected ("east"), and an SD-WAN config.
SELECTED_DEVICE_KEYS = ["site_west", "west_00:11:22:33:44:55", "west"]
SELECTED_ENTITY_KEYS = ["site_west", "west_00:11:22:33:44:55", "west_isp_metrics"]
REMOVED_DEVICE_KEYS = ["site_east", "east_aa:bb:cc:dd:ee:ff", "east"]
REMOVED_ENTITY_KEYS = ["site_east", "east_aa:bb:cc:dd:ee:ff", "east_isp_metrics"]
SDWAN_KEY = "sdwan_config_cfg1"
# A malformed key with no site ID after the prefix.
EMPTY_SITE_KEY = "site_"


class FakeDeviceRegistry:
    def __init__(self, keys):
        self.devices = {
            f"dev_{key}": SimpleNamespace(
                id=f"dev_{key}",
                identifiers={(DOMAIN, key)},
                config_entries={ENTRY_ID},
            )
            for key in keys
        }
        self.removed = []

    def async_remove_device(self, device_id):
        del self.devices[device_id]
        self.removed.append(device_id)


class FakeEntityRegistry:
    def __init__(self, keys):
        self.entities = {
            f"sensor.{key}": SimpleNamespace(
                entity_id=f"sensor.{key}",
                unique_id=key,
                config_entry_id=ENTRY_ID,
            )
            for key in keys
        }
        self.removed = []

    def async_remove(self, entity_id):
        del self.entities[entity_id]
        self.removed.append(entity_id)


class FakeConfigEntries:
    async def async_unload_platforms(self, entry, platforms):
        return True


class UnloadEntryCleanupTest(unittest.IsolatedAsyncioTestCase):
    async def _unload(self, device_keys, entity_keys):
        device_registry = FakeDeviceRegistry(device_keys)
        entity_registry = FakeEntityRegistry(entity_keys)
        hass = SimpleNamespace(
            data={DOMAIN: {ENTRY_ID: object()}},
            config_entries=FakeConfigEntries(),
        )
        entry = SimpleNamespace(
            entry_id=ENTRY_ID,
            data={CONF_SITES: {"west": "West"}},
        )
        with patch(
            f"{MODULE}.async_get_device_registry", return_value=device_registry
        ), patch(
            f"{MODULE}.async_get_entity_registry", return_value=entity_registry
        ):
            self.assertTrue(await async_unload_entry(hass, entry))
        return device_registry.removed, entity_registry.removed

    async def test_keeps_devices_and_entities_of_selected_site(self):
        removed_devices, removed_entities = await self._unload(
            SELECTED_DEVICE_KEYS, SELECTED_ENTITY_KEYS
        )
        self.assertEqual(removed_devices, [])
        self.assertEqual(removed_entities, [])

    async def test_keeps_keys_not_tied_to_a_site(self):
        removed_devices, removed_entities = await self._unload(
            [SDWAN_KEY, EMPTY_SITE_KEY], [SDWAN_KEY, EMPTY_SITE_KEY]
        )
        self.assertEqual(removed_devices, [])
        self.assertEqual(removed_entities, [])

    async def test_removes_devices_and_entities_of_deselected_site(self):
        removed_devices, removed_entities = await self._unload(
            SELECTED_DEVICE_KEYS + REMOVED_DEVICE_KEYS,
            SELECTED_ENTITY_KEYS + REMOVED_ENTITY_KEYS,
        )
        self.assertCountEqual(
            removed_devices, [f"dev_{key}" for key in REMOVED_DEVICE_KEYS]
        )
        self.assertCountEqual(
            removed_entities, [f"sensor.{key}" for key in REMOVED_ENTITY_KEYS]
        )


if __name__ == "__main__":
    unittest.main()
