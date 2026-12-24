"""Tests for Renogy BLE coordinator error handling."""

import asyncio
import subprocess
import sys
import types
from enum import Enum
from pathlib import Path
from textwrap import dedent
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from renogy_ble import (
    SettingValue,
    get_device_settings,
    get_inverter_diagnostic_fields,
)


def _install_module_stubs() -> None:
    """Install minimal module stubs to import the BLE coordinator."""
    from tests.mocks import ha_bluetooth, ha_coordinator

    bleak_module = cast(Any, types.ModuleType("bleak"))

    class BleakError(Exception):
        """Stub BleakError for testing."""

    class BleakClient:
        """Stub BleakClient for sustained shunt tests."""

        def set_disconnected_callback(self, _callback) -> None:
            """Store disconnect callback."""

        async def start_notify(self, *_args, **_kwargs) -> None:
            """Start notifications."""

        async def stop_notify(self, *_args, **_kwargs) -> None:
            """Stop notifications."""

        async def disconnect(self) -> None:
            """Disconnect the client."""

    bleak_module.BleakError = BleakError
    bleak_module.BleakClient = BleakClient
    sys.modules["bleak"] = bleak_module
    bleak_characteristic_module = cast(
        Any, types.ModuleType("bleak.backends.characteristic")
    )
    bleak_characteristic_module.BleakGATTCharacteristic = object
    sys.modules["bleak.backends.characteristic"] = bleak_characteristic_module
    retry_connector_module = cast(Any, types.ModuleType("bleak_retry_connector"))
    retry_connector_module.clear_cache = AsyncMock(return_value=False)
    retry_connector_module.establish_connection = AsyncMock(return_value=BleakClient())
    sys.modules["bleak_retry_connector"] = retry_connector_module

    core_module = cast(Any, types.ModuleType("homeassistant.core"))

    class CoreState(str, Enum):
        """Stub CoreState enum for testing."""

        running = "running"

    def callback(func):
        """Return the function unchanged for testing."""
        return func

    core_module.CoreState = CoreState
    core_module.HomeAssistant = object
    core_module.callback = callback

    helpers_event_module = cast(Any, types.ModuleType("homeassistant.helpers.event"))
    helpers_event_module.async_track_time_interval = MagicMock()

    bluetooth_module = cast(Any, types.ModuleType("homeassistant.components.bluetooth"))
    bluetooth_module.BluetoothChange = ha_bluetooth.BluetoothChange
    bluetooth_module.BluetoothScanningMode = ha_bluetooth.BluetoothScanningMode
    bluetooth_module.BluetoothServiceInfoBleak = ha_bluetooth.BluetoothServiceInfoBleak
    bluetooth_module.async_get_scanner = MagicMock(return_value=MagicMock())
    bluetooth_module.async_scanner_count = MagicMock(return_value=1)
    bluetooth_module.async_last_service_info = MagicMock()
    bluetooth_module.async_ble_device_from_address = MagicMock()
    bluetooth_module.async_register_callback = MagicMock()

    components_module = cast(Any, types.ModuleType("homeassistant.components"))
    components_module.bluetooth = bluetooth_module

    homeassistant_module = cast(Any, types.ModuleType("homeassistant"))
    sys.modules["homeassistant"] = homeassistant_module
    sys.modules["homeassistant.components"] = components_module
    sys.modules["homeassistant.components.bluetooth"] = bluetooth_module
    sys.modules["homeassistant.components.bluetooth.active_update_coordinator"] = (
        ha_coordinator
    )
    sys.modules["homeassistant.core"] = core_module
    sys.modules["homeassistant.helpers.event"] = helpers_event_module
    config_entries_module = cast(Any, types.ModuleType("homeassistant.config_entries"))
    config_entries_module.ConfigEntry = object
    sys.modules["homeassistant.config_entries"] = config_entries_module
    helpers_module = cast(Any, types.ModuleType("homeassistant.helpers"))
    device_registry_module = cast(
        Any, types.ModuleType("homeassistant.helpers.device_registry")
    )
    device_registry_module.async_get = MagicMock()
    sys.modules["homeassistant.helpers"] = helpers_module
    sys.modules["homeassistant.helpers.device_registry"] = device_registry_module
    const_module = cast(Any, types.ModuleType("homeassistant.const"))
    const_module.CONF_ADDRESS = "address"
    const_module.EVENT_HOMEASSISTANT_STARTED = "homeassistant_started"

    class Platform(str, Enum):
        """Stub Platform enum for testing."""

        SENSOR = "sensor"
        NUMBER = "number"
        SELECT = "select"
        SWITCH = "switch"

    const_module.Platform = Platform
    sys.modules["homeassistant.const"] = const_module

    renogy_ble_module = cast(Any, types.ModuleType("renogy_ble"))
    # Preserve semantic capability metadata while replacing transport for unit tests.
    renogy_ble_module.SettingValue = SettingValue
    renogy_ble_module.get_device_settings = get_device_settings
    renogy_ble_ble_module = cast(Any, types.ModuleType("renogy_ble.ble"))
    renogy_ble_shunt_module = cast(Any, types.ModuleType("renogy_ble.shunt"))

    class RenogyBleClient:
        """Stub RenogyBleClient for testing."""

        def __init__(self, scanner, transport_mode="per_operation", device_id=0xFF):
            self.scanner = scanner
            self.transport_mode = transport_mode
            self.device_id = device_id
            self.close = AsyncMock()

        async def read_device(self, device):
            return MagicMock(success=True, error=None)

    class RenogyBLEDevice:
        """Stub RenogyBLEDevice for testing."""

        def __init__(
            self,
            ble_device,
            advertisement_rssi,
            device_type=None,
            manufacturer_data=None,
            advertisement_name=None,
            max_failures=3,
            unavailable_retry_interval=10,
            model_hint=None,
        ):
            self.ble_device = ble_device
            self.address = ble_device.address
            self.name = ble_device.name or "Unknown Renogy Device"
            self.advertised_name = advertisement_name or ble_device.name
            self.rssi = advertisement_rssi
            self.device_type = device_type
            self.manufacturer_data = manufacturer_data or {}
            self.max_failures = max_failures
            self.unavailable_retry_interval = unavailable_retry_interval
            self.model_hint = model_hint
            self.parsed_data = {}
            self.failure_count = 0
            self.is_available = True
            self.should_retry_connection = True

            def _update_availability(success, _error=None):
                if success:
                    self.failure_count = 0
                    self.is_available = True
                    return

                self.failure_count += 1
                if self.failure_count >= self.max_failures:
                    self.is_available = False

            self.update_availability = MagicMock(side_effect=_update_availability)

    def clean_device_name(name: str) -> str:
        """Return a cleaned device name for testing."""
        return name.strip()

    class RenogyBleReadResult:
        """Stub read result matching the real library interface."""

        def __init__(self, success: bool, parsed_data: dict[str, Any], error=None):
            self.success = success
            self.parsed_data = parsed_data
            self.error = error

    renogy_ble_ble_module.RenogyBleClient = RenogyBleClient
    renogy_ble_ble_module.INVERTER_DEVICE_ID = 0x20
    renogy_ble_ble_module.RenogyBLEDevice = RenogyBLEDevice
    renogy_ble_ble_module.RenogyBleReadResult = RenogyBleReadResult
    renogy_ble_ble_module.clean_device_name = clean_device_name
    renogy_ble_ble_module.LOAD_CONTROL_REGISTER = 0x010A
    renogy_ble_module.get_inverter_diagnostic_fields = get_inverter_diagnostic_fields

    class ShuntBleClient:
        """Stub shunt client matching the library interface."""

        def subscribe(self, **kwargs):
            """Return a subscription stub for adapter-only tests."""
            return MagicMock(run=AsyncMock(), close=AsyncMock())

        async def read_device(self, device):
            return RenogyBleReadResult(True, getattr(device, "parsed_data", {}), None)

    renogy_ble_shunt_module.ShuntBleClient = ShuntBleClient

    sys.modules["renogy_ble"] = renogy_ble_module
    sys.modules["renogy_ble.ble"] = renogy_ble_ble_module
    sys.modules["renogy_ble.shunt"] = renogy_ble_shunt_module


