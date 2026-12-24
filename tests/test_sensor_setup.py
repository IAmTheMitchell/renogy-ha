"""Tests for Renogy BLE sensor setup behavior."""

from __future__ import annotations

import asyncio
import importlib
import sys
import types
from dataclasses import dataclass
from enum import Enum
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch


def _install_module_stubs() -> None:
    """Install minimal Home Assistant module stubs to import the sensor module."""
    homeassistant_module = cast(Any, types.ModuleType("homeassistant"))
    sys.modules["homeassistant"] = homeassistant_module

    components_module = cast(Any, types.ModuleType("homeassistant.components"))
    bluetooth_components_module = cast(
        Any, types.ModuleType("homeassistant.components.bluetooth")
    )
    sys.modules["homeassistant.components"] = components_module
    sys.modules["homeassistant.components.bluetooth"] = bluetooth_components_module

    core_module = cast(Any, types.ModuleType("homeassistant.core"))

    class HomeAssistant:
        """Stub HomeAssistant class for testing."""

    def callback(func: Any) -> Any:
        """Return the function unchanged for testing."""
        return func

    core_module.HomeAssistant = HomeAssistant
    core_module.callback = callback
    sys.modules["homeassistant.core"] = core_module

    config_entries_module = cast(Any, types.ModuleType("homeassistant.config_entries"))

    class ConfigEntry:
        """Stub ConfigEntry class for testing."""

    config_entries_module.ConfigEntry = ConfigEntry
    sys.modules["homeassistant.config_entries"] = config_entries_module

    passive_module = cast(
        Any,
        types.ModuleType(
            "homeassistant.components.bluetooth.passive_update_coordinator"
        ),
    )

    class PassiveBluetoothCoordinatorEntity:
        """Stub PassiveBluetoothCoordinatorEntity for testing."""

        def __init__(self, coordinator: Any) -> None:
            self.coordinator = coordinator

    passive_module.PassiveBluetoothCoordinatorEntity = PassiveBluetoothCoordinatorEntity
    sys.modules["homeassistant.components.bluetooth.passive_update_coordinator"] = (
        passive_module
    )

    sensor_module = cast(Any, types.ModuleType("homeassistant.components.sensor"))

    class SensorEntity:
        """Stub SensorEntity class for testing."""

        @property
        def device_class(self) -> Any:
            """Return the described device class."""
            description = getattr(self, "entity_description", None)
            return getattr(description, "device_class", None)

        @property
        def name(self) -> Any:
            """Return the entity name."""
            return getattr(self, "_attr_name", None)

        async def async_added_to_hass(self) -> None:
            """No-op hook for tests."""
            return None

        def async_write_ha_state(self) -> None:
            """No-op state write for tests."""
            return None

    @dataclass(frozen=True)
    class SensorEntityDescription:
        """Stub SensorEntityDescription for testing."""

        key: str | None = None
        name: str | None = None
        native_unit_of_measurement: str | None = None
        device_class: str | None = None
        state_class: str | None = None
        suggested_display_precision: int | None = None
        entity_category: str | None = None

    class SensorDeviceClass:
        """Stub sensor device classes."""

        VOLTAGE = "voltage"
        CURRENT = "current"
        POWER = "power"
        TEMPERATURE = "temperature"
        BATTERY = "battery"
        ENERGY = "energy"

    class SensorStateClass:
        """Stub sensor state classes."""

        MEASUREMENT = "measurement"
        TOTAL_INCREASING = "total_increasing"

    sensor_module.SensorEntity = SensorEntity
    sensor_module.SensorEntityDescription = SensorEntityDescription
    sensor_module.SensorDeviceClass = SensorDeviceClass
    sensor_module.SensorStateClass = SensorStateClass
    sys.modules["homeassistant.components.sensor"] = sensor_module

    helpers_module = cast(Any, types.ModuleType("homeassistant.helpers"))
    sys.modules["homeassistant.helpers"] = helpers_module

    device_registry_module = cast(
        Any, types.ModuleType("homeassistant.helpers.device_registry")
    )

    class DeviceInfo(dict):
        """Stub DeviceInfo that stores provided fields."""

        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)

    device_registry_module.DeviceInfo = DeviceInfo
    device_registry_module.async_get = MagicMock()
    sys.modules["homeassistant.helpers.device_registry"] = device_registry_module

    entity_module = cast(Any, types.ModuleType("homeassistant.helpers.entity"))

    class EntityCategory:
        """Stub entity categories."""

        DIAGNOSTIC = "diagnostic"

    entity_module.EntityCategory = EntityCategory
    sys.modules["homeassistant.helpers.entity"] = entity_module

    entity_platform_module = cast(
        Any, types.ModuleType("homeassistant.helpers.entity_platform")
    )

    class AddEntitiesCallback:
        """Stub AddEntitiesCallback for testing."""

    entity_platform_module.AddEntitiesCallback = AddEntitiesCallback
    sys.modules["homeassistant.helpers.entity_platform"] = entity_platform_module

    restore_state_module = cast(
        Any, types.ModuleType("homeassistant.helpers.restore_state")
    )

    class ExtraStoredData:
        """Stub restore extra data base class for testing."""

        def as_dict(self) -> dict[str, Any]:
            """Return serializable restore data."""
            return {}

    class RestoreEntity:
        """Stub RestoreEntity for testing."""

        async def async_added_to_hass(self) -> None:
            """No-op for tests."""
            return None

        async def async_get_last_state(self) -> Any:
            """Return the configured last state for tests."""
            return getattr(self, "_mock_last_state", None)

        async def async_get_last_extra_data(self) -> Any:
            """Return the configured extra restore data for tests."""
            return getattr(self, "_mock_last_extra_data", None)

    restore_state_module.ExtraStoredData = ExtraStoredData
    restore_state_module.RestoreEntity = RestoreEntity
    sys.modules["homeassistant.helpers.restore_state"] = restore_state_module

    const_module = cast(Any, types.ModuleType("homeassistant.const"))
    const_module.CONF_ADDRESS = "address"
    const_module.PERCENTAGE = "%"

    class Platform(str, Enum):
        """Stub Platform enum values for testing."""

        SENSOR = "sensor"
        NUMBER = "number"
        SELECT = "select"
        SWITCH = "switch"

    class UnitOfElectricCurrent:
        """Stub current units."""

        AMPERE = "A"

    class UnitOfElectricPotential:
        """Stub voltage units."""

        VOLT = "V"

    class UnitOfEnergy:
        """Stub energy units."""

        WATT_HOUR = "Wh"
        KILO_WATT_HOUR = "kWh"

    class UnitOfPower:
        """Stub power units."""

        WATT = "W"

    class UnitOfTemperature:
        """Stub temperature units."""

        CELSIUS = "C"

    const_module.Platform = Platform
    const_module.UnitOfElectricCurrent = UnitOfElectricCurrent
    const_module.UnitOfElectricPotential = UnitOfElectricPotential
    const_module.UnitOfEnergy = UnitOfEnergy
    const_module.UnitOfPower = UnitOfPower
    const_module.UnitOfTemperature = UnitOfTemperature
    sys.modules["homeassistant.const"] = const_module

    ble_module = cast(Any, types.ModuleType("custom_components.renogy.ble"))

    class RenogyActiveBluetoothCoordinator:
        """Stub coordinator class for testing."""

    class RenogyBLEDevice:
        """Stub BLE device class for testing."""

    ble_module.RenogyActiveBluetoothCoordinator = RenogyActiveBluetoothCoordinator
    ble_module.RenogyBLEDevice = RenogyBLEDevice
    sys.modules["custom_components.renogy.ble"] = ble_module


