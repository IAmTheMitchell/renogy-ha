"""BLE communication module for Renogy devices."""

from __future__ import annotations

import asyncio
import importlib
import logging
import time
import traceback
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from types import ModuleType
from typing import TYPE_CHECKING, Any, cast

from bleak import BleakError
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import (
    BluetoothChange,
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
)
from homeassistant.components.bluetooth.active_update_coordinator import (
    ActiveBluetoothDataUpdateCoordinator,
)
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from renogy_ble import SettingValue
from renogy_ble.ble import (
    RenogyBleClient,
    RenogyBLEDevice,
    clean_device_name,
)

from .const import (
    DEFAULT_DEVICE_TYPE,
    DEFAULT_MAX_FAILURES,
    DEFAULT_NON_SHUNT_CONNECTION_MODE,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SHUNT_CONNECTION_MODE,
    DEFAULT_UNAVAILABLE_RETRY_INTERVAL,
    RIV4835CSH1S_INVERTER_PROFILE,
    STATIC_DEVICE_INFO_KEYS,
    DeviceType,
    NonShuntConnectionMode,
    ShuntConnectionMode,
)
from .device_name import (
    detect_device_type_from_ble_name,
    detect_device_type_from_model,
    has_real_device_name,
)

try:
    renogy_ble_shunt: ModuleType | None = importlib.import_module("renogy_ble.shunt")
except ImportError:
    renogy_ble_shunt = None

if renogy_ble_shunt is not None:
    shunt_client_class = getattr(renogy_ble_shunt, "ShuntBleClient", None)
else:
    shunt_client_class = None

if TYPE_CHECKING:
    from renogy_ble.shunt import ShuntBleClient, ShuntSubscription

SHUNT_FORCE_UPDATE_INTERVAL_SECONDS = 300
SHUNT_STARTUP_READY_TIMEOUT_SECONDS = 30.0
SHUNT_NOTIFICATION_TIMEOUT_SECONDS = 60.0
SHUNT_WATCHDOG_CHECK_INTERVAL_SECONDS = 5.0
SHUNT_RECONNECT_DELAY_SECONDS = 10.0