def _load_ble_module():
    """Load the BLE module with stubs in place."""
    _install_module_stubs()
    sys.modules.pop("custom_components.renogy.ble", None)
    sys.modules.pop("custom_components.renogy", None)

    import importlib

    return importlib.import_module("custom_components.renogy.ble")


class _GraceDevice:
    """Device fake with the same consecutive-failure grace contract."""

    def __init__(self, max_failures: int = 3) -> None:
        self.failure_count = 0
        self.max_failures = max_failures
        self.available = True
        self.parsed_data = {"battery_voltage": 12.6}

    @property
    def is_available(self) -> bool:
        """Return whether the failure grace remains."""
        return self.available and self.failure_count < self.max_failures

    def update_availability(self, success: bool, _error=None) -> None:
        """Update consecutive failures like RenogyBLEDevice."""
        if success:
            self.failure_count = 0
            self.available = True
            return

        self.failure_count += 1
        if self.failure_count >= self.max_failures:
            self.available = False


def test_refresh_without_service_info_exhausts_device_grace() -> None:
    """Repeated refresh failures must eventually mark cached entities unavailable."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
    )
    device = _GraceDevice()
    coordinator.device = device
    coordinator.data = dict(device.parsed_data)
    coordinator._service_info_for_operation = MagicMock(return_value=None)
    coordinator._can_use_cached_device_without_service_info = MagicMock(
        return_value=False
    )
    listener = MagicMock()
    coordinator.async_add_listener(listener)

    for _ in range(2):
        asyncio.run(coordinator.async_request_refresh())
        assert device.is_available is True

    asyncio.run(coordinator.async_request_refresh())

    assert device.is_available is False
    assert coordinator.last_update_success is False
    assert listener.call_count == 3


def test_unavailable_event_updates_device_grace() -> None:
    """A Bluetooth unavailable event must count toward device failure grace."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
    )
    device = _GraceDevice()
    coordinator.device = device
    listener = MagicMock()
    coordinator.async_add_listener(listener)
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="BT-TH-12345",
        rssi=-60,
    )

    coordinator._async_handle_unavailable(service_info)

    assert device.failure_count == 1
    assert coordinator.last_update_success is False
    listener.assert_called_once_with()


def test_refresh_exception_notifies_after_updating_device_grace() -> None:
    """An unexpected polling error must publish its availability transition."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
    )
    device = _GraceDevice(max_failures=1)
    coordinator.device = device
    coordinator._service_info_for_operation = MagicMock(return_value=MagicMock())
    coordinator._async_poll_device = AsyncMock(side_effect=RuntimeError("poll failed"))
    listener = MagicMock()
    coordinator.async_add_listener(listener)

    asyncio.run(coordinator.async_request_refresh())

    assert device.is_available is False
    assert coordinator.last_update_success is False
    listener.assert_called_once_with()


def test_listener_exception_does_not_update_device_grace() -> None:
    """A listener bug after a successful poll is not a BLE communication failure."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
    )
    device = _GraceDevice(max_failures=1)
    coordinator.device = device
    coordinator._service_info_for_operation = MagicMock(return_value=MagicMock())
    coordinator._async_poll_device = AsyncMock(return_value={"battery_voltage": 12.6})
    coordinator.async_add_listener(MagicMock(side_effect=RuntimeError("listener")))

    with pytest.raises(RuntimeError, match="listener"):
        asyncio.run(coordinator.async_request_refresh())

    assert device.failure_count == 0
    assert device.is_available is True
    assert coordinator.last_update_success is True


def test_read_device_data_handles_ble_errors():
    """Ensure BLE read exceptions update availability and return False."""
    ble_module = _load_ble_module()
    hass = MagicMock()
    logger = MagicMock()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=hass,
        logger=logger,
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
    )

    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="BT-TH-12345",
        rssi=-60,
    )

    coordinator._ble_client.read_device = AsyncMock(
        side_effect=ble_module.BleakError("read failed")
    )

    success = asyncio.run(coordinator._read_device_data(service_info))

    assert success is False
    assert coordinator.last_update_success is False
    assert coordinator.device.is_available is True
    coordinator.device.update_availability.assert_called_once()
    call_args = coordinator.device.update_availability.call_args[0]
    assert call_args[0] is False
    assert "read failed" in str(call_args[1])


def test_read_failures_respect_configured_availability_grace():
    """Entities stay available until the configured failure threshold is reached."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
        max_failures=2,
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="BT-TH-12345",
        rssi=-60,
    )
    coordinator._ble_client.read_device = AsyncMock(
        side_effect=ble_module.BleakError("read failed")
    )

    assert asyncio.run(coordinator._read_device_data(service_info)) is False
    assert coordinator.last_update_success is False
    assert coordinator.device.is_available is True

    assert asyncio.run(coordinator._read_device_data(service_info)) is False
    assert coordinator.last_update_success is False
    assert coordinator.device.is_available is False


def test_sustained_shunt_device_uses_library_client():
    """Both Shunt modes use the library client and its per-device energy state."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="shunt300",
        shunt_connection_mode="sustained",
    )

    assert coordinator._ble_client.__class__.__name__ == "ShuntBleClient"


def test_update_device_detects_battery_from_manufacturer_data_only():
    """Battery manufacturer data should override missing battery name prefixes."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="BT-TH-123456",
        rssi=-60,
    )
    service_info.advertisement.manufacturer_data = {0xE14C: b"\x01"}

    device = coordinator._update_device_from_service_info(service_info)

    assert coordinator.device_type == "battery"
    assert device.device_type == "battery"
    assert device.manufacturer_data == {0xE14C: b"\x01"}


def test_update_device_applies_configured_grace_and_reconnect_interval():
    """The coordinator constructs the device with its grace/reconnect settings."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
        max_failures=5,
        unavailable_retry_interval=2,
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="BT-TH-123456",
        rssi=-60,
    )

    device = coordinator._update_device_from_service_info(service_info)

    assert device.max_failures == 5
    assert device.unavailable_retry_interval == 2