def _load_sensor_module() -> Any:
    """Load the sensor module with stubs in place."""
    _install_module_stubs()
    sys.modules.pop("custom_components.renogy.sensor", None)
    sys.modules.pop("custom_components.renogy.const", None)
    sys.modules.pop("custom_components.renogy", None)
    return importlib.import_module("custom_components.renogy.sensor")


def _read_sensor_value(
    sensor_module: Any, description: Any, data: dict[str, Any]
) -> Any:
    """Return a sensor value through the entity's production lookup path."""
    coordinator = MagicMock()
    coordinator.address = "AA:BB:CC:DD:EE:FF"
    coordinator.device = None
    coordinator.data = data
    entity = sensor_module.RenogyBLESensor(
        coordinator=coordinator,
        device=None,
        description=description,
    )
    return entity.native_value


def test_unresolved_sensor_preserves_legacy_object_id() -> None:
    """Modern sensor names should retain the unresolved-path legacy ID."""
    sensor_module = _load_sensor_module()
    coordinator = MagicMock(
        address="AA:BB:CC:DD:EE:FF",
        device=None,
        data={},
        last_update_success=True,
    )
    description = sensor_module.CONTROLLER_SENSORS[0]
    entity = sensor_module.RenogyBLESensor(
        coordinator,
        None,
        description,
        "Battery",
        sensor_module.DeviceType.CONTROLLER.value,
    )

    assert entity._attr_has_entity_name is True
    assert entity._attr_name == description.name
    assert entity.suggested_object_id == f"Renogy {description.name}"


