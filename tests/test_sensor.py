"""Regression tests for UniFiDeviceSensor device_info parent linking."""

from __future__ import annotations

from contextlib import ExitStack, asynccontextmanager
from datetime import timedelta
import logging
import tempfile
import typing
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import homeassistant.core as ha
import homeassistant.helpers.area_registry as ar
import homeassistant.helpers.device_registry as dr
import homeassistant.helpers.entity_registry as er
from homeassistant.helpers import entity_platform as ep, frame, translation
from homeassistant.helpers.entity import DeviceInfo

try:
    from homeassistant.helpers.typing import Undefined as _UNDEFINED
except ImportError:  # HA < 2026.12
    from homeassistant.helpers.typing import UNDEFINED as _UNDEFINED

from custom_components.ha_unifi_site_manager import sensor as sensor_mod
from custom_components.ha_unifi_site_manager.const import CONF_SITES, DOMAIN

_HAS_DATACLASS_DEVICE_INFO = isinstance(
    getattr(DeviceInfo, "__dataclass_fields__", None), dict
)
_HAS_HA_2026_11_REGISTRY = _HAS_DATACLASS_DEVICE_INFO and hasattr(
    dr.DeviceRegistry, "async_get_or_create_from_info"
)
_SKIP_REQUIRES_HA_2026_11 = (
    "Requires Home Assistant 2026.11+ "
    "(dataclass DeviceInfo and DeviceRegistry.async_get_or_create_from_info)"
)


class _WarningCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _sample_coord_data(site_id: str = "west") -> dict:
    return {
        "data": [
            {
                "id": "host123",
                "reportedState": {
                    "hostname": "gw-main",
                    "hardware": {"shortname": "UDMPRO"},
                },
            }
        ],
        "sites": [
            {
                "siteId": site_id,
                "hostId": "host123",
                "isOwner": True,
                "statistics": {"counts": {"offlineDevice": 0}},
            }
        ],
        "devices": [
            {
                "hostId": "host123",
                "devices": [
                    {
                        "id": "dev1",
                        "name": "Office-AP",
                        "mac": "00:11:22:33:44:55",
                        "model": "U6-Lite",
                        "shortname": "U6",
                        "productLine": "network",
                        "version": "6.6.77",
                        "status": "online",
                    }
                ],
            }
        ],
        "sdwan_configs": [],
    }


def _make_entry(entry_id: str = "entry_1", site_id: str = "west") -> SimpleNamespace:
    return SimpleNamespace(
        entry_id=entry_id,
        domain=DOMAIN,
        disabled_by=None,
        subentries={},
        pref_disable_new_entities=False,
        pref_disable_polling=False,
        data={CONF_SITES: {site_id: True}},
        async_create_task=lambda hass, coro, name=None, eager_start=True: hass.async_create_task(
            coro, name, eager_start=eager_start
        ),
    )


def _make_coord(hass, *, data: dict | None = None, config_entry=None) -> SimpleNamespace:
    return SimpleNamespace(
        hass=hass,
        config_entry=config_entry,
        last_update_success=True,
        async_add_listener=lambda *a, **k: (lambda: None),
        data=_sample_coord_data() if data is None else data,
    )


@asynccontextmanager
async def _ha_env(entries: list[SimpleNamespace]):
    with tempfile.TemporaryDirectory() as cfg:
        hass = ha.HomeAssistant(cfg)
        entry_map = {e.entry_id: e for e in entries}

        async def _noop() -> None:
            return None

        hass.config_entries = SimpleNamespace(
            async_get_entry=lambda cid: entry_map.get(cid),
            async_wait_initialized=_noop,
        )
        frame.async_setup(hass)
        translation.async_setup(hass)
        area_reg = ar.AreaRegistry(hass)
        hass.data[ar.DATA_REGISTRY] = area_reg
        await area_reg.async_load()
        reg = dr.DeviceRegistry(hass)
        hass.data[dr.DATA_REGISTRY] = reg
        await reg.async_load()
        ent_reg = er.EntityRegistry(hass)
        hass.data[er.DATA_REGISTRY] = ent_reg
        await ent_reg.async_load()
        try:
            yield hass, reg
        finally:
            await hass.async_stop()