def test_poll_skips_connection_during_unavailable_retry_cooldown():
    """An unavailable intermittent device should not reconnect before cooldown."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
        unavailable_retry_interval=2,
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="BT-TH-123456",
        rssi=-60,
    )
    coordinator._update_device_from_service_info(service_info)
    coordinator.device.should_retry_connection = False
    coordinator._ble_client.read_device = AsyncMock()

    result = asyncio.run(coordinator._async_poll_device(service_info))

    assert result == {}
    coordinator._ble_client.read_device.assert_not_awaited()


def test_update_device_preserves_cached_manufacturer_data() -> None:
    """Later advertisements should not erase cached manufacturer data."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
    )
    initial_service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name=None,
        rssi=-60,
    )
    initial_service_info.advertisement.manufacturer_data = {0xE14C: b"\x01"}
    coordinator._update_device_from_service_info(initial_service_info)

    later_service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name=None,
        rssi=-55,
    )
    later_service_info.advertisement.manufacturer_data = {}

    device = coordinator._update_device_from_service_info(later_service_info)

    assert coordinator.device_type == "battery"
    assert device.device_type == "battery"
    assert device.manufacturer_data == {0xE14C: b"\x01"}


def test_intermittent_shunt_device_uses_library_shunt_client():
    """Ensure intermittent SHUNT300 mode keeps using the library shunt client."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="shunt300",
        shunt_connection_mode="intermittent",
    )

    assert coordinator._ble_client.__class__.__name__ == "ShuntBleClient"


def test_non_shunt_device_defaults_to_intermittent_client():
    """Ensure non-shunt devices default to reconnect-per-refresh transport."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
    )

    assert coordinator._ble_client.__class__.__name__ == "RenogyBleClient"
    assert coordinator._ble_client.transport_mode == "per_operation"


def test_inverter_client_leaves_address_selection_to_library() -> None:
    """Library owns address selection; HA supplies no Modbus address."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="inverter",
    )

    assert coordinator._ble_client.device_id == 0xFF


def test_inverter_model_hint_is_applied_and_preserved_on_refresh() -> None:
    """The configured inverter profile must survive service-info refreshes."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="inverter",
        model_hint="RIV4835CSH1S",
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="RNGRIU123456",
        rssi=-60,
    )

    device = coordinator._update_device_from_service_info(service_info)
    assert device.model_hint == "RIV4835CSH1S"

    device.model_hint = None
    refreshed_device = coordinator._update_device_from_service_info(service_info)

    assert refreshed_device is device
    assert refreshed_device.model_hint == "RIV4835CSH1S"


def test_non_shunt_persistent_mode_uses_library_persistent_transport():
    """Ensure non-shunt persistent mode opts into the library session transport."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
        non_shunt_connection_mode="persistent_session",
    )

    assert coordinator._ble_client.__class__.__name__ == "RenogyBleClient"
    assert coordinator._ble_client.transport_mode == "persistent_session"


def test_non_shunt_persistent_mode_does_not_rebuild_client_on_update():
    """Ensure persistent non-shunt updates keep the same library client instance."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
        non_shunt_connection_mode="persistent_session",
    )
    original_client = coordinator._ble_client
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="BT-TH-12345",
        rssi=-60,
    )

    coordinator._update_device_from_service_info(service_info)
    coordinator._update_device_from_service_info(service_info)

    assert coordinator._ble_client is original_client


def test_async_shutdown_closes_persistent_library_client():
    """Ensure coordinator shutdown releases any persistent library session."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
        non_shunt_connection_mode="persistent_session",
    )

    asyncio.run(coordinator.async_shutdown())

    coordinator._ble_client.close.assert_awaited_once()


def test_persistent_refresh_uses_cached_device_when_service_info_expires():
    """Ensure persistent sessions still poll after HA drops advertisement cache."""
    ble_module = _load_ble_module()
    hass = MagicMock()
    logger = MagicMock()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=hass,
        logger=logger,
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
        non_shunt_connection_mode="persistent_session",
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="BT-TH-12345",
        rssi=-60,
    )
    coordinator._update_device_from_service_info(service_info)
    coordinator._async_poll_device = AsyncMock(return_value={})
    ble_module.bluetooth.async_last_service_info.return_value = None

    asyncio.run(coordinator.async_request_refresh())

    coordinator._async_poll_device.assert_awaited_once_with(None)
    logger.error.assert_not_called()


def test_refresh_without_service_info_still_fails_without_cached_device():
    """Ensure missing service info still fails without persistent cached context."""
    ble_module = _load_ble_module()
    logger = MagicMock()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=logger,
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
    )
    ble_module.bluetooth.async_last_service_info.return_value = None

    asyncio.run(coordinator.async_request_refresh())

    assert coordinator.last_update_success is False
    logger.error.assert_called_once()


def test_missing_service_info_respects_configured_availability_grace():
    """Advertisement loss should count toward the same configured threshold."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
        max_failures=2,
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="BT-TH-12345",
        rssi=-60,
    )
    coordinator._update_device_from_service_info(service_info)
    ble_module.bluetooth.async_last_service_info.return_value = None
    listener = MagicMock()
    coordinator.async_add_listener(listener)

    asyncio.run(coordinator.async_request_refresh())
    assert coordinator.last_update_success is False
    assert coordinator.device.is_available is True

    asyncio.run(coordinator.async_request_refresh())
    assert coordinator.last_update_success is False
    assert listener.call_count == 2


def test_bluetooth_unavailable_event_respects_configured_grace():
    """Bluetooth unavailable events should honor the failure threshold."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
        max_failures=2,
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="BT-TH-12345",
        rssi=-60,
    )
    coordinator._update_device_from_service_info(service_info)

    coordinator._async_handle_unavailable(service_info)
    assert coordinator.last_update_success is False
    assert coordinator.device.is_available is True

    coordinator._async_handle_unavailable(service_info)
    assert coordinator.last_update_success is False


def test_read_device_data_uses_cached_device_without_service_info():
    """Ensure reads can reuse the cached BLE device for persistent sessions."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
        non_shunt_connection_mode="persistent_session",
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="BT-TH-12345",
        rssi=-60,
    )
    coordinator._update_device_from_service_info(service_info)
    coordinator._ble_client.read_device = AsyncMock(
        return_value=MagicMock(success=True, error=None)
    )
    coordinator.device.parsed_data = {"battery_voltage": 14.4}

    success = asyncio.run(coordinator._read_device_data(None))

    assert success is True
    coordinator._ble_client.read_device.assert_awaited_once_with(coordinator.device)
    assert coordinator.data == {"battery_voltage": 14.4}


def test_persistent_load_write_uses_cached_device_when_service_info_expires():
    """Ensure load writes can reuse persistent cached device context."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
        non_shunt_connection_mode="persistent_session",
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="BT-TH-12345",
        rssi=-60,
    )
    coordinator._update_device_from_service_info(service_info)
    coordinator._ble_client.write_setting = AsyncMock(
        return_value=MagicMock(success=True, error=None)
    )
    ble_module.bluetooth.async_last_service_info.return_value = None

    success = asyncio.run(coordinator.async_set_load_state(True))

    assert success is True
    coordinator._ble_client.write_setting.assert_awaited_once_with(
        coordinator.device,
        "load_enabled",
        True,
    )


def test_sustained_shunt_refresh_does_not_poll():
    """Ensure sustained SHUNT300 refresh requests do not open a competing read."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="shunt300",
        shunt_connection_mode="sustained",
    )
    coordinator._async_poll_device = AsyncMock()

    asyncio.run(coordinator.async_request_refresh())

    coordinator._async_poll_device.assert_not_awaited()