def test_sensor_setup_does_not_wait_for_named_shunt() -> None:
    """Ensure setup skips refresh/wait loop when shunt name is already available."""
    sensor_module = _load_sensor_module()

    device = MagicMock()
    device.name = "RTMShunt300A1B2"
    device.address = "AA:BB:CC:DD:EE:FF"

    coordinator = MagicMock()
    coordinator.device = device
    coordinator.address = device.address
    coordinator.async_request_refresh = AsyncMock()

    hass = MagicMock()
    hass.data = {sensor_module.DOMAIN: {"entry-1": {"coordinator": coordinator}}}

    config_entry = MagicMock()
    config_entry.entry_id = "entry-1"
    config_entry.data = {
        sensor_module.CONF_DEVICE_TYPE: sensor_module.DeviceType.SHUNT300.value
    }

    async_add_entities = MagicMock()

    with patch.object(
        sensor_module, "create_entities_helper", return_value=[]
    ) as create:
        asyncio.run(
            sensor_module.async_setup_entry(hass, config_entry, async_add_entities)
        )

    coordinator.async_request_refresh.assert_not_awaited()
    create.assert_called_once_with(
        coordinator,
        device,
        sensor_module.DeviceType.SHUNT300.value,
        sensor_module.DEFAULT_INVERTER_PROFILE,
    )
    async_add_entities.assert_not_called()


def test_sensor_setup_does_not_wait_for_unknown_device_name() -> None:
    """Ensure setup creates generic entities immediately when name is unresolved."""
    sensor_module = _load_sensor_module()

    coordinator = MagicMock()
    coordinator.device = None
    coordinator.address = "AA:BB:CC:DD:EE:FF"
    coordinator.async_request_refresh = AsyncMock()

    hass = MagicMock()
    hass.data = {sensor_module.DOMAIN: {"entry-1": {"coordinator": coordinator}}}

    config_entry = MagicMock()
    config_entry.entry_id = "entry-1"
    config_entry.data = {
        sensor_module.CONF_DEVICE_TYPE: sensor_module.DeviceType.CONTROLLER.value
    }

    async_add_entities = MagicMock()

    with patch.object(
        sensor_module,
        "create_entities_helper",
        return_value=["entity"],
    ) as create:
        asyncio.run(
            sensor_module.async_setup_entry(hass, config_entry, async_add_entities)
        )

    coordinator.async_request_refresh.assert_not_awaited()
    create.assert_called_once_with(
        coordinator,
        None,
        sensor_module.DeviceType.CONTROLLER.value,
        sensor_module.DEFAULT_INVERTER_PROFILE,
    )
    async_add_entities.assert_called_once_with(["entity"])


def test_shunt_temperature_uses_library_probe_reading() -> None:
    """Expose the decoded probe temperature and preserve missing readings."""
    sensor_module = _load_sensor_module()
    coordinator = MagicMock(
        address="AA:BB:CC:DD:EE:FF",
        device=None,
        data={"battery_temperature": -5.5},
    )
    entities = sensor_module.create_entities_helper(
        coordinator, None, sensor_module.DeviceType.SHUNT300.value
    )
    (temperature,) = [
        entity
        for entity in entities
        if entity.entity_description.key == "battery_temperature"
    ]
    description = temperature.entity_description
    assert description.device_class == sensor_module.SensorDeviceClass.TEMPERATURE
    assert (
        description.native_unit_of_measurement
        == sensor_module.UnitOfTemperature.CELSIUS
    )
    assert description.state_class == sensor_module.SensorStateClass.MEASUREMENT
    assert description.suggested_display_precision == 1
    assert description.value_fn is None
    assert temperature.native_value == -5.5
    coordinator.data["battery_temperature"] = None
    temperature._handle_coordinator_update()
    assert temperature.native_value is None


def test_shunt_energy_sensors_use_total_increasing_state_class() -> None:
    """Ensure shunt energy total sensors use a valid monotonic state class."""
    sensor_module = _load_sensor_module()

    shunt_energy_descriptions = [
        description
        for description in sensor_module.SHUNT300_SENSORS
        if description.key
        in {
            sensor_module.KEY_SHUNT_ENERGY_CHARGED_TOTAL,
            sensor_module.KEY_SHUNT_ENERGY_DISCHARGED_TOTAL,
        }
    ]

    assert len(shunt_energy_descriptions) == 2
    for description in shunt_energy_descriptions:
        assert description.device_class == sensor_module.SensorDeviceClass.ENERGY
        assert (
            description.state_class == sensor_module.SensorStateClass.TOTAL_INCREASING
        )