class UniFiDeviceSensorDeviceInfoTests(unittest.IsolatedAsyncioTestCase):
    """Tests for UniFiDeviceSensor.device_info (full registry tests require HA 2026.11+; compatibility tests run on older HA via patches)."""

    @unittest.skipUnless(_HAS_HA_2026_11_REGISTRY, _SKIP_REQUIRES_HA_2026_11)
    async def test_async_setup_entry_links_child_to_site_not_isp_metrics(self) -> None:
        capture = _WarningCapture()
        ha_logger = logging.getLogger("homeassistant")
        ha_logger.addHandler(capture)
        try:
            entry = _make_entry("entry_1", "west")
            async with _ha_env([entry]) as (hass, reg):
                coord = _make_coord(hass, config_entry=entry)
                hass.data[DOMAIN] = {entry.entry_id: coord}

                platform = ep.EntityPlatform(
                    hass=hass,
                    logger=logging.getLogger(__name__),
                    domain="sensor",
                    platform_name=DOMAIN,
                    platform=sensor_mod,
                    scan_interval=timedelta(seconds=30),
                    entity_namespace=None,
                )
                setup_ok = await platform.async_setup_entry(entry)
                await hass.async_block_till_done()

                self.assertTrue(setup_ok)
                self.assertCountEqual(
                    [type(ent) for ent in platform.entities.values()],
                    [
                        sensor_mod.UniFiSiteSensor,
                        sensor_mod.UniFiDeviceSensor,
                        sensor_mod.UniFiISPMetricsDevice,
                    ],
                )

                site_dev = reg.async_get_device_by_identifier(
                    (DOMAIN, "site_west"), entry.entry_id
                )
                isp_dev = reg.async_get_device_by_identifier(
                    (DOMAIN, "west"), entry.entry_id
                )
                child_dev = reg.async_get_device_by_identifier(
                    (DOMAIN, "west_00:11:22:33:44:55"), entry.entry_id
                )
                self.assertIsNotNone(site_dev)
                self.assertIsNotNone(isp_dev)
                self.assertIsNotNone(child_dev)
                assert site_dev is not None and isp_dev is not None and child_dev is not None
                self.assertEqual(child_dev.via_device_id, site_dev.id)
                self.assertNotEqual(child_dev.via_device_id, isp_dev.id)
                self.assertEqual(
                    capture.messages,
                    [],
                    f"Unexpected Home Assistant warnings: {capture.messages}",
                )
        finally:
            ha_logger.removeHandler(capture)

    @unittest.skipUnless(_HAS_HA_2026_11_REGISTRY, _SKIP_REQUIRES_HA_2026_11)
    async def test_child_resolves_site_parent_over_existing_isp_metrics_device(self) -> None:
        capture = _WarningCapture()
        ha_logger = logging.getLogger("homeassistant")
        ha_logger.addHandler(capture)
        try:
            entry = _make_entry("entry_1", "west")
            async with _ha_env([entry]) as (hass, reg):
                site_dev = reg.async_get_or_create(
                    config_entry_id=entry.entry_id,
                    identifiers={(DOMAIN, "site_west")},
                    name="gw-main-site",
                )
                isp_dev = reg.async_get_or_create(
                    config_entry_id=entry.entry_id,
                    identifiers={(DOMAIN, "west")},
                    name="gw-main-site ISP Metrics",
                )
                existing_child = reg.async_get_or_create_from_info(
                    config_entry_id=entry.entry_id,
                    device_info=DeviceInfo(
                        identifiers={(DOMAIN, "west_00:11:22:33:44:55")},
                        via_device_id=isp_dev.id,
                        name="gw-main-office-ap",
                    ),
                )
                self.assertEqual(existing_child.via_device_id, isp_dev.id)

                coord = _make_coord(hass, config_entry=entry)
                sensor = sensor_mod.UniFiDeviceSensor(
                    coord, "west", "gw-main-site", "dev1", "gw-main-office-ap", "00:11:22:33:44:55"
                )
                sensor.hass = hass
                sensor.platform = SimpleNamespace(config_entry=entry)

                dinfo = sensor.device_info
                self.assertIsNotNone(dinfo)
                assert dinfo is not None
                self.assertEqual(dinfo.via_device_id, site_dev.id)
                self.assertNotEqual(dinfo.via_device_id, isp_dev.id)
                if hasattr(dinfo, "via_device"):
                    self.assertIs(dinfo.via_device, _UNDEFINED)
                child_dev = reg.async_get_or_create_from_info(
                    config_entry_id=entry.entry_id,
                    device_info=dinfo,
                )
                self.assertEqual(child_dev.id, existing_child.id)
                self.assertEqual(child_dev.via_device_id, site_dev.id)
                self.assertNotEqual(child_dev.via_device_id, isp_dev.id)
                self.assertEqual(capture.messages, [])
        finally:
            ha_logger.removeHandler(capture)

    @unittest.skipUnless(_HAS_HA_2026_11_REGISTRY, _SKIP_REQUIRES_HA_2026_11)
    async def test_missing_site_parent_omits_via_device_id_and_preserves_existing_link(self) -> None:
        capture = _WarningCapture()
        ha_logger = logging.getLogger("homeassistant")
        ha_logger.addHandler(capture)
        try:
            entry = _make_entry("entry_1", "west")
            async with _ha_env([entry]) as (hass, reg):
                existing_parent = reg.async_get_or_create(
                    config_entry_id=entry.entry_id,
                    identifiers={(DOMAIN, "site_west")},
                    name="gw-main-site",
                )
                isp_dev = reg.async_get_or_create(
                    config_entry_id=entry.entry_id,
                    identifiers={(DOMAIN, "missing_site")},
                    name="gw-missing-site ISP Metrics",
                )
                reg.async_get_or_create_from_info(
                    config_entry_id=entry.entry_id,
                    device_info=DeviceInfo(
                        identifiers={(DOMAIN, "missing_site_00:11:22:33:44:55")},
                        via_device_id=existing_parent.id,
                        name="Office-AP",
                    ),
                )

                coord = _make_coord(
                    hass,
                    data=_sample_coord_data(site_id="missing_site"),
                    config_entry=entry,
                )
                sensor = sensor_mod.UniFiDeviceSensor(
                    coord,
                    "missing_site",
                    "gw-missing-site",
                    "dev1",
                    "gw-main-office-ap",
                    "00:11:22:33:44:55",
                )
                sensor.hass = hass
                sensor.platform = SimpleNamespace(config_entry=entry)

                dinfo = sensor.device_info
                self.assertIsNotNone(dinfo)
                assert dinfo is not None
                self.assertIs(dinfo.via_device_id, _UNDEFINED)
                if hasattr(dinfo, "via_device"):
                    self.assertIs(dinfo.via_device, _UNDEFINED)

                updated_child = reg.async_get_or_create_from_info(
                    config_entry_id=entry.entry_id,
                    device_info=dinfo,
                )
                self.assertEqual(updated_child.via_device_id, existing_parent.id)
                self.assertNotEqual(updated_child.via_device_id, isp_dev.id)
                self.assertEqual(capture.messages, [])
        finally:
            ha_logger.removeHandler(capture)

    @unittest.skipUnless(_HAS_HA_2026_11_REGISTRY, _SKIP_REQUIRES_HA_2026_11)
    async def test_config_entry_isolation_and_missing_config_entry_guard(self) -> None:
        capture = _WarningCapture()
        ha_logger = logging.getLogger("homeassistant")
        ha_logger.addHandler(capture)
        try:
            entry_1 = _make_entry("entry_1", "west")
            entry_2 = _make_entry("entry_2", "west")
            async with _ha_env([entry_1, entry_2]) as (hass, reg):
                site_1 = reg.async_get_or_create(
                    config_entry_id=entry_1.entry_id,
                    identifiers={(DOMAIN, "site_west")},
                    name="site-one",
                )
                site_2 = reg.async_get_or_create(
                    config_entry_id=entry_2.entry_id,
                    identifiers={(DOMAIN, "site_west")},
                    name="site-two",
                )
                self.assertNotEqual(site_1.id, site_2.id)

                coord_2 = _make_coord(hass, config_entry=entry_2)
                sensor_2 = sensor_mod.UniFiDeviceSensor(
                    coord_2, "west", "site-two", "dev1", "Office-AP", "00:11:22:33:44:55"
                )
                sensor_2.hass = None
                sensor_2.platform = None

                dinfo_2 = sensor_2.device_info
                self.assertIsNotNone(dinfo_2)
                assert dinfo_2 is not None
                self.assertEqual(dinfo_2.via_device_id, site_2.id)

                reg.async_get_or_create_from_info(
                    config_entry_id=entry_1.entry_id,
                    device_info=DeviceInfo(
                        identifiers={(DOMAIN, "west_00:11:22:33:44:55")},
                        via_device_id=site_1.id,
                        name="Office-AP",
                    ),
                )

                coord_none = _make_coord(hass, config_entry=None)
                sensor_none = sensor_mod.UniFiDeviceSensor(
                    coord_none, "west", "site-one", "dev1", "Office-AP", "00:11:22:33:44:55"
                )
                sensor_none.hass = hass
                sensor_none.platform = None

                with ExitStack() as stack:
                    spy_by_id = stack.enter_context(
                        patch.object(
                            reg,
                            "async_get_device_by_identifier",
                            wraps=reg.async_get_device_by_identifier,
                        )
                    )
                    spy_devices = stack.enter_context(
                        patch.object(
                            reg, "async_get_devices", wraps=reg.async_get_devices
                        )
                    )
                    spy_device = (
                        stack.enter_context(
                            patch.object(
                                reg, "async_get_device", wraps=reg.async_get_device
                            )
                        )
                        if hasattr(reg, "async_get_device")
                        else None
                    )
                    dinfo_none = sensor_none.device_info

                spy_by_id.assert_not_called()
                spy_devices.assert_not_called()
                if spy_device is not None:
                    spy_device.assert_not_called()
                self.assertIsNotNone(dinfo_none)
                assert dinfo_none is not None
                self.assertIs(dinfo_none.via_device_id, _UNDEFINED)
                if hasattr(dinfo_none, "via_device"):
                    self.assertIs(dinfo_none.via_device, _UNDEFINED)

                preserved_child = reg.async_get_or_create_from_info(
                    config_entry_id=entry_1.entry_id,
                    device_info=dinfo_none,
                )
                self.assertEqual(preserved_child.via_device_id, site_1.id)
                self.assertEqual(capture.messages, [])
        finally:
            ha_logger.removeHandler(capture)

    async def test_ha_2026_8_to_2026_10_typeddict_device_info_uses_via_device_id(self) -> None:
        site_entry = SimpleNamespace(id="reg_site_2026_8")
        coord = _make_coord(SimpleNamespace())
        sensor = sensor_mod.UniFiDeviceSensor(
            coord, "west", "gw-main-site", "dev1", "Office-AP", "00:11:22:33:44:55"
        )
        sensor.hass = coord.hass
        sensor.platform = SimpleNamespace(config_entry=SimpleNamespace(entry_id="entry_1"))

        calls: list[tuple[tuple[str, str], str]] = []

        class Stub2026_8Registry:
            def async_get_device_by_identifier(self, identifier, config_entry_id):
                calls.append((identifier, config_entry_id))
                if (identifier, config_entry_id) == ((DOMAIN, "site_west"), "entry_1"):
                    return site_entry
                return None

        class TypedDict2026_8DeviceInfo(typing.TypedDict, total=False):
            identifiers: set[tuple[str, str]]
            name: str
            manufacturer: str
            model: str
            sw_version: str | None
            suggested_area: str
            via_device: tuple[str, str]
            via_device_id: str

        with (
            patch.object(dr, "DeviceRegistry", Stub2026_8Registry),
            patch.object(sensor_mod, "DeviceInfo", TypedDict2026_8DeviceInfo),
            patch.object(dr, "async_get", return_value=Stub2026_8Registry()),
        ):
            self.assertTrue(sensor_mod._supports_via_device_id())
            td_info = sensor.device_info

        self.assertIsInstance(td_info, dict)
        assert td_info is not None
        self.assertEqual(calls, [((DOMAIN, "site_west"), "entry_1")])
        self.assertEqual(td_info["via_device_id"], "reg_site_2026_8")
        self.assertNotIn("via_device", td_info)

    async def test_legacy_typeddict_device_info_uses_via_device_and_guards(self) -> None:
        coord = _make_coord(SimpleNamespace(), config_entry=_make_entry())
        sensor = sensor_mod.UniFiDeviceSensor(
            coord, "west", "gw-main-site", "dev1", "Office-AP", "00:11:22:33:44:55"
        )

        sensor.hass = None
        sensor.platform = None
        coord.hass = None
        with patch.object(dr, "async_get") as spy_async_get:
            no_hass_info = sensor.device_info
        spy_async_get.assert_not_called()
        self.assertIsNotNone(no_hass_info)
        assert no_hass_info is not None
        if isinstance(no_hass_info, dict):
            self.assertNotIn("via_device_id", no_hass_info)
            if sensor_mod._supports_via_device_id():
                self.assertNotIn("via_device", no_hass_info)
            else:
                self.assertEqual(no_hass_info["via_device"], (DOMAIN, "site_west"))
        else:
            self.assertIs(no_hass_info.via_device_id, _UNDEFINED)
            if hasattr(no_hass_info, "via_device"):
                self.assertIs(no_hass_info.via_device, _UNDEFINED)

        class LegacyDeviceInfo(typing.TypedDict, total=False):
            identifiers: set[tuple[str, str]]
            name: str
            manufacturer: str
            model: str
            sw_version: str | None
            suggested_area: str
            via_device: tuple[str, str]

        class LegacyRegistry:
            pass

        coord.hass = SimpleNamespace()
        sensor.hass = coord.hass
        sensor.platform = SimpleNamespace(config_entry=coord.config_entry)

        with (
            patch.object(sensor_mod, "DeviceInfo", LegacyDeviceInfo),
            patch.object(dr, "async_get", return_value=LegacyRegistry()),
        ):
            self.assertFalse(sensor_mod._supports_via_device_id())
            old_info = sensor.device_info

        self.assertIsInstance(old_info, dict)
        assert old_info is not None
        self.assertNotIn("via_device_id", old_info)
        self.assertEqual(old_info["via_device"], (DOMAIN, "site_west"))

        class TypedDictWithViaDeviceId(typing.TypedDict, total=False):
            identifiers: set[tuple[str, str]]
            name: str
            manufacturer: str
            model: str
            sw_version: str | None
            suggested_area: str
            via_device: tuple[str, str]
            via_device_id: str

        with (
            patch.object(dr, "DeviceRegistry", LegacyRegistry),
            patch.object(dr, "async_get", return_value=LegacyRegistry()),
            patch.object(sensor_mod, "DeviceInfo", TypedDictWithViaDeviceId),
        ):
            self.assertFalse(sensor_mod._supports_via_device_id())
            fallback_info = sensor.device_info
        self.assertIsInstance(fallback_info, dict)
        assert fallback_info is not None
        self.assertNotIn("via_device_id", fallback_info)
        self.assertEqual(fallback_info["via_device"], (DOMAIN, "site_west"))

        coord.data = {"devices": []}
        self.assertIsNone(sensor.device_info)


if __name__ == "__main__":
    unittest.main()