def _sustained_coordinator(*, max_failures=1):
    module = _load_ble_module()
    hass = MagicMock()
    hass.state = module.CoreState.running
    hass.loop.call_soon_threadsafe = lambda callback: callback()
    coordinator = module.RenogyActiveBluetoothCoordinator(
        hass=hass,
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        device_type="shunt300",
        shunt_connection_mode="sustained",
        max_failures=max_failures,
    )
    info = module.BluetoothServiceInfoBleak(
        address=coordinator.address,
        name="RTMShunt300A1B2",
        rssi=-60,
    )
    module.bluetooth.async_last_service_info.return_value = info
    coordinator._update_device_from_service_info(info)
    return module, coordinator


def test_sustained_shunt_suppresses_duplicates_and_forces_periodic_update():
    """HA retains its existing five-minute publication rule for equal readings."""
    module, coordinator = _sustained_coordinator()
    listener = MagicMock()
    coordinator.async_add_listener(listener)
    reading = {"shunt_voltage": 13.2, "energy_charged_total": 0.0}
    with patch.object(module.time, "monotonic", side_effect=[100.0, 110.0, 400.0]):
        for _ in range(3):
            coordinator._publish_sustained_shunt_update(reading)
    assert listener.call_count == 2
    assert coordinator.data == reading


def test_sustained_shunt_passes_through_normalized_diagnostics():
    """The adapter publishes library fields without interpreting raw bytes."""
    _, coordinator = _sustained_coordinator()
    reading = {
        "shunt_voltage": 13.2,
        "raw_payload": "1234abcd",
        "raw_words": [0x1234, 0xABCD],
        "reading_verified": True,
        "decode_confidence": "live_header",
        "energy_discharged_total": 1.25,
    }
    coordinator._publish_sustained_shunt_update(reading)
    assert coordinator.data == reading
    assert coordinator.device.parsed_data == reading


def test_sustained_shunt_errors_apply_grace_and_equal_reading_recovers():
    """Library errors use HA grace and an equal reading restores availability."""
    _, coordinator = _sustained_coordinator(max_failures=2)
    listener = MagicMock()
    coordinator.async_add_listener(listener)
    reading = {"shunt_voltage": 13.2}
    coordinator._publish_sustained_shunt_update(reading)
    error = RuntimeError("disconnected")
    coordinator._handle_shunt_error(error)
    assert coordinator.last_update_success is False
    assert coordinator.device.is_available is True
    coordinator._handle_shunt_error(error)
    assert coordinator.last_update_success is False
    assert coordinator.device.failure_count == 2
    assert coordinator.device.is_available is False
    coordinator._publish_sustained_shunt_update(reading)
    assert coordinator.last_update_success is True
    assert coordinator.device.failure_count == 0
    assert listener.call_count == 4


def test_sustained_shunt_resolution_enforces_cooldown_and_discovery():
    """The library receives no device until discovery and HA retry policy allow it."""
    module, coordinator = _sustained_coordinator()
    client = coordinator._ble_client
    coordinator.device.should_retry_connection = False
    assert coordinator._resolve_shunt_device() is None
    coordinator.device.should_retry_connection = True
    assert coordinator._resolve_shunt_device() is coordinator.device
    assert coordinator._ble_client is client
    module.bluetooth.async_last_service_info.return_value = None
    assert coordinator._resolve_shunt_device() is None


def test_sustained_shunt_shutdown_awaits_subscription_and_avoids_duplicate_task():
    """HA owns one task, cancels it on unsubscribe, and awaits cleanup on unload."""

    async def scenario():
        _, coordinator = _sustained_coordinator()
        started, cleaned = asyncio.Event(), asyncio.Event()

        async def run():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0)
                cleaned.set()

        sub = MagicMock(run=run, close=AsyncMock())
        coordinator._ble_client.subscribe = MagicMock(return_value=sub)
        coordinator.hass.async_create_background_task = lambda coro, **kwargs: (
            asyncio.create_task(coro)
        )
        unsubscribe = coordinator.async_start()
        task = coordinator._shunt_listener_task
        await started.wait()
        coordinator.async_start()
        assert coordinator._shunt_listener_task is task
        assert coordinator._ble_client.subscribe.call_count == 1
        assert (
            coordinator._ble_client.subscribe.call_args.kwargs["notification_timeout"]
            == 60
        )
        unsubscribe()
        await coordinator.async_shutdown()
        assert task.cancelled()
        assert cleaned.is_set()
        assert coordinator._shunt_listener_task is None
        sub.close.assert_awaited_once()

    asyncio.run(scenario())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error", [None, TimeoutError("Library timed out"), RuntimeError("Library failed")]
)
async def test_sustained_shunt_restarts_terminated_subscriptions(monkeypatch, error):
    """Normal exits and errors count as failures, then a fresh session can recover."""
    module, coordinator = _sustained_coordinator()
    coordinator.hass.async_create_background_task = lambda coro, **kwargs: (
        asyncio.create_task(coro)
    )
    monkeypatch.setattr(module, "SHUNT_SUBSCRIPTION_RESTART_DELAY_SECONDS", 0)
    recovered = asyncio.Event()
    reading = {"shunt_voltage": 13.2}
    coordinator._publish_sustained_shunt_update(reading)

    async def end_session():
        if error is not None:
            raise error

    first = MagicMock(run=end_session, close=AsyncMock())

    async def recover():
        first.close.assert_awaited_once()
        assert coordinator.last_update_success is False
        assert coordinator.device.failure_count == 1
        coordinator._publish_sustained_shunt_update(reading)
        recovered.set()
        await asyncio.Future()

    second = MagicMock(run=recover, close=AsyncMock())
    coordinator._ble_client.subscribe = MagicMock(side_effect=[first, second])
    coordinator.async_start()
    try:
        await asyncio.wait_for(recovered.wait(), 1)
        assert coordinator._ble_client.subscribe.call_count == 2
        assert coordinator.last_update_success is True
        assert coordinator.device.failure_count == 0
        assert coordinator.data == reading
    finally:
        await coordinator.async_shutdown()


@pytest.mark.asyncio
async def test_sustained_shunt_shutdown_timeout_leaves_cleanup_running():
    """An unload timeout cannot interrupt the subscription's bounded cleanup."""
    _, coordinator = _sustained_coordinator()
    coordinator.hass.async_create_background_task = lambda coro, **kwargs: (
        asyncio.create_task(coro)
    )
    started = asyncio.Event()
    closing = asyncio.Event()
    finish_cleanup = asyncio.Event()

    async def run():
        started.set()
        await asyncio.Future()

    async def close():
        closing.set()
        await finish_cleanup.wait()

    subscription = MagicMock(run=run, close=AsyncMock(side_effect=close))
    coordinator._ble_client.subscribe = MagicMock(return_value=subscription)
    coordinator.async_start()
    try:
        await asyncio.wait_for(started.wait(), 1)
        listener = coordinator._shunt_listener_task
        shutdown = asyncio.create_task(coordinator.async_shutdown())
        await asyncio.wait_for(closing.wait(), 1)
        shutdown.cancel()
        with pytest.raises(asyncio.CancelledError):
            await shutdown
        assert not listener.done()
        assert coordinator._shunt_subscription is subscription
    finally:
        finish_cleanup.set()
        await asyncio.wait_for(coordinator.async_shutdown(), 1)

    assert listener.cancelled()
    assert coordinator._ble_client.subscribe.call_count == 1
    assert coordinator._shunt_subscription is None
    subscription.close.assert_awaited_once()