def test_measurement_sensors_declare_display_precision() -> None:
    """Ensure every sensor with a unit suggests a display precision.

    Without a suggestion Home Assistant falls back to the device class default
    in UNITS_PRECISION, which is 0 decimals for a voltage reported in volts, so
    13.7 V is displayed as 14.
    """
    sensor_module = _load_sensor_module()

    groups = [
        name
        for name in dir(sensor_module)
        if name.endswith("_SENSORS") and isinstance(getattr(sensor_module, name), tuple)
    ]
    assert groups, "No sensor description groups found"

    missing = [
        f"{group}:{description.key}"
        for group in groups
        for description in getattr(sensor_module, group)
        if description.native_unit_of_measurement is not None
        and description.suggested_display_precision is None
    ]

    assert not missing, f"Sensors without a suggested display precision: {missing}"


def test_smart_battery_sensors_preserve_three_decimal_values() -> None:
    """Ensure smart-battery display precision preserves parser resolution."""
    sensor_module = _load_sensor_module()

    descriptions = {
        description.key: description
        for description in sensor_module.RENOGY_BATTERY_SENSORS
    }

    for key in ("battery_power", "battery_remaining_capacity", "battery_capacity"):
        assert descriptions[key].suggested_display_precision == 3


def test_measured_voltage_sensors_are_not_rounded_to_integers() -> None:
    """Measured voltages must keep at least one decimal.

    Renogy devices report voltages in 0.1 V steps at coarsest, so displaying
    them as whole volts loses real resolution. Home Assistant's default for the
    voltage device class in volts is 0 decimals, which is why each of these has
    to say so explicitly.
    """
    sensor_module = _load_sensor_module()

    # system_voltage is a nominal rating (12/24 V), not a measurement.
    nominal_keys = {"system_voltage"}

    voltage_precisions = [
        (group, description.key, description.suggested_display_precision)
        for group in dir(sensor_module)
        if group.endswith("_SENSORS")
        and isinstance(getattr(sensor_module, group), tuple)
        for description in getattr(sensor_module, group)
        if description.device_class == sensor_module.SensorDeviceClass.VOLTAGE
        and description.key not in nominal_keys
    ]

    assert voltage_precisions, "No measured voltage sensors found"
    for group, key, precision in voltage_precisions:
        assert precision is not None and precision >= 1, (
            f"{group}:{key} would be displayed as a whole number of volts"
        )


def test_shunt_status_sensor_exposes_troubleshooting_attributes() -> None:
    """Ensure SHUNT300 entities expose extra troubleshooting metadata."""
    sensor_module = _load_sensor_module()

    coordinator = MagicMock()
    coordinator.address = "AA:BB:CC:DD:EE:FF"
    coordinator.device = None
    coordinator.last_update_success = True
    coordinator.data = {}

    device = MagicMock()
    device.address = "AA:BB:CC:DD:EE:FF"
    device.name = "RTMShunt300A1B2"
    device.rssi = None
    device.parsed_data = {
        sensor_module.KEY_SHUNT_CURRENT: 1.23,
        sensor_module.KEY_SHUNT_ENERGY_CHARGED_TOTAL: 0.45,
        sensor_module.KEY_SHUNT_VERBOSE: "1",
        sensor_module.KEY_SHUNT_DECODE_CONFIDENCE: "high",
        sensor_module.KEY_SHUNT_READING_VERIFIED: True,
        "raw_payload": "deadbeef",
        "raw_words": [1, 2, 3],
    }

    description = next(
        item
        for item in sensor_module.SHUNT300_SENSORS
        if item.key == sensor_module.KEY_SHUNT_STATUS
    )

    entity = sensor_module.RenogyBLESensor(
        coordinator,
        device,
        description,
        "Shunt",
        sensor_module.DeviceType.SHUNT300.value,
    )
    attrs = entity.extra_state_attributes

    assert attrs["rssi"] == "N/A"
    assert attrs["data_source"] == "device"
    assert attrs["verbose_mode"] == "enabled"
    assert attrs["status_source"] == "derived_current"
    assert attrs["energy_source"] == "integrated"
    assert attrs["decode_confidence"] == "high"
    assert attrs["reading_verified"] is True
    assert attrs["raw_payload"] == "deadbeef"
    assert attrs["raw_words"] == [1, 2, 3]