class RenogyActiveBluetoothCoordinator(
    ActiveBluetoothDataUpdateCoordinator[dict[str, Any]]
):
    """Class to manage fetching Renogy BLE data via active connections."""

    def __init__(
        self,
        hass: HomeAssistant,
        logger: logging.Logger,
        *,
        address: str,
        scan_interval: int = DEFAULT_SCAN_INTERVAL,
        device_type: str = DEFAULT_DEVICE_TYPE,
        shunt_connection_mode: str = DEFAULT_SHUNT_CONNECTION_MODE,
        non_shunt_connection_mode: str = DEFAULT_NON_SHUNT_CONNECTION_MODE,
        max_failures: int = DEFAULT_MAX_FAILURES,
        unavailable_retry_interval: int = DEFAULT_UNAVAILABLE_RETRY_INTERVAL,
        model_hint: str | None = None,
        inverter_diagnostics: bool = False,
        device_name: str | None = None,
        device_data_callback: Callable[[RenogyBLEDevice], Awaitable[None]]
        | None = None,
    ):
        """Initialize the coordinator."""
        super().__init__(
            hass=hass,
            logger=logger,
            address=address,
            needs_poll_method=self._needs_poll,
            poll_method=self._async_poll_device,
            mode=BluetoothScanningMode.ACTIVE,
            connectable=True,
        )
        self.device: RenogyBLEDevice | None = None
        self._last_advertised_name: str | None = None
        # The name resolved when the device was added, kept across restarts by
        # the config entry. Advertisements are an unreliable source for it: the
        # local name rides in the scan response only, so it is absent under
        # passive scanning and merely intermittent under active scanning, which
        # connection attempts keep suspending.
        self.configured_name = (
            device_name if has_real_device_name(device_name, address) else None
        )
        self.scan_interval = scan_interval
        self.shunt_connection_mode = shunt_connection_mode
        self.non_shunt_connection_mode = non_shunt_connection_mode
        self.max_failures = max_failures
        self.unavailable_retry_interval = unavailable_retry_interval
        self.device_type = device_type
        self.model_hint = model_hint
        self.inverter_diagnostics = (
            inverter_diagnostics
            and device_type == DeviceType.INVERTER.value
            and model_hint == RIV4835CSH1S_INVERTER_PROFILE
        )
        self._inverter_diagnostic_cache: dict[str, Any] | None = None
        self.last_poll_time: datetime | None = None
        # Only completed polls containing Program 01 advance its readback revision.
        self.output_priority_readback: tuple[int, str | None] = (0, None)
        self.device_data_callback = device_data_callback
        self.logger.debug(
            "Initialized coordinator for %s as %s with %ss interval "
            "(%s shunt mode, %s non-shunt mode)",
            address,
            device_type,
            scan_interval,
            shunt_connection_mode,
            non_shunt_connection_mode,
        )

        self._ble_client = self._build_ble_client_for_type(device_type)
        self._shunt_listener_task: asyncio.Task[Any] | None = None
        self._shunt_startup_gate_complete = False
        self._last_sustained_shunt_push = 0.0
        self._last_sustained_shunt_data: dict[str, Any] = {}
        # Updated whenever the subscription delivers a valid parsed reading.
        self._last_sustained_shunt_notification = 0.0
        self._shunt_subscription: ShuntSubscription | None = None

        # Add required properties for Home Assistant CoordinatorEntity compatibility
        self.last_update_success = True
        self._update_listeners: list[Callable[[], None]] = []
        self.update_interval = timedelta(seconds=scan_interval)
        self._unsub_refresh = None
        self._request_refresh_task = None

        # Add connection lock to prevent multiple concurrent connections
        self._connection_lock = asyncio.Lock()
        self._connection_in_progress = False

        # Warn only once when the reported model contradicts the configured type
        self._model_mismatch_warned = False

    def _build_ble_client_for_type(self, device_type: str) -> RenogyBleClient:
        """Build a BLE client suitable for the configured device type."""
        scanner = bluetooth.async_get_scanner(self.hass)
        if device_type == DeviceType.SHUNT300.value and shunt_client_class is not None:
            return cast(RenogyBleClient, shunt_client_class())

        if device_type == DeviceType.SHUNT300.value:
            self.logger.warning(
                "ShuntBleClient not available in installed renogy-ble; "
                "falling back to RenogyBleClient for %s",
                self.address,
            )
        return self._build_generic_ble_client(scanner)

    def _build_generic_ble_client(self, scanner: Any) -> RenogyBleClient:
        """Build the generic library client for the active device mode."""
        client_kwargs: dict[str, Any] = {"scanner": scanner}
        if self._uses_persistent_non_shunt_session():
            client_kwargs["transport_mode"] = (
                NonShuntConnectionMode.PERSISTENT_SESSION.value
            )

        return RenogyBleClient(**client_kwargs)

    def _client_transport_mode(self) -> str:
        """Return the active transport mode reported by the current BLE client."""
        return getattr(
            self._ble_client,
            "transport_mode",
            getattr(
                self._ble_client,
                "_transport_mode",
                NonShuntConnectionMode.INTERMITTENT.value,
            ),
        )

    def _uses_sustained_shunt_listener(self, device_type: str | None = None) -> bool:
        """Return whether this coordinator should keep a sustained shunt listener."""
        resolved_type = device_type or self.device_type
        return (
            resolved_type == DeviceType.SHUNT300.value
            and self.shunt_connection_mode == ShuntConnectionMode.SUSTAINED.value
        )

    def _uses_intermittent_shunt_reads(self, device_type: str | None = None) -> bool:
        """Return whether this coordinator should use intermittent shunt reads."""
        resolved_type = device_type or self.device_type
        return (
            resolved_type == DeviceType.SHUNT300.value
            and self.shunt_connection_mode == ShuntConnectionMode.INTERMITTENT.value
        )

    def _uses_persistent_non_shunt_session(
        self, device_type: str | None = None
    ) -> bool:
        """Return whether persistent mode is enabled for a non-shunt device."""
        resolved_type = device_type or self.device_type
        return (
            resolved_type != DeviceType.SHUNT300.value
            and self.non_shunt_connection_mode
            == NonShuntConnectionMode.PERSISTENT_SESSION.value
        )

    @property
    def device_type(self) -> str:
        """Get the device type from configuration."""
        return self._device_type

    @device_type.setter
    def device_type(self, value: str) -> None:
        """Set the device type."""
        self._device_type = value

    async def async_request_refresh(self) -> None:
        """Request a refresh."""
        self.logger.debug("Manual refresh requested for device %s", self.address)

        if self._uses_sustained_shunt_listener():
            self.logger.debug(
                "Skipping refresh for sustained shunt %s; listener owns updates",
                self.address,
            )
            return

        # If a connection is already in progress, don't start another one
        if self._connection_in_progress:
            self.logger.debug(
                "Connection already in progress, skipping refresh request"
            )
            return

        service_info = self._service_info_for_operation()
        if (
            service_info is None
            and not self._can_use_cached_device_without_service_info()
        ):
            error = RuntimeError(f"No service info available for device {self.address}")
            self.logger.error(
                "No service info available for device %s. Ensure device is within "
                "range and powered on.",
                self.address,
            )
            self._record_poll_availability(False, error)
            self.async_update_listeners()
            return
        if service_info is None:
            self.logger.debug(
                "No service info available for %s; using cached device context for "
                "persistent session refresh",
                self.address,
            )

        try:
            await self._async_poll_device(service_info)
        except Exception as err:
            error_traceback = traceback.format_exc()
            self.logger.debug(
                "Error refreshing device %s: %s\n%s",
                self.address,
                str(err),
                error_traceback,
            )
            self._record_poll_availability(False, err)

        self.async_update_listeners()

    def async_add_listener(
        self, update_callback: Callable[[], None], context: Any = None
    ) -> Callable[[], None]:
        """Listen for data updates."""
        if update_callback not in self._update_listeners:
            self._update_listeners.append(update_callback)

        def remove_listener() -> None:
            """Remove update callback."""
            if update_callback in self._update_listeners:
                self._update_listeners.remove(update_callback)

        return remove_listener

    def async_update_listeners(self) -> None:
        """Update all registered listeners."""
        for update_callback in self._update_listeners:
            update_callback()

    def _record_poll_availability(
        self, success: bool, error: Exception | None = None
    ) -> None:
        """Apply one poll result while honoring the device failure threshold."""
        if self.device is None:
            self.last_update_success = success
            return

        self.device.update_availability(success, error)
        # Keep coordinator success tied to the most recent operation. Entity
        # availability is resolved separately from the device's failure grace.
        self.last_update_success = success

    def _schedule_refresh(self) -> None:
        """Schedule a refresh with the update interval."""
        if self._unsub_refresh:
            self._unsub_refresh()
            self._unsub_refresh = None

        # Schedule the next refresh based on our scan interval
        self._unsub_refresh = async_track_time_interval(
            self.hass, self._handle_refresh_interval, self.update_interval
        )
        self.logger.debug("Scheduled next refresh in %s seconds", self.scan_interval)

    async def _handle_refresh_interval(self, _now=None):
        """Handle a refresh interval occurring."""
        self.logger.debug("Regular interval refresh for %s", self.address)
        await self.async_request_refresh()

    def async_start(self) -> Callable[[], None]:
        """Start polling."""
        self.logger.debug("Starting polling for device %s", self.address)

        def _unsub() -> None:
            """Unsubscribe from updates."""
            if self._unsub_refresh:
                self._unsub_refresh()
                self._unsub_refresh = None

        _unsub()  # Cancel any previous subscriptions

        if self._uses_sustained_shunt_listener():
            if (
                self._shunt_listener_task is not None
                and not self._shunt_listener_task.done()
            ):
                return self.async_stop
            create_task = getattr(self.hass, "async_create_background_task", None)
            if callable(create_task):
                self._shunt_listener_task = create_task(
                    self._shunt_notification_loop(),
                    name=f"renogy_shunt_{self.address}",
                )
            else:
                self._shunt_listener_task = self.hass.async_create_task(
                    self._shunt_notification_loop()
                )
            return self.async_stop

        # We use the active update coordinator's start method
        # which already handles the bluetooth subscriptions
        result = super().async_start()

        # Schedule regular refreshes at our configured interval
        self._schedule_refresh()

        # Perform an initial refresh to get data as soon as possible
        self.hass.async_create_task(self.async_request_refresh())

        return result

    def _async_cancel_bluetooth_subscription(self) -> None:
        """Cancel the bluetooth subscription."""
        if hasattr(self, "_unsubscribe_bluetooth") and self._unsubscribe_bluetooth:
            self._unsubscribe_bluetooth()
            self._unsubscribe_bluetooth = None

    def _service_info_for_operation(self) -> BluetoothServiceInfoBleak | None:
        """Return the latest Home Assistant Bluetooth service info, if available."""
        return bluetooth.async_last_service_info(self.hass, self.address)

    def _can_use_cached_device_without_service_info(self) -> bool:
        """Return whether operations can fall back to the cached BLE device."""
        return (
            self.device is not None
            and self._client_transport_mode()
            == NonShuntConnectionMode.PERSISTENT_SESSION.value
        )

    def async_stop(self) -> None:
        """Stop polling."""
        if self._unsub_refresh:
            self._unsub_refresh()
            self._unsub_refresh = None

        if (
            self._shunt_listener_task is not None
            and not self._shunt_listener_task.cancelling()
        ):
            self._shunt_listener_task.cancel()

        self._async_cancel_bluetooth_subscription()

        # Clean up any other resources that might need to be released
        self._update_listeners = []

    async def async_shutdown(self) -> None:
        """Stop polling and release any persistent BLE sessions."""
        self.async_stop()
        if self._shunt_subscription is not None:
            await self._shunt_subscription.close()
        if self._shunt_listener_task is not None:
            try:
                await self._shunt_listener_task
            except asyncio.CancelledError:
                pass
            self._shunt_listener_task = None

        close_client = getattr(self._ble_client, "close", None)
        if callable(close_client):
            await close_client()

    def _resolve_name(self, service_info: BluetoothServiceInfoBleak) -> str | None:
        """Prefer the last actual local name over OS and configuration fallbacks.

        Home Assistant's service-info name may itself be an OS alias. Cache
        only AdvertisementData.local_name so nameless packets cannot replace
        a confirmed protocol name with that alias or an older configured name.
        """
        local_name = getattr(service_info.advertisement, "local_name", None)
        if has_real_device_name(local_name, service_info.address):
            self._last_advertised_name = clean_device_name(local_name)
        for candidate in (
            self._last_advertised_name,
            service_info.name,
            getattr(service_info.device, "name", None),
            self.configured_name,
        ):
            if has_real_device_name(candidate, service_info.address):
                return clean_device_name(candidate)
        return None

    def _update_device_from_service_info(
        self, service_info: BluetoothServiceInfoBleak
    ) -> RenogyBLEDevice:
        """Ensure the device instance is updated from Bluetooth service info."""
        manufacturer_data = getattr(service_info.advertisement, "manufacturer_data", {})
        if not manufacturer_data and self.device is not None:
            # Some follow-up advertisements omit manufacturer data entirely.
            manufacturer_data = self.device.manufacturer_data
        resolved_name = self._resolve_name(service_info)
        detected_type = detect_device_type_from_ble_name(
            resolved_name,
            self.device_type,
            manufacturer_data=manufacturer_data,
            address=service_info.address,
        )
        if self.device_type != detected_type:
            self.logger.debug(
                "Detected %s device from BLE name: %s",
                detected_type,
                service_info.name,
            )
            self.device_type = detected_type

        if not self.device:
            self.logger.debug(
                "Creating new RenogyBLEDevice for %s as %s",
                service_info.address,
                detected_type,
            )
            self.device = RenogyBLEDevice(
                service_info.device,
                service_info.advertisement.rssi,
                device_type=detected_type,
                manufacturer_data=manufacturer_data,
                advertisement_name=resolved_name,
                max_failures=self.max_failures,
                unavailable_retry_interval=self.unavailable_retry_interval,
                model_hint=self.model_hint,
            )
            # Apply the same precedence to the initial display name and the
            # advertisement name used by the library for protocol selection.
            if resolved_name:
                self.device.name = resolved_name
        else:
            old_name = self.device.name
            self.device.ble_device = service_info.device
            self.device.manufacturer_data = dict(manufacturer_data)
            # Keep names read from hardware stable, but allow a real
            # advertisement to replace an unconfirmed OS or configured name.
            hardware_name = self.device.parsed_data.get("device_name")
            if resolved_name:
                self.device.advertised_name = resolved_name
            if (
                resolved_name
                and not has_real_device_name(hardware_name, self.address)
                and old_name != resolved_name
            ):
                self.device.name = resolved_name
                self.logger.debug(
                    "Updated device name from '%s' to '%s'",
                    old_name,
                    resolved_name,
                )

            self.device.rssi = (
                service_info.advertisement.rssi
                if service_info.advertisement.rssi is not None
                else service_info.device.rssi
            )

            if self.device.device_type != self.device_type:
                self.logger.debug(
                    "Updating device type from '%s' to '%s'",
                    self.device.device_type,
                    self.device_type,
                )
                self.device.device_type = self.device_type

            # Service-info refreshes must not drop the configured register profile.
            self.device.model_hint = self.model_hint

        if (
            self.device.device_type == DeviceType.SHUNT300.value
            and shunt_client_class is not None
            and not isinstance(self._ble_client, shunt_client_class)
        ):
            self.logger.debug(
                "Switching BLE client to Smart Shunt handler for %s",
                service_info.address,
            )
            self._ble_client = cast(RenogyBleClient, shunt_client_class())
        elif (
            self.device.device_type != DeviceType.SHUNT300.value
            and self._uses_persistent_non_shunt_session(self.device.device_type)
            and self._client_transport_mode()
            != NonShuntConnectionMode.PERSISTENT_SESSION.value
        ):
            self.logger.debug(
                "Switching BLE client to persistent non-shunt mode for %s",
                service_info.address,
            )
            self._ble_client = self._build_generic_ble_client(
                bluetooth.async_get_scanner(self.hass)
            )
        elif (
            self.device.device_type != DeviceType.SHUNT300.value
            and not self._uses_persistent_non_shunt_session(self.device.device_type)
            and self._client_transport_mode()
            == NonShuntConnectionMode.PERSISTENT_SESSION.value
        ):
            self.logger.debug(
                "Switching BLE client to intermittent non-shunt mode for %s",
                service_info.address,
            )
            self._ble_client = self._build_generic_ble_client(
                bluetooth.async_get_scanner(self.hass)
            )

        return self.device

    @callback
    def _needs_poll(
        self,
        service_info: BluetoothServiceInfoBleak,
        last_poll: float | None,
    ) -> bool:
        """Determine if device needs polling based on time since last poll."""
        if self._uses_sustained_shunt_listener():
            return False

        # Only poll if hass is running and device is connectable
        if self.hass.state != CoreState.running:
            return False

        # Check if we have a connectable device
        connectable_device = bluetooth.async_ble_device_from_address(
            self.hass, service_info.device.address, connectable=True
        )
        if not connectable_device:
            self.logger.warning(
                "No connectable device found for %s", service_info.address
            )
            return False

        # If a connection is already in progress, don't start another one
        if self._connection_in_progress:
            self.logger.debug("Connection already in progress, skipping poll")
            return False

        # If we've never polled or it's been longer than the scan interval, poll
        if last_poll is None:
            self.logger.debug("First poll for device %s", service_info.address)
            return True

        # Check if enough time has elapsed since the last poll
        time_since_poll = datetime.now().timestamp() - last_poll
        should_poll = time_since_poll >= self.scan_interval

        if should_poll:
            self.logger.debug(
                "Time to poll device %s after %.1fs",
                service_info.address,
                time_since_poll,
            )

        return should_poll

    def _publish_sustained_shunt_update(self, parsed_data: dict[str, Any]) -> None:
        """Publish normalized library readings and update HA availability."""
        now = time.monotonic()
        self._last_sustained_shunt_notification = now
        changed = any(
            parsed_data.get(key) != self._last_sustained_shunt_data.get(key)
            for key in (
                "shunt_voltage",
                "shunt_current",
                "shunt_power",
                "shunt_soc",
                "energy_charged_total",
                "energy_discharged_total",
            )
        )
        stale = (
            now - self._last_sustained_shunt_push >= SHUNT_FORCE_UPDATE_INTERVAL_SECONDS
        )
        was_available = self.last_update_success
        self._record_poll_availability(True)
        # Keep the recovery path alive after a transient listener failure even
        # when the first restored payload matches the previous values.
        if not changed and not stale:
            if not was_available and self.last_update_success:
                self.hass.loop.call_soon_threadsafe(self.async_update_listeners)
            return

        if self.device is not None:
            existing_data = (
                dict(self.device.parsed_data)
                if isinstance(self.device.parsed_data, dict)
                else {}
            )
            existing_data.update(parsed_data)
            self.device.parsed_data = existing_data

        current_data = dict(self.data) if isinstance(self.data, dict) else {}
        current_data.update(parsed_data)
        self.data = current_data
        self.last_update_success = True
        self._last_sustained_shunt_data = dict(parsed_data)
        self._last_sustained_shunt_push = now
        self.hass.loop.call_soon_threadsafe(self.async_update_listeners)

    def _handle_shunt_error(self, error: Exception) -> None:
        """Apply library session errors to HA's failure grace and listeners."""
        self._record_poll_availability(False, error)
        self.hass.loop.call_soon_threadsafe(self.async_update_listeners)
        self.logger.debug("Smart Shunt listener error for %s: %s", self.address, error)

    def _has_connectable_scanner(self) -> bool:
        """Return whether Home Assistant has a connectable scanner available."""
        async_scanner_count = getattr(bluetooth, "async_scanner_count", None)
        if not callable(async_scanner_count):
            return True

        return async_scanner_count(self.hass, connectable=True) > 0

    def _is_fresh_startup_service_info(
        self,
        service_info: BluetoothServiceInfoBleak | None,
        startup_monotonic: float,
    ) -> bool:
        """Return whether service info was seen after startup completed."""
        if service_info is None:
            return False

        seen_time = getattr(service_info, "time", None)
        if seen_time is None:
            return True

        return seen_time >= startup_monotonic

    async def _async_wait_for_shunt_startup_ready(self) -> None:
        """Delay the first sustained shunt connect until HA bluetooth is ready."""
        if self._shunt_startup_gate_complete:
            return

        if getattr(self.hass, "state", None) == CoreState.running:
            self._shunt_startup_gate_complete = True
            return

        startup_monotonic = time.monotonic()
        ready_event = asyncio.Event()

        @callback
        def _async_is_ready(
            service_info: BluetoothServiceInfoBleak | None = None,
        ) -> bool:
            if getattr(self.hass, "state", None) != CoreState.running:
                return False

            if not self._has_connectable_scanner():
                return False

            latest_service_info = service_info or bluetooth.async_last_service_info(
                self.hass,
                self.address,
            )
            return self._is_fresh_startup_service_info(
                latest_service_info,
                startup_monotonic,
            )

        @callback
        def _async_started(_event: Any) -> None:
            if _async_is_ready():
                ready_event.set()

        @callback
        def _async_bluetooth_event(
            service_info: BluetoothServiceInfoBleak,
            change: BluetoothChange,
        ) -> None:
            if change == BluetoothChange.ADVERTISEMENT and _async_is_ready(
                service_info
            ):
                ready_event.set()

        unsub_started = None
        if hasattr(self.hass, "bus") and hasattr(self.hass.bus, "async_listen_once"):
            unsub_started = self.hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_STARTED,
                _async_started,
            )

        unsub_bluetooth = bluetooth.async_register_callback(
            self.hass,
            _async_bluetooth_event,
            {"address": self.address, "connectable": True},
            BluetoothScanningMode.ACTIVE,
        )

        try:
            if not _async_is_ready():
                try:
                    await asyncio.wait_for(
                        ready_event.wait(),
                        timeout=SHUNT_STARTUP_READY_TIMEOUT_SECONDS,
                    )
                except TimeoutError:
                    self.logger.debug(
                        "Timed out waiting for Smart Shunt startup readiness on %s; "
                        "continuing with reconnect",
                        self.address,
                    )
        finally:
            if callable(unsub_started):
                unsub_started()
            unsub_bluetooth()
            self._shunt_startup_gate_complete = True

    def _resolve_shunt_device(self) -> RenogyBLEDevice | None:
        """Supply discovery metadata and enforce HA's unavailable retry cooldown."""
        service_info = bluetooth.async_last_service_info(self.hass, self.address)
        if service_info is None:
            return None
        device = self._update_device_from_service_info(service_info)
        return device if device.should_retry_connection else None

    async def _shunt_notification_loop(self) -> None:
        """Run and supervise the sustained Shunt subscription with recovery."""
        await self._async_wait_for_shunt_startup_ready()

        while True:
            subscription: ShuntSubscription | None = None
            run_task: asyncio.Task[Any] | None = None
            try:
                client = cast("ShuntBleClient", self._ble_client)
                subscription = client.subscribe(
                    resolve_device=self._resolve_shunt_device,
                    rediscover_device=lambda address: (
                        bluetooth.async_ble_device_from_address(
                            self.hass, address, connectable=True
                        )
                    ),
                    on_update=self._publish_sustained_shunt_update,
                    on_error=self._handle_shunt_error,
                )
                self._shunt_subscription = subscription
                # Allow a full watchdog interval for the first valid reading.
                self._last_sustained_shunt_notification = time.monotonic()
                self.logger.debug(
                    "Starting sustained Smart Shunt subscription for %s",
                    self.address,
                )
                # Run the session as a background task so Home Assistant does not
                # wait for it (it never finishes) before completing startup.
                run_task = self.hass.async_create_background_task(
                    subscription.run(),
                    name=f"renogy_shunt_session_{self.address}",
                )

                while not run_task.done():
                    try:
                        await asyncio.wait_for(
                            asyncio.shield(run_task),
                            timeout=SHUNT_WATCHDOG_CHECK_INTERVAL_SECONDS,
                        )
                    except TimeoutError:
                        elapsed = (
                            time.monotonic()
                            - self._last_sustained_shunt_notification
                        )
                        if elapsed >= SHUNT_NOTIFICATION_TIMEOUT_SECONDS:
                            error = RuntimeError(
                                "No valid Smart Shunt updates received for "
                                f"{elapsed:.0f} seconds"
                            )
                            self.logger.warning(
                                "%s from %s; restarting BLE subscription",
                                error,
                                self.address,
                            )
                            self._handle_shunt_error(error)
                            break

                if run_task.done() and not run_task.cancelled():
                    error = run_task.exception()
                    if error is not None:
                        self.logger.warning(
                            "Smart Shunt subscription stopped for %s: %s; "
                            "restarting",
                            self.address,
                            error,
                            exc_info=(type(error), error, error.__traceback__),
                        )
                    else:
                        self.logger.warning(
                            "Smart Shunt subscription exited for %s; restarting",
                            self.address,
                        )

            except asyncio.CancelledError:
                raise
            except Exception as err:
                self._handle_shunt_error(err)
                self.logger.warning(
                    "Unable to run Smart Shunt subscription for %s: %s",
                    self.address,
                    err,
                    exc_info=True,
                )
            finally:
                if run_task is not None and not run_task.done():
                    run_task.cancel()
                    try:
                        await run_task
                    except asyncio.CancelledError:
                        pass
                    except Exception as err:
                        self.logger.debug(
                            "Smart Shunt subscription task ended during cleanup: %s",
                            err,
                        )
                if subscription is not None:
                    try:
                        await subscription.close()
                    except asyncio.CancelledError:
                        raise
                    except Exception as err:
                        self.logger.debug(
                            "Error closing Smart Shunt subscription for %s: %s",
                            self.address,
                            err,
                        )
                if self._shunt_subscription is subscription:
                    self._shunt_subscription = None

            await asyncio.sleep(SHUNT_RECONNECT_DELAY_SECONDS)

    async def _read_device_data(
        self, service_info: BluetoothServiceInfoBleak | None
    ) -> bool:
        """Read data from a Renogy BLE device using active connection."""
        async with self._connection_lock:
            try:
                self._connection_in_progress = True
                success = False
                error: Exception | None = None
                if service_info is not None:
                    device = self._update_device_from_service_info(service_info)
                elif self.device is not None:
                    device = self.device
                    self.logger.debug(
                        "Using cached BLE device for %s without fresh service info",
                        device.address,
                    )
                else:
                    raise RuntimeError(
                        "No cached BLE device is available without service info"
                    )
                self.logger.debug(
                    "Polling %s device: %s (%s)",
                    device.device_type,
                    device.name,
                    device.address,
                )

                try:
                    read_result = await self._ble_client.read_device(device)
                except (BleakError, asyncio.TimeoutError) as err:
                    success = False
                    error = err
                    self.logger.debug(
                        "BLE read failed for %s: %s",
                        device.address,
                        err,
                    )
                else:
                    success = read_result.success
                    error = read_result.error
                    if error is not None and not isinstance(error, Exception):
                        error = Exception(str(error))

                # Keep entities available until the configured failure threshold.
                self._record_poll_availability(success, error)

                # Update coordinator data if successful
                if success and device.parsed_data:
                    # Sensors and registry callbacks read the device directly.
                    # The Bluetooth poll also returns this data to Home Assistant.
                    device.parsed_data = self._merge_static_device_info(
                        dict(device.parsed_data)
                    )
                    self.data = dict(device.parsed_data)
                    output_priority = device.parsed_data.get("output_priority")
                    if isinstance(output_priority, str):
                        self.output_priority_readback = (
                            self.output_priority_readback[0] + 1,
                            output_priority,
                        )
                    self.logger.debug("Updated coordinator data: %s", self.data)
                    self._warn_if_model_mismatch()

                return success
            finally:
                self._connection_in_progress = False

    def _merge_static_device_info(self, fresh: dict[str, Any]) -> dict[str, Any]:
        """Carry static device-info keys forward when a poll could not read them.

        renogy-ble clears the device's parsed data at the start of every poll and
        skips any register section that times out. The BT-TH module answers the
        device-info registers far less reliably than the measurement registers, so
        a successful poll frequently arrives without ``model`` or ``device_id``.
        Replacing the coordinator data wholesale then flips those diagnostic
        sensors to unknown for values that never change. Only the keys listed in
        STATIC_DEVICE_INFO_KEYS are carried; a measurement missing from a poll is
        left missing so a stale reading is never reported as current.
        """
        previous = self.data if isinstance(self.data, dict) else {}
        for key in STATIC_DEVICE_INFO_KEYS:
            if key not in fresh and key in previous:
                fresh[key] = previous[key]
        return fresh

    def _warn_if_model_mismatch(self) -> None:
        """Warn once when the reported model implies a different device type.

        A BT-TH module advertises the same BLE name regardless of the device
        behind it, so entries can end up configured as the default type even
        though the model register identifies e.g. a DC-DC charger.
        """
        if self._model_mismatch_warned or not self.data:
            return

        model = self.data.get("model")
        detected_type = detect_device_type_from_model(model)
        if detected_type is None or detected_type == self.device_type:
            return

        self._model_mismatch_warned = True
        self.logger.warning(
            "Device %s reports model %s, which is a '%s' device, but this "
            "entry is configured as '%s'. Reconfigure the integration entry "
            "to switch the device type and unlock the correct entities.",
            self.address,
            model,
            detected_type,
            self.device_type,
        )

    async def async_set_load_state(self, state: bool) -> bool:
        """Set the DC load on/off."""
        if self._connection_in_progress:
            self.logger.debug("Connection already in progress, skipping load write")
            return False

        service_info = self._service_info_for_operation()
        if (
            service_info is None
            and not self._can_use_cached_device_without_service_info()
        ):
            self.logger.error(
                "No service info available for device %s. Ensure device is within "
                "range and powered on.",
                self.address,
            )
            return False
        if service_info is None:
            self.logger.debug(
                "No service info available for %s; using cached device context for "
                "persistent session load write",
                self.address,
            )

        async with self._connection_lock:
            self._connection_in_progress = True
            try:
                if service_info is not None:
                    device = self._update_device_from_service_info(service_info)
                elif self.device is not None:
                    device = self.device
                else:
                    self.logger.error(
                        "Cannot write load state for %s without a cached BLE device",
                        self.address,
                    )
                    self.last_update_success = False
                    return False
                write_result = await self._ble_client.write_setting(
                    device, "load_enabled", state
                )
                device.update_availability(write_result.success, write_result.error)
                self.last_update_success = write_result.success

                if write_result.success:
                    load_state = "on" if state else "off"
                    if device.parsed_data is not None:
                        device.parsed_data["load_status"] = load_state
                    if isinstance(self.data, dict):
                        self.data["load_status"] = load_state
                    else:
                        self.data = {"load_status": load_state}
                    self.async_update_listeners()

                return write_result.success
            finally:
                self._connection_in_progress = False

    async def _async_poll_device(
        self, service_info: BluetoothServiceInfoBleak | None
    ) -> dict[str, Any]:
        """Poll the device and return parsed data."""
        if self._uses_sustained_shunt_listener():
            return self.data if isinstance(self.data, dict) else {}

        # If a connection is already in progress, don't start another one
        if self._connection_in_progress:
            self.logger.debug("Connection already in progress, skipping poll")
            return self.data if isinstance(self.data, dict) else {}

        self.last_poll_time = datetime.now()
        if self.device is not None and not self.device.should_retry_connection:
            self.logger.debug(
                "Skipping poll for %s during unavailable reconnect cooldown",
                self.address,
            )
            return self.data if isinstance(self.data, dict) else {}

        if service_info is not None:
            self.logger.debug(
                "Polling device: %s (%s)", service_info.name, service_info.address
            )
        elif self.device is not None:
            self.logger.debug(
                "Polling device from cached context: %s (%s)",
                self.device.name,
                self.device.address,
            )

        # Read device data using service_info and Home Assistant's Bluetooth API
        success = await self._read_device_data(service_info)

        if success and self.device and self.device.parsed_data:
            if self.inverter_diagnostics:
                # Keep optional reads and publication serialized with normal polls.
                async with self._connection_lock:
                    self._connection_in_progress = True
                    try:
                        try:
                            diagnostics = (
                                await self._ble_client.read_inverter_diagnostics(
                                    self.device,
                                    previous=self._inverter_diagnostic_cache,
                                )
                            )
                            self._inverter_diagnostic_cache = diagnostics.get(
                                "riv_diagnostics"
                            )
                        except Exception as exc:
                            self.logger.debug(
                                "Optional RIV diagnostics failed: %s", exc
                            )
                            diagnostics = {
                                "riv_diagnostic_read_status": "read_error",
                                "riv_diagnostics": {"read_error": str(exc)},
                            }
                        # Replace only optional diagnostic fields; normal poll success
                        # and current measurement values remain authoritative.
                        self.device.parsed_data = {
                            key: value
                            for key, value in self.device.parsed_data.items()
                            if not key.startswith("riv_")
                        }
                        self.device.parsed_data.update(diagnostics)
                        self.data = dict(self.device.parsed_data)
                    finally:
                        self._connection_in_progress = False
            # Log the parsed data for debugging
            self.logger.debug("Parsed data: %s", self.device.parsed_data)

            # Call the callback if available
            if self.device_data_callback:
                try:
                    await self.device_data_callback(self.device)
                except Exception as e:
                    self.logger.error("Error in device data callback: %s", str(e))

            # Update all listeners after successful data acquisition
            return dict(self.device.parsed_data)

        else:
            failed_address = (
                service_info.address if service_info is not None else self.address
            )
            self.logger.info("Failed to retrieve data from %s", failed_address)
            return self.data if isinstance(self.data, dict) else {}

    @callback
    def _async_handle_unavailable(
        self, service_info: BluetoothServiceInfoBleak
    ) -> None:
        """Handle the device going unavailable."""
        self.logger.info("Device %s is no longer available", service_info.address)
        self._record_poll_availability(
            False,
            RuntimeError(f"Bluetooth device {service_info.address} is unavailable"),
        )
        self.async_update_listeners()

    @callback
    def _async_handle_bluetooth_event(
        self,
        service_info: BluetoothServiceInfoBleak,
        change: BluetoothChange,
    ) -> None:
        """Handle a Bluetooth event."""
        # Update RSSI if device exists
        if self.device:
            self.device.rssi = service_info.advertisement.rssi
            self.device.last_seen = datetime.now()

    async def async_write_setting(self, key: str, value: SettingValue) -> bool:
        """Write a semantic setting and schedule authoritative device readback."""
        if not self.device:
            self.logger.error("Cannot write setting: no device connected")
            return False
        try:
            result = await self._ble_client.write_setting(self.device, key, value)
            if result.success:
                await self.async_request_refresh()
            return result.success
        except Exception as exc:
            self.logger.error("Error writing setting %s: %s", key, exc)
            return False