def test_sustained_shunt_shutdown_during_startup_unsubscribes():
    """Unloading while waiting for startup cannot leave readiness listeners behind."""

    async def scenario():
        module, coordinator = _sustained_coordinator()
        coordinator.hass.state = "starting"
        coordinator.hass.async_create_background_task = lambda coro, **kwargs: (
            asyncio.create_task(coro)
        )
        unsubscribe = MagicMock()
        module.bluetooth.async_register_callback.return_value = unsubscribe
        coordinator.async_start()
        await asyncio.sleep(0)
        await coordinator.async_shutdown()
        unsubscribe.assert_called_once()
        coordinator.hass.bus.async_listen_once.return_value.assert_called_once()
        assert coordinator._shunt_subscription is None

    asyncio.run(scenario())


def test_sustained_shunt_listener_waits_for_started_scanner_and_fresh_advertisement():
    """Ensure the first sustained shunt connect waits for startup readiness."""
    ble_module = _load_ble_module()
    hass = MagicMock()
    hass.state = "starting"
    started_callbacks = []

    def _listen_once(_event, callback):
        started_callbacks.append(callback)

        def _unsub() -> None:
            return None

        return _unsub

    hass.bus.async_listen_once = _listen_once
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=hass,
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="shunt300",
        shunt_connection_mode="sustained",
    )
    stale_service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="RTMShunt300A1B2",
        rssi=-60,
    )
    stale_service_info.time = 90.0
    fresh_service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="RTMShunt300A1B2",
        rssi=-60,
    )
    fresh_service_info.time = 105.0
    ble_module.bluetooth.async_last_service_info.return_value = stale_service_info
    ble_module.bluetooth.async_scanner_count.return_value = 0

    async def _run_wait() -> None:
        with patch.object(ble_module.time, "monotonic", return_value=100.0):
            wait_task = asyncio.create_task(
                coordinator._async_wait_for_shunt_startup_ready()
            )
            await asyncio.sleep(0)
            assert not wait_task.done()

            hass.state = ble_module.CoreState.running
            started_callbacks[0](None)
            await asyncio.sleep(0)
            assert not wait_task.done()

            ble_module.bluetooth.async_scanner_count.return_value = 1
            bluetooth_callback = ble_module.bluetooth.async_register_callback.call_args[
                0
            ][1]
            bluetooth_callback(
                fresh_service_info,
                ble_module.BluetoothChange.ADVERTISEMENT,
            )
            await wait_task

    asyncio.run(_run_wait())

    assert coordinator._shunt_startup_gate_complete is True


def test_shunt_poll_keeps_last_good_data_when_library_read_fails():
    """Ensure HA preserves the last good shunt snapshot on library read failure."""
    ble_module = _load_ble_module()
    hass = MagicMock()
    logger = MagicMock()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=hass,
        logger=logger,
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="shunt300",
        shunt_connection_mode="intermittent",
        max_failures=1,
    )
    cached_data = {"shunt_voltage": 13.2, "reading_verified": True}
    failed_read_data = {"shunt_voltage": 15.7, "reading_verified": False}
    coordinator.data = dict(cached_data)

    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="RTMShunt300A1B2",
        rssi=-60,
    )

    coordinator._ble_client.read_device = AsyncMock(
        return_value=MagicMock(
            success=False,
            parsed_data=failed_read_data,
            error=RuntimeError("history-only payload"),
        )
    )

    result = asyncio.run(coordinator._async_poll_device(service_info))

    assert result == cached_data
    assert coordinator.data == cached_data
    assert coordinator.last_update_success is False
    coordinator.device.update_availability.assert_called_once()
    call_args = coordinator.device.update_availability.call_args[0]
    assert call_args[0] is False
    assert "history-only payload" in str(call_args[1])


def test_model_mismatch_warns_once_for_dcc_model_on_controller_entry():
    """A DCC model on a controller entry should log a single warning."""
    ble_module = _load_ble_module()
    logger = MagicMock()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=logger,
        address="CC:45:A5:8A:8F:D4",
        scan_interval=30,
        device_type="controller",
    )

    coordinator.data = {"model": "RBC50D1S-G6", "battery_voltage": 13.3}
    logger.warning.reset_mock()

    coordinator._warn_if_model_mismatch()
    coordinator._warn_if_model_mismatch()

    logger.warning.assert_called_once()
    warning_args = logger.warning.call_args[0]
    assert "RBC50D1S-G6" in warning_args
    assert "dcc" in warning_args


def test_model_mismatch_silent_when_type_matches_or_model_unknown():
    """Matching or unrecognized models should not produce warnings."""
    ble_module = _load_ble_module()

    logger = MagicMock()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=logger,
        address="CC:45:A5:8A:8F:D4",
        scan_interval=30,
        device_type="dcc",
    )
    coordinator.data = {"model": "RBC50D1S-G6"}
    logger.warning.reset_mock()
    coordinator._warn_if_model_mismatch()
    logger.warning.assert_not_called()

    logger = MagicMock()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=logger,
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
    )
    coordinator.data = {"model": "RNG-CTRL-RVR40"}
    logger.warning.reset_mock()
    coordinator._warn_if_model_mismatch()
    logger.warning.assert_not_called()


def test_nameless_advertisement_falls_back_to_the_configured_name() -> None:
    """A restart with no local name on air must still identify the battery.

    The local name rides in the scan response only, so a Pi's built-in adapter
    under Home Assistant's default `auto` (== passive) scanning never sees one,
    and HA labels the advertisement with its address. Before this fallback the
    address became the device name, `detect_battery_variant()` found no
    RNGPRO/RBT prefix, and every poll failed with "Unable to determine Renogy
    battery variant" until a scan response happened to land.
    """
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="14:9C:EF:03:68:81",
        scan_interval=30,
        device_type="battery",
        device_name="RNGPRO125BAT-EF036881",
    )
    # What HA hands over when nothing has supplied a local name.
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="14:9C:EF:03:68:81",
        name="14:9C:EF:03:68:81",
        rssi=-36,
    )

    device = coordinator._update_device_from_service_info(service_info)

    assert device.name == "RNGPRO125BAT-EF036881"
    assert device.advertised_name == "RNGPRO125BAT-EF036881"