def test_shunt_status_sensor_preserves_zero_decode_confidence() -> None:
    """Ensure zero decode confidence remains visible in troubleshooting attributes."""
    sensor_module = _load_sensor_module()

    coordinator = MagicMock()
    coordinator.address = "AA:BB:CC:DD:EE:FF"
    coordinator.device = None
    coordinator.last_update_success = True
    coordinator.data = {}

    device = MagicMock()
    device.address = "AA:BB:CC:DD:EE:FF"
    device.name = "RTMShunt300A1B2"
    device.rssi = None
    device.parsed_data = {
        sensor_module.KEY_SHUNT_CURRENT: 1.23,
        sensor_module.KEY_SHUNT_DECODE_CONFIDENCE: 0,
    }

    description = next(
        item
        for item in sensor_module.SHUNT300_SENSORS
        if item.key == sensor_module.KEY_SHUNT_STATUS
    )

    entity = sensor_module.RenogyBLESensor(
        coordinator,
        device,
        description,
        "Shunt",
        sensor_module.DeviceType.SHUNT300.value,
    )

    assert entity.extra_state_attributes["decode_confidence"] == 0


def test_shunt_energy_counter_reset_handling() -> None:
    """Ensure shunt energy totals stay monotonic after an integration reset."""
    sensor_module = _load_sensor_module()

    coordinator = MagicMock()
    coordinator.address = "AA:BB:CC:DD:EE:FF"
    coordinator.device = None
    coordinator.last_update_success = True
    coordinator.data = {}

    device = MagicMock()
    device.address = "AA:BB:CC:DD:EE:FF"
    device.name = "RTMShunt300A1B2"
    device.rssi = None
    device.parsed_data = {
        sensor_module.KEY_SHUNT_ENERGY_CHARGED_TOTAL: 1.0,
    }

    description = next(
        item
        for item in sensor_module.SHUNT300_SENSORS
        if item.key == sensor_module.KEY_SHUNT_ENERGY_CHARGED_TOTAL
    )

    entity = sensor_module.RenogyBLESensor(
        coordinator,
        device,
        description,
        "Shunt",
        sensor_module.DeviceType.SHUNT300.value,
    )

    assert entity.native_value == 1.0

    entity._attr_native_value = None
    device.parsed_data[sensor_module.KEY_SHUNT_ENERGY_CHARGED_TOTAL] = 0.2

    assert entity.native_value == 1.2
    assert entity.extra_restore_state_data.as_dict()["offset"] == 1.0
    assert entity.extra_restore_state_data.as_dict()["reset_count"] == 1


def test_shunt_energy_counter_restores_offset_after_restart() -> None:
    """Ensure restored totals resume from the last adjusted value after restart."""
    sensor_module = _load_sensor_module()

    coordinator = MagicMock()
    coordinator.address = "AA:BB:CC:DD:EE:FF"
    coordinator.device = None
    coordinator.last_update_success = True
    coordinator.data = {}

    device = MagicMock()
    device.address = "AA:BB:CC:DD:EE:FF"
    device.name = "RTMShunt300A1B2"
    device.rssi = None
    device.parsed_data = {}

    description = next(
        item
        for item in sensor_module.SHUNT300_SENSORS
        if item.key == sensor_module.KEY_SHUNT_ENERGY_CHARGED_TOTAL
    )

    entity = sensor_module.RenogyBLESensor(
        coordinator,
        device,
        description,
        "Shunt",
        sensor_module.DeviceType.SHUNT300.value,
    )
    entity._mock_last_state = types.SimpleNamespace(state="1.2")
    entity._mock_last_extra_data = sensor_module.ShuntEnergyRestoreData(
        offset=1.0,
        last_raw=0.2,
        last_adjusted=1.2,
        reset_count=1,
        last_reset="2026-04-04T00:00:00",
    )

    asyncio.run(entity.async_added_to_hass())

    assert entity.native_value == 1.2

    entity._attr_native_value = None
    device.parsed_data[sensor_module.KEY_SHUNT_ENERGY_CHARGED_TOTAL] = 0.3

    assert entity.native_value == 1.3
    assert entity.extra_restore_state_data.as_dict()["offset"] == 1.0