def test_a_real_advertised_name_still_wins() -> None:
    """The fallback must not pin a stale name when the device does send one."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="14:9C:EF:03:68:81",
        scan_interval=30,
        device_type="battery",
        device_name="RNGPRO125BAT-OLDNAME",
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="14:9C:EF:03:68:81",
        name="RNGPRO125BAT-EF036881",
        rssi=-36,
    )

    device = coordinator._update_device_from_service_info(service_info)

    assert device.name == "RNGPRO125BAT-EF036881"
    assert device.advertised_name == "RNGPRO125BAT-EF036881"


def test_bluez_cached_name_beats_a_nameless_advertisement() -> None:
    """BlueZ is the source that works on a passive-only host.

    It keeps the name in /var/lib/bluetooth/<adapter>/cache/ and serves it as
    Device1.Alias whether or not anything is scanning, so bleak's
    BLEDevice.name has it even when the advertisement does not. The
    integration already receives that BLEDevice; it just was not consulted.
    """
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="14:9C:EF:03:68:81",
        scan_interval=30,
        device_type="battery",
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="14:9C:EF:03:68:81",
        name="14:9C:EF:03:68:81",
        rssi=-36,
    )
    service_info.device.name = "RNGPRO125BAT-EF036881"

    device = coordinator._update_device_from_service_info(service_info)

    assert device.name == "RNGPRO125BAT-EF036881"
    assert device.advertised_name == "RNGPRO125BAT-EF036881"
    # No configured name was supplied, so this came from BlueZ alone.
    assert coordinator.configured_name is None


def test_bluez_cached_name_rescues_a_device_already_holding_its_address() -> None:
    """The update path is where the address actually has to be displaced.

    On a passive-only host the first advertisements carry no name at all, so
    the device ends up holding its own address. BlueZ re-materialises the
    cached name a moment later, and the update path -- not just construction --
    has to pick it up, or the address stays until a restart.
    """
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="14:9C:EF:03:68:81",
        scan_interval=30,
        device_type="battery",
    )
    # Nothing knows a name yet: the advertisement has none and BlueZ has not
    # re-materialised the device, so every source is the address.
    nameless = ble_module.BluetoothServiceInfoBleak(
        address="14:9C:EF:03:68:81", name="14:9C:EF:03:68:81", rssi=-36
    )
    device = coordinator._update_device_from_service_info(nameless)
    assert not ble_module.has_real_device_name(device.name, "14:9C:EF:03:68:81")

    # BlueZ now serves the cached Alias; the advertisement is still nameless.
    cached = ble_module.BluetoothServiceInfoBleak(
        address="14:9C:EF:03:68:81", name="14:9C:EF:03:68:81", rssi=-40
    )
    cached.device.name = "RNGPRO125BAT-EF036881"
    device = coordinator._update_device_from_service_info(cached)

    assert device.name == "RNGPRO125BAT-EF036881"
    assert device.advertised_name == "RNGPRO125BAT-EF036881"


def test_a_name_read_from_the_device_is_not_overwritten() -> None:
    """A completed read renames the device to what the hardware calls itself.

    renogy_ble sets device.name from the device_name register once a read
    succeeds -- "RBT12500LFP-SHBT" for this battery, which is what the device
    registry shows. Re-applying the BLE name on every advertisement would flip
    the registry name back and forth forever.
    """
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="14:9C:EF:03:68:81",
        scan_interval=30,
        device_type="battery",
        device_name="RNGPRO125BAT-EF036881",
    )
    first = ble_module.BluetoothServiceInfoBleak(
        address="14:9C:EF:03:68:81", name="RNGPRO125BAT-EF036881", rssi=-36
    )
    device = coordinator._update_device_from_service_info(first)
    # What a successful battery read does.
    device.name = "RBT12500LFP-SHBT"
    device.parsed_data["device_name"] = device.name

    later = ble_module.BluetoothServiceInfoBleak(
        address="14:9C:EF:03:68:81", name="RNGPRO125BAT-EF036881", rssi=-40
    )
    device = coordinator._update_device_from_service_info(later)

    assert device.name == "RBT12500LFP-SHBT"


@pytest.mark.parametrize("cached_name", ["House battery", "Battery"])
def test_advertisement_replaces_unconfirmed_cached_name(cached_name: str) -> None:
    """A fresh local name must recover a stale OS name before a hardware read."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="14:9C:EF:03:68:81",
        device_type="battery",
    )
    first = ble_module.BluetoothServiceInfoBleak(
        address=coordinator.address,
        name=cached_name,
    )
    coordinator._update_device_from_service_info(first)
    later = ble_module.BluetoothServiceInfoBleak(
        address=coordinator.address,
        name="RNGPRO125BAT-EF036881",
    )
    later.device.name = cached_name
    device = coordinator._update_device_from_service_info(later)
    assert device.name == "RNGPRO125BAT-EF036881"
    assert device.advertised_name == "RNGPRO125BAT-EF036881"


def test_initial_advertisement_beats_cached_os_name() -> None:
    """Construction must use the same name precedence as later updates."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="14:9C:EF:03:68:81",
        device_type="battery",
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address=coordinator.address,
        name="RNGPRO125BAT-EF036881",
    )
    service_info.device.name = "House battery"
    device = coordinator._update_device_from_service_info(service_info)
    assert device.name == "RNGPRO125BAT-EF036881"
    assert device.advertised_name == "RNGPRO125BAT-EF036881"


def test_real_library_uses_resolved_name_for_battery_protocol() -> None:
    """Verify the dependency contract outside the suite's global module stubs."""
    script = dedent(
        """
        from unittest.mock import MagicMock
        from renogy_ble.ble import RenogyBLEDevice
        from renogy_ble.battery import detect_battery_variant
        from tests.test_ble import _load_ble_module

        module = _load_ble_module()
        module.RenogyBLEDevice = RenogyBLEDevice
        address = "14:9C:EF:03:68:81"
        name = "RNGPRO125BAT-EF036881"
        coordinator = module.RenogyActiveBluetoothCoordinator(
            hass=MagicMock(), logger=MagicMock(), address=address,
            device_type="battery", device_name=name,
        )
        info = module.BluetoothServiceInfoBleak(address=address, name=address)
        info.advertisement.manufacturer_data = {0xE14C: b""}
        device = coordinator._update_device_from_service_info(info)
        assert device.battery_variant == "rngpro"
        assert device.advertised_name == name

        coordinator = module.RenogyActiveBluetoothCoordinator(
            hass=MagicMock(), logger=MagicMock(), address=address,
            device_type="battery",
        )
        info.advertisement.manufacturer_data = {}
        device = coordinator._update_device_from_service_info(info)
        assert device.battery_variant is None
        info.name = name
        coordinator._update_device_from_service_info(info)
        assert detect_battery_variant(device.name) == "rngpro"
        assert device.advertised_name == name
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("fallback", ["House battery", "RNGPRO-OLD", None])
def test_nameless_packet_keeps_confirmed_protocol_name(fallback: str | None) -> None:
    """Lower-priority names cannot replace a confirmed RNGRBP local name."""
    ble_module = _load_ble_module()
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="14:9C:EF:03:68:81",
        device_type="battery",
        device_name="RNGPRO-OLD",
    )
    first = ble_module.BluetoothServiceInfoBleak(
        address=coordinator.address,
        name="RNGRBP123456",
    )
    first.advertisement.local_name = "RNGRBP123456"
    device = coordinator._update_device_from_service_info(first)
    device.name = "Hardware battery"
    device.parsed_data["device_name"] = device.name
    later = ble_module.BluetoothServiceInfoBleak(
        address=coordinator.address,
        name=fallback or coordinator.address,
    )
    later.advertisement.local_name = None
    later.device.name = fallback
    coordinator._update_device_from_service_info(later)
    assert device.name == "Hardware battery"
    assert device.advertised_name == "RNGRBP123456"


def _coordinator_with_previous_poll(ble_module, previous: dict):
    """Build a controller coordinator that already holds one successful poll."""
    coordinator = ble_module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        scan_interval=30,
        device_type="controller",
        non_shunt_connection_mode="persistent_session",
    )
    service_info = ble_module.BluetoothServiceInfoBleak(
        address="AA:BB:CC:DD:EE:FF",
        name="BT-TH-12345",
        rssi=-60,
    )
    coordinator._update_device_from_service_info(service_info)
    coordinator._ble_client.read_device = AsyncMock(
        return_value=MagicMock(success=True, error=None)
    )
    coordinator.data = dict(previous)
    return coordinator


def test_static_device_info_survives_a_poll_that_could_not_read_it():
    """The BT-TH module answers the device-info registers (12, 26) unreliably.

    renogy-ble clears its parsed data at the start of every poll and skips any register
    section that times out, so a poll where only the measurement registers answered
    arrives here with no ``model`` and no ``device_id``. Replacing the coordinator's
    data wholesale then flips both diagnostic sensors to ``unknown`` on every such poll
    -- observed 209 times in 48 hours on a Rover -- for values that never change.
    """
    ble_module = _load_ble_module()
    coordinator = _coordinator_with_previous_poll(
        ble_module,
        {"model": "RNG-CTRL-RVR", "device_id": 1, "battery_voltage": 13.4},
    )
    # This poll read the measurement registers but not the device-info ones.
    coordinator.device.parsed_data = {"battery_voltage": 13.6}

    assert asyncio.run(coordinator._read_device_data(None)) is True

    assert coordinator.data["model"] == "RNG-CTRL-RVR"
    assert coordinator.data["device_id"] == 1
    assert coordinator.data["battery_voltage"] == 13.6


def test_fresh_static_device_info_replaces_the_carried_value():
    """A poll that DID read the device-info registers must win over the carried copy."""
    ble_module = _load_ble_module()
    coordinator = _coordinator_with_previous_poll(
        ble_module, {"model": "STALE", "device_id": 9, "battery_voltage": 13.4}
    )
    coordinator.device.parsed_data = {
        "model": "RNG-CTRL-RVR",
        "device_id": 1,
        "battery_voltage": 13.6,
    }

    assert asyncio.run(coordinator._read_device_data(None)) is True

    assert coordinator.data["model"] == "RNG-CTRL-RVR"
    assert coordinator.data["device_id"] == 1


def test_missing_measurements_are_not_carried_forward():
    """Only the static keys are carried. A measurement absent from a poll stays absent.

    Carrying a reading like ``pv_power`` from a previous poll would present a stale
    number as current, which is worse than reporting ``unknown``.
    """
    ble_module = _load_ble_module()
    coordinator = _coordinator_with_previous_poll(
        ble_module,
        {"model": "RNG-CTRL-RVR", "device_id": 1, "pv_power": 22.0},
    )
    coordinator.device.parsed_data = {"battery_voltage": 13.6}

    assert asyncio.run(coordinator._read_device_data(None)) is True

    assert "pv_power" not in coordinator.data
    assert coordinator.data["model"] == "RNG-CTRL-RVR"


@pytest.mark.parametrize("refresh_path", ["bluetooth", "manual"])
def test_static_device_info_reaches_sensors_after_partial_polls(refresh_path):
    """Preserved identity must reach sensors and the Bluetooth poll result."""
    from tests.test_sensor_setup import _load_sensor_module

    ble_module = _load_ble_module()
    coordinator = _coordinator_with_previous_poll(
        ble_module, {"model": "RNG-CTRL-RVR", "device_id": 1, "pv_power": 22.0}
    )
    sensor_module = _load_sensor_module()
    sensors = {
        key: sensor_module.RenogyBLESensor(
            coordinator,
            coordinator.device,
            sensor_module.RenogyBLESensorDescription(key=key, name=key),
        )
        for key in ("model", "device_id", "pv_power")
    }
    callback_data = []

    async def record_device(device):
        callback_data.append(dict(device.parsed_data))

    coordinator.device_data_callback = record_device
    coordinator._service_info_for_operation = lambda: None

    async def poll():
        for voltage in (13.6, 13.7):
            coordinator.device.parsed_data = {"battery_voltage": voltage}
            if refresh_path == "bluetooth":
                # Home Assistant assigns the poll method's return value to data.
                coordinator.data = await coordinator._async_poll_device(None)
            else:
                await coordinator.async_request_refresh()
            assert sensors["model"].native_value == "RNG-CTRL-RVR"
            assert sensors["device_id"].native_value == 1
            assert sensors["pv_power"].native_value is None
            assert coordinator.data == {
                "model": "RNG-CTRL-RVR",
                "device_id": 1,
                "battery_voltage": voltage,
            }
            assert callback_data[-1] == coordinator.data
            for sensor in sensors.values():
                sensor._attr_native_value = None

    asyncio.run(poll())


def test_sustained_shunt_with_real_library_subscription() -> None:
    """Exercise the real subscription through HA, mocking only BLE I/O and HA."""
    script = dedent(
        """
        import asyncio
        from unittest.mock import AsyncMock, MagicMock
        from renogy_ble import shunt
        from renogy_ble.ble import RenogyBLEDevice
        from tests.test_ble import _load_ble_module

        async def scenario():
            module = _load_ble_module()
            module.RenogyBLEDevice = RenogyBLEDevice
            module.shunt_client_class = shunt.ShuntBleClient
            hass = MagicMock()
            hass.state = module.CoreState.running
            hass.loop = asyncio.get_running_loop()
            clock = hass.loop.time
            advance = 0.0
            hass.loop.time = lambda: clock() + advance
            def create_task(coro, **kw):
                return asyncio.create_task(coro)
            hass.async_create_background_task = create_task
            coordinator = module.RenogyActiveBluetoothCoordinator(
                hass=hass, logger=MagicMock(), address="AA:BB:CC:DD:EE:FF",
                device_type="shunt300", shunt_connection_mode="sustained",
                max_failures=2, unavailable_retry_interval=0,
            )
            info = module.BluetoothServiceInfoBleak(
                address=coordinator.address, name="RTMShunt300A1B2"
            )
            info.advertisement.manufacturer_data = {}
            info.advertisement.local_name = info.name
            module.bluetooth.async_last_service_info.return_value = info
            fresh_device = info.device
            module.bluetooth.async_ble_device_from_address.return_value = fresh_device
            started, restarted, failed = (asyncio.Event() for _ in range(3))
            handlers = []
            def make_transport(ready):
                async def start_notify(uuid, handler):
                    handlers.append(handler)
                    ready.set()
                return MagicMock(
                    is_connected=True,
                    start_notify=AsyncMock(side_effect=start_notify),
                    stop_notify=AsyncMock(),
                    disconnect=AsyncMock(),
                )
            first, second = map(make_transport, (started, restarted))
            shunt.clear_cache = AsyncMock(return_value=True)
            shunt.establish_connection = AsyncMock(side_effect=[first, second])
            original_error = coordinator._handle_shunt_error
            def handle_error(error):
                original_error(error)
                if isinstance(error, TimeoutError):
                    failed.set()
            coordinator._handle_shunt_error = handle_error
            listener = MagicMock()
            coordinator.async_add_listener(listener)
            fail_updates = False
            original_update = coordinator._publish_sustained_shunt_update
            def publish(reading):
                if fail_updates:
                    raise RuntimeError("publication failed")
                original_update(reading)
            coordinator._publish_sustained_shunt_update = publish
            coordinator.async_start()
            task = coordinator._shunt_listener_task
            await asyncio.wait_for(started.wait(), 1)
            assert isinstance(coordinator._shunt_subscription, shunt.ShuntSubscription)
            assert shunt.establish_connection.call_args.args[1] is fresh_device
            module.bluetooth.async_ble_device_from_address.assert_called_once_with(
                hass, coordinator.address, connectable=True
            )
            payload = bytearray(110)
            payload[0:4] = bytes.fromhex("42570119")
            payload[25:28] = (13200).to_bytes(3, "big")
            payload[21:24] = (-5400).to_bytes(3, "big", signed=True)
            payload[34:36] = (854).to_bytes(2, "big")
            handlers[0](1, payload[:55])
            await asyncio.sleep(0)
            listener.assert_not_called()
            handlers[0](1, payload[55:])
            await asyncio.sleep(0)
            assert coordinator.data["shunt_voltage"] == 13.2
            assert coordinator.data["shunt_current"] == -5.4
            assert coordinator.data["shunt_soc"] == 85.4
            assert coordinator.data["raw_payload"] == payload.hex()
            assert len(coordinator.data["raw_words"]) == 55
            assert coordinator.data["reading_verified"] is True
            assert coordinator.data["energy_discharged_total"] == 0.0
            assert coordinator.device.parsed_data == coordinator.data
            assert listener.call_count == 1

            # Consumer errors flow through the real subscription to HA availability.
            fail_updates = True
            handlers[0](1, payload)
            assert coordinator.device.failure_count == 1
            assert coordinator.last_update_success is False
            assert coordinator.device.is_available is True
            handlers[0](1, payload)
            assert coordinator.device.failure_count == 2
            assert coordinator.last_update_success is False
            assert coordinator.device.is_available is False
            fail_updates = False
            handlers[0](1, payload)
            await asyncio.sleep(0)
            assert coordinator.last_update_success is True
            assert coordinator.device.failure_count == 0

            # A silent transport is closed and retried by the same library subscription.
            subscription = coordinator._shunt_subscription
            advance += 61
            await asyncio.wait_for(failed.wait(), 1)
            assert coordinator.last_update_success is False
            assert coordinator.device.failure_count == 1
            assert coordinator.data["shunt_voltage"] == 13.2
            first.stop_notify.assert_awaited_once()
            first.disconnect.assert_awaited_once()

            advance += 11
            await asyncio.wait_for(restarted.wait(), 1)
            assert coordinator._shunt_subscription is subscription
            payload[25:28] = (14000).to_bytes(3, "big")
            handlers[0](1, payload)
            assert coordinator.data["shunt_voltage"] == 13.2
            handlers[1](1, payload)
            assert coordinator.data["shunt_voltage"] == 14.0
            assert coordinator.last_update_success is True
            assert coordinator.device.failure_count == 0

            await coordinator.async_shutdown()
            assert task.done()
            second.stop_notify.assert_awaited_once()
            second.disconnect.assert_awaited_once()

        asyncio.run(scenario())
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_semantic_setting_refreshes_only_after_success():
    module = _load_ble_module()
    coordinator = module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        device_type="dcc",
    )
    coordinator.device = MagicMock()
    coordinator.async_request_refresh = AsyncMock()
    coordinator._ble_client.write_setting = AsyncMock(
        return_value=MagicMock(success=False)
    )
    assert not asyncio.run(coordinator.async_write_setting("boost_voltage", 14.3))
    coordinator.async_request_refresh.assert_not_awaited()
    coordinator._ble_client.write_setting.return_value.success = True
    assert asyncio.run(coordinator.async_write_setting("boost_voltage", 14.3))
    coordinator.async_request_refresh.assert_awaited_once()
    coordinator._ble_client.write_setting.assert_awaited_with(
        coordinator.device, "boost_voltage", 14.3
    )