def test_shunt_energy_counter_restores_without_extra_metadata() -> None:
    """Ensure upgrades from older restore data do not move the total backward."""
    sensor_module = _load_sensor_module()

    coordinator = MagicMock()
    coordinator.address = "AA:BB:CC:DD:EE:FF"
    coordinator.device = None
    coordinator.last_update_success = True
    coordinator.data = {}

    device = MagicMock()
    device.address = "AA:BB:CC:DD:EE:FF"
    device.name = "RTMShunt300A1B2"
    device.rssi = None
    device.parsed_data = {
        sensor_module.KEY_SHUNT_ENERGY_CHARGED_TOTAL: 0.3,
    }

    description = next(
        item
        for item in sensor_module.SHUNT300_SENSORS
        if item.key == sensor_module.KEY_SHUNT_ENERGY_CHARGED_TOTAL
    )

    entity = sensor_module.RenogyBLESensor(
        coordinator,
        device,
        description,
        "Shunt",
        sensor_module.DeviceType.SHUNT300.value,
    )
    entity._mock_last_state = types.SimpleNamespace(state="1.2")

    asyncio.run(entity.async_added_to_hass())

    assert entity.native_value == 1.2

    entity._attr_native_value = None

    assert entity.native_value == 1.2
    assert round(entity.extra_restore_state_data.as_dict()["offset"], 3) == 0.9

    entity._attr_native_value = None
    device.parsed_data[sensor_module.KEY_SHUNT_ENERGY_CHARGED_TOTAL] = 0.4

    assert entity.native_value == 1.3


def test_inverter_sensor_mapping_uses_library_field_names() -> None:
    """Ensure inverter entities map directly to renogy-ble parsed field names."""
    sensor_module = _load_sensor_module()

    descriptions = {
        description.key: description for description in sensor_module.INVERTER_SENSORS
    }
    sample_data = {
        sensor_module.KEY_BATTERY_VOLTAGE: 40.0,
        sensor_module.KEY_AC_OUTPUT_VOLTAGE: 230.0,
        sensor_module.KEY_AC_OUTPUT_CURRENT: 5.0,
        sensor_module.KEY_AC_OUTPUT_FREQUENCY: 50.0,
        sensor_module.KEY_INPUT_FREQUENCY: 50.0,
        sensor_module.KEY_LOAD_ACTIVE_POWER: 500,
        sensor_module.KEY_LOAD_APPARENT_POWER: 550,
        sensor_module.KEY_TEMPERATURE: 25.3,
        sensor_module.KEY_DEVICE_ID: 32,
        sensor_module.KEY_MODEL: "RIV1220PU-126",
    }

    expected_values = {
        sensor_module.KEY_BATTERY_VOLTAGE: 40.0,
        sensor_module.KEY_AC_OUTPUT_VOLTAGE: 230.0,
        sensor_module.KEY_LOAD_ACTIVE_POWER: 500,
        sensor_module.KEY_MODEL: "RIV1220PU-126",
    }
    for key, expected in expected_values.items():
        assert descriptions[key].value_fn is None
        assert (
            _read_sensor_value(sensor_module, descriptions[key], sample_data)
            == expected
        )


def test_battery_sensor_mapping_uses_library_field_names() -> None:
    """Ensure battery entities map directly to renogy-ble battery data keys."""
    sensor_module = _load_sensor_module()

    descriptions = {
        description.key: description
        for description in sensor_module.RENOGY_BATTERY_SENSORS
    }
    sample_data = {
        sensor_module.KEY_BATTERY_VOLTAGE: 51.2,
        sensor_module.KEY_BATTERY_CURRENT: 12.34,
        sensor_module.KEY_BATTERY_POWER: 631.8,
        sensor_module.KEY_BATTERY_PERCENTAGE: 50.0,
        sensor_module.KEY_BATTERY_TEMPERATURE: 22.0,
        sensor_module.KEY_BATTERY_REMAINING_CAPACITY: 50.0,
        sensor_module.KEY_BATTERY_CAPACITY: 100,
        sensor_module.KEY_BATTERY_CYCLE_COUNT: 42,
        sensor_module.KEY_CELL_COUNT: 4,
        sensor_module.KEY_CELL_VOLTAGE_MIN: 32.9,
        sensor_module.KEY_CELL_VOLTAGE_MAX: 33.2,
        sensor_module.KEY_CELL_VOLTAGE_DELTA: 0.3,
        sensor_module.KEY_BATTERY_PROBLEM_CODE: 16,
        sensor_module.KEY_MODEL: "Renogy BT Battery Pro",
        sensor_module.KEY_SW_VERSION: "2.10",
    }

    expected_values = {
        sensor_module.KEY_BATTERY_VOLTAGE: 51.2,
        sensor_module.KEY_BATTERY_POWER: 631.8,
        sensor_module.KEY_BATTERY_CAPACITY: 100,
        sensor_module.KEY_CELL_COUNT: 4,
        sensor_module.KEY_CELL_VOLTAGE_DELTA: 0.3,
        sensor_module.KEY_SW_VERSION: "2.10",
    }
    for key, expected in expected_values.items():
        assert descriptions[key].value_fn is None
        assert (
            _read_sensor_value(sensor_module, descriptions[key], sample_data)
            == expected
        )


def test_sensor_setup_registers_hub_battery_sensor_layer() -> None:
    """Ensure the sensor platform activates the logical Hub battery layer."""
    sensor_module = _load_sensor_module()

    coordinator = MagicMock()
    coordinator.device = None
    coordinator.address = "F0:F8:F2:57:47:0D"

    hass = MagicMock()
    hass.data = {
        sensor_module.DOMAIN: {
            "entry-1": {
                "coordinator": coordinator,
            }
        }
    }

    config_entry = MagicMock()
    config_entry.entry_id = "entry-1"
    config_entry.data = {
        sensor_module.CONF_DEVICE_TYPE: sensor_module.DeviceType.INVERTER.value
    }

    async_add_entities = MagicMock()

    with patch.object(
        sensor_module,
        "create_entities_helper",
        return_value=[],
    ):
        with patch.object(
            sensor_module,
            "setup_hub_battery_sensors",
        ) as setup_hub:
            asyncio.run(
                sensor_module.async_setup_entry(
                    hass,
                    config_entry,
                    async_add_entities,
                )
            )

    setup_hub.assert_called_once_with(
        config_entry,
        coordinator,
        async_add_entities,
    )


def test_inverter_sensors_cover_profile_fields() -> None:
    """Ensure common and RIV-only inverter fields have entity descriptions."""
    sensor_module = _load_sensor_module()

    keys = {description.key for description in sensor_module.INVERTER_SENSORS}
    assert {
        "ac_input_voltage",
        "ac_input_current",
        "battery_percentage",
        "charging_current",
        "solar_voltage",
        "solar_current",
        "solar_power",
        "charging_power",
        "charging_status",
    } <= keys
    assert {
        description.key for description in sensor_module.RIV4835CSH1S_INVERTER_SENSORS
    } == {"line_charging_current"}


def test_line_charging_current_only_created_for_riv_profile() -> None:
    """Generic inverters should not gain an unavailable RIV-only entity."""
    sensor_module = _load_sensor_module()
    coordinator = MagicMock()
    coordinator.address = "AA:BB:CC:DD:EE:FF"

    generic_entities = sensor_module.create_entities_helper(
        coordinator,
        None,
        sensor_module.DeviceType.INVERTER.value,
        sensor_module.DEFAULT_INVERTER_PROFILE,
    )
    riv_entities = sensor_module.create_entities_helper(
        coordinator,
        None,
        sensor_module.DeviceType.INVERTER.value,
        sensor_module.RIV4835CSH1S_INVERTER_PROFILE,
    )

    assert "line_charging_current" not in {
        entity.entity_description.key for entity in generic_entities
    }
    assert "line_charging_current" in {
        entity.entity_description.key for entity in riv_entities
    }


def test_static_diagnostics_use_preserved_metadata_after_partial_poll() -> None:
    """Partial device data must not hide metadata retained by the coordinator."""
    sensor_module = _load_sensor_module()
    device = MagicMock(address="AA:BB:CC:DD:EE:FF")
    device.name = "Rover"
    device.parsed_data = {"battery_voltage": 13.6}
    coordinator = MagicMock(address=device.address, device=device)
    coordinator.data = {
        "model": "RNG-CTRL-RVR",
        "device_id": 1,
        "battery_voltage": 13.6,
        "pv_power": 22.0,
    }
    descriptions = {
        d.key: d
        for group in (
            sensor_module.CONTROLLER_SENSORS,
            sensor_module.BATTERY_SENSORS,
            sensor_module.PV_SENSORS,
        )
        for d in group
    }
    entities = {
        key: sensor_module.RenogyBLESensor(
            coordinator, device, descriptions[key], device_type="controller"
        )
        for key in ("model", "device_id", "battery_voltage", "pv_power")
    }
    assert entities["model"].native_value == "RNG-CTRL-RVR"
    assert entities["device_id"].native_value == 1
    assert entities["battery_voltage"].native_value == 13.6
    assert entities["pv_power"].native_value is None

    # Fresh device metadata wins over the retained values.
    device.parsed_data = {"battery_voltage": 13.6, "model": "NEW-MODEL", "device_id": 2}
    for key, expected in (("model", "NEW-MODEL"), ("device_id", 2)):
        entities[key]._handle_coordinator_update()
        assert entities[key].native_value == expected

    # Metadata never observed by either source remains unknown.
    device.parsed_data = {"battery_voltage": 13.7}
    coordinator.data = dict(device.parsed_data)
    for key in ("model", "device_id"):
        entities[key]._handle_coordinator_update()
        assert entities[key].native_value is None