def test_semantic_setting_exception_and_missing_device_fail():
    module = _load_ble_module()
    coordinator = module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        device_type="dcc",
    )
    coordinator._ble_client.write_setting = AsyncMock(
        side_effect=RuntimeError("failed")
    )
    coordinator.async_request_refresh = AsyncMock()
    assert not asyncio.run(coordinator.async_write_setting("boost_voltage", 14.3))
    coordinator._ble_client.write_setting.assert_not_awaited()
    coordinator.device = MagicMock()
    assert not asyncio.run(coordinator.async_write_setting("boost_voltage", 14.3))
    coordinator.async_request_refresh.assert_not_awaited()


def test_failed_load_write_does_not_publish_success():
    module = _load_ble_module()
    coordinator = module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        device_type="controller",
        non_shunt_connection_mode="persistent_session",
    )
    info = module.BluetoothServiceInfoBleak(
        address=coordinator.address, name="BT-test", rssi=-60
    )
    coordinator._update_device_from_service_info(info)
    module.bluetooth.async_last_service_info.return_value = None
    coordinator.data = {"load_status": "off"}
    coordinator.async_update_listeners = MagicMock()
    coordinator._ble_client.write_setting = AsyncMock(
        return_value=MagicMock(success=False, error=RuntimeError("failed"))
    )
    assert not asyncio.run(coordinator.async_set_load_state(True))
    assert coordinator.data == {"load_status": "off"}
    assert not coordinator.last_update_success
    coordinator.async_update_listeners.assert_not_called()


@pytest.mark.parametrize(
    ("success", "data", "expected"),
    [
        (True, {"output_priority": "UTI"}, (1, "UTI")),
        (False, {"output_priority": "UTI"}, (0, None)),
        (True, {"battery_voltage": 51.2}, (0, None)),
        (True, {}, (0, None)),
    ],
)
def test_output_priority_readback_requires_successful_poll(success, data, expected):
    """Failed or incomplete reads must not advance the Program 01 confirmation."""
    module = _load_ble_module()
    coordinator = module.RenogyActiveBluetoothCoordinator(
        hass=MagicMock(),
        logger=MagicMock(),
        address="AA:BB:CC:DD:EE:FF",
        device_type="inverter",
        model_hint="RIV4835CSH1S",
    )
    coordinator.device = MagicMock(parsed_data=data)
    coordinator._ble_client.read_device = AsyncMock(
        return_value=MagicMock(success=success, error=None)
    )

    assert asyncio.run(coordinator._read_device_data(None)) is success
    assert coordinator.output_priority_readback == expected