def test_controller_parameter_sensors_read_the_charging_block() -> None:
    """The read-only members of the parameter block are diagnostic sensors."""
    sensor_module = _load_sensor_module()

    descriptions = {
        description.key: description
        for description in sensor_module.CONTROLLER_PARAMETER_SENSORS
    }
    assert set(descriptions) == {
        sensor_module.KEY_SYSTEM_VOLTAGE,
        sensor_module.KEY_END_OF_CHARGE_SOC,
        sensor_module.KEY_END_OF_DISCHARGE_SOC,
        sensor_module.KEY_LOAD_WORKING_MODE,
    }
    assert all(
        description.entity_category == sensor_module.EntityCategory.DIAGNOSTIC
        for description in descriptions.values()
    )
    assert (
        sensor_module.SENSORS_BY_DEVICE_TYPE[sensor_module.DeviceType.CONTROLLER.value][
            "Parameters"
        ]
        is sensor_module.CONTROLLER_PARAMETER_SENSORS
    )

    # the frame captured from an RNG-CTRL-RVR on 2026-09-12
    data = {
        sensor_module.KEY_SYSTEM_VOLTAGE: "auto",
        sensor_module.KEY_END_OF_CHARGE_SOC: 100,
        sensor_module.KEY_END_OF_DISCHARGE_SOC: 50,
        sensor_module.KEY_LOAD_WORKING_MODE: "always_on",
    }

    def read(key: str, sample: dict[str, Any] = data) -> Any:
        return _read_sensor_value(sensor_module, descriptions[key], sample)

    # The library normalizes auto-detection to a semantic label.
    assert read(sensor_module.KEY_SYSTEM_VOLTAGE) == "auto"
    assert read(sensor_module.KEY_SYSTEM_VOLTAGE, {"system_voltage": 12}) == 12
    assert read(sensor_module.KEY_END_OF_CHARGE_SOC) == 100
    assert read(sensor_module.KEY_END_OF_DISCHARGE_SOC) == 50
    assert read(sensor_module.KEY_LOAD_WORKING_MODE) == "always_on"


def test_controller_daily_extreme_sensors_use_library_field_names() -> None:
    """The day's battery-voltage and current extremes map to library fields."""
    sensor_module = _load_sensor_module()

    # voltage extremes sit with the battery sensors, current extremes next to the
    # existing daily power maximum in the PV group
    descriptions = {
        d.key: d for d in sensor_module.BATTERY_SENSORS + sensor_module.PV_SENSORS
    }
    m = sensor_module
    keys = {
        m.KEY_DAILY_MIN_BATTERY_VOLTAGE: "daily_min_battery_voltage",
        m.KEY_DAILY_MAX_BATTERY_VOLTAGE: "daily_max_battery_voltage",
        m.KEY_MAX_CHARGING_CURRENT_TODAY: "max_charging_current_today",
        m.KEY_MAX_DISCHARGING_CURRENT_TODAY: "max_discharging_current_today",
    }
    battery_keys = {d.key for d in sensor_module.BATTERY_SENSORS}
    assert {"daily_min_battery_voltage", "daily_max_battery_voltage"} <= battery_keys
    assert "max_charging_current_today" not in battery_keys
    assert set(keys) == set(keys.values())  # constants name the library fields
    data = {
        "daily_min_battery_voltage": 12.7,
        "daily_max_battery_voltage": 15.5,
        "max_charging_current_today": 4.46,
        "max_discharging_current_today": 0.21,
    }
    for key in keys:
        assert descriptions[key].value_fn is None
        assert descriptions[key].suggested_display_precision is not None
        assert _read_sensor_value(sensor_module, descriptions[key], data) == data[key]
    assert descriptions["max_charging_current_today"].native_unit_of_measurement == "A"
    assert descriptions["daily_max_battery_voltage"].suggested_display_precision == 1
