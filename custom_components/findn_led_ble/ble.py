"""BLE transport for Findn LED devices."""

import asyncio
import logging
from contextlib import suppress
from typing import TYPE_CHECKING

from bleak.exc import BleakDBusError, BleakError
from bleak_retry_connector import BLEAK_RETRY_EXCEPTIONS as BLEAK_EXCEPTIONS
from bleak_retry_connector import (
    BleakClientWithServiceCache,
    BleakNotFoundError,
    close_stale_connections,
    establish_connection,
    retry_bluetooth_connection_error,
)

from custom_components.findn_led_ble.const import WRITE_CHARACTERISTIC_UUID

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.device import BLEDevice
    from bleak.backends.scanner import AdvertisementData
    from bleak.backends.service import BleakGATTServiceCollection

BLEAK_BACKOFF_TIME = 0.25
COMMAND_SETTLE_DELAY = 0.1
DISCONNECT_DELAY = 120
RECONNECT_DELAY = 10

logger = logging.getLogger(__name__)


class CharacteristicMissingError(Exception):
    """Raised when a characteristic is missing."""


RECONNECT_ERRORS = (*BLEAK_EXCEPTIONS, CharacteristicMissingError)


class FindnLedBleTransport:
    """Manage BLE connection lifecycle and command writes."""

    def __init__(
        self,
        ble_device: BLEDevice,
        advertisement_data: AdvertisementData | None = None,
        *,
        keep_connection: bool = False,
    ) -> None:
        """Initialize the BLE transport."""
        self._ble_device: BLEDevice = ble_device
        self._advertisement_data: AdvertisementData | None = advertisement_data
        self._client: BleakClientWithServiceCache | None = None
        self._connect_lock: asyncio.Lock = asyncio.Lock()
        self._disconnect_timer: asyncio.TimerHandle | None = None
        self._keep_connection = keep_connection
        self._reconnect_task: asyncio.Task[None] | None = None
        self._stopped = False
        self._operation_lock: asyncio.Lock = asyncio.Lock()
        self._write_char: BleakGATTCharacteristic | None = None
        self.loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()

    def update_ble_device(
        self, ble_device: BLEDevice, advertisement_data: AdvertisementData
    ) -> None:
        """Update the BLE device and advertisement data from discovery."""
        self._ble_device = ble_device
        self._advertisement_data = advertisement_data

    @property
    def address(self) -> str:
        """Return the BLE address."""
        return self._ble_device.address

    @property
    def name(self) -> str:
        """Return the BLE device name."""
        return self._ble_device.name or self._ble_device.address

    @property
    def rssi(self) -> int | None:
        """Return the latest RSSI from advertisement data."""
        if self._advertisement_data:
            return self._advertisement_data.rssi
        return None

    async def write(self, commands: list[bytes] | bytes) -> None:
        """Write one or more commands to the BLE device."""
        if not isinstance(commands, list):
            commands = [commands]
        logger.debug(
            "%s: Sending commands %s",
            self.name,
            [command.hex() for command in commands],
        )
        if self._operation_lock.locked():
            logger.debug(
                "%s: Operation already in progress, waiting for it to complete; "
                "RSSI: %s",
                self.name,
                self.rssi,
            )
        async with self._operation_lock:
            await self.ensure_connected()
            try:
                await self._write_locked(commands)
            except BleakNotFoundError:
                logger.exception(
                    "%s: device not found, no longer in range, or poor RSSI: %s",
                    self.name,
                    self.rssi,
                )
                raise
            except CharacteristicMissingError:
                logger.exception(
                    "%s: write characteristic missing; RSSI: %s",
                    self.name,
                    self.rssi,
                )
                raise
            except BLEAK_EXCEPTIONS:
                logger.exception("%s: communication failed", self.name)
                raise

    async def disconnect(self) -> None:
        """Stop background reconnects and disconnect from the BLE device."""
        self._stopped = True
        self._cancel_disconnect_timer()
        if self._reconnect_task:
            self._reconnect_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._reconnect_task
        await self._disconnect_locked()

    def start_reconnecting(self) -> None:
        """Ensure one background task connects when persistent mode is enabled."""
        if (
            self._keep_connection
            and not self._stopped
            and (self._reconnect_task is None or self._reconnect_task.done())
        ):
            self._reconnect_task = self.loop.create_task(self._reconnect())

    async def ensure_connected(self) -> None:
        """Ensure the BLE connection is established."""
        if self._connect_lock.locked():
            logger.debug(
                "%s: Connection already in progress, waiting for it to complete; "
                "RSSI: %s",
                self.name,
                self.rssi,
            )
        if not self._stopped and self._client and self._client.is_connected:
            self._reset_disconnect_timer()
            return
        async with self._connect_lock:
            if self._stopped:
                raise BleakError("BLE transport is stopped")
            if self._client and self._client.is_connected:
                self._reset_disconnect_timer()
                return
            await close_stale_connections(self._ble_device)
            logger.debug("%s: Connecting; RSSI: %s", self.name, self.rssi)
            client = await establish_connection(
                BleakClientWithServiceCache,
                self._ble_device,
                self.name,
                self._disconnected,
                use_services_cache=True,
                ble_device_callback=lambda: self._ble_device,
            )
            logger.debug("%s: Connected; RSSI: %s", self.name, self.rssi)

            if not self._resolve_characteristics(client.services):
                await self._handle_missing_characteristic(client)
                raise CharacteristicMissingError("Write characteristic missing")

            if not client.is_connected:
                self._write_char = None
                raise BleakError("BLE connection lost during setup")
            self._client = client
            self._reset_disconnect_timer()

    async def _reconnect(self) -> None:
        """Reconnect in the background until the connection is ready."""
        while not self._stopped:
            try:
                async with self._operation_lock:
                    await self.ensure_connected()
            except RECONNECT_ERRORS as error:
                logger.debug(
                    "%s: Background BLE connection failed: %s", self.name, error
                )
                await asyncio.sleep(RECONNECT_DELAY)
            else:
                return

    def _cancel_disconnect_timer(self) -> None:
        """Cancel the idle disconnect timer."""
        if self._disconnect_timer:
            self._disconnect_timer.cancel()
            self._disconnect_timer = None

    def _disconnected(self, client: BleakClientWithServiceCache) -> None:
        """Handle BLE disconnection notifications."""
        if client is not self._client:
            return
        self._client = None
        self._write_char = None
        logger.warning(
            "%s: Device unexpectedly disconnected; RSSI: %s",
            self.name,
            self.rssi,
        )
        self._cancel_disconnect_timer()
        self.start_reconnecting()

    def _disconnect(self) -> None:
        """Schedule an idle BLE disconnect task."""
        self._disconnect_timer = None
        asyncio.create_task(self._disconnect_after_timeout())  # noqa: RUF006

    async def _disconnect_locked(self) -> None:
        """Disconnect while holding the connection lock."""
        async with self._connect_lock:
            client = self._client
            self._cancel_disconnect_timer()
            self._client = None
            self._write_char = None
            if client and client.is_connected:
                await client.disconnect()

    async def _disconnect_after_timeout(self) -> None:
        """Disconnect after the idle timeout expires."""
        logger.debug(
            "%s: Disconnecting after timeout of %s",
            self.name,
            DISCONNECT_DELAY,
        )
        await self._disconnect_locked()

    async def _handle_missing_characteristic(
        self, client: BleakClientWithServiceCache
    ) -> None:
        """Clear stale service cache after a missing characteristic."""
        logger.debug("%s: write characteristic missing, clearing cache", self.name)
        await client.clear_cache()
        if client.is_connected:
            await client.disconnect()
        self._write_char = None

    async def _execute_write_locked(self, commands: list[bytes]) -> None:
        """Execute command writes while the operation lock is held."""
        client = self._client
        write_char = self._write_char
        if client is None or not client.is_connected:
            raise BleakError("BLE connection lost before write")
        if not write_char:
            raise CharacteristicMissingError("Write characteristic missing")
        for command in commands:
            await client.write_gatt_char(write_char, command, response=False)
            await asyncio.sleep(COMMAND_SETTLE_DELAY)

    def _reset_disconnect_timer(self) -> None:
        """Reset the idle disconnect timer."""
        if self._keep_connection:
            return
        self._cancel_disconnect_timer()
        self._disconnect_timer = self.loop.call_later(
            DISCONNECT_DELAY, self._disconnect
        )

    def _resolve_characteristics(self, services: BleakGATTServiceCollection) -> bool:
        """Resolve the BLE write characteristic."""
        self._write_char = services.get_characteristic(WRITE_CHARACTERISTIC_UUID)
        return bool(self._write_char)

    @retry_bluetooth_connection_error()
    async def _write_locked(self, commands: list[bytes]) -> None:
        """Write commands with bluetooth retry handling."""
        if self._client is None or not self._client.is_connected:
            await self.ensure_connected()
        try:
            await self._execute_write_locked(commands)
        except BleakError as ex:
            if isinstance(ex, BleakDBusError):
                await asyncio.sleep(BLEAK_BACKOFF_TIME)
            logger.debug(
                "%s: RSSI: %s; Disconnecting due to error: %s",
                self.name,
                self.rssi,
                ex,
            )
            await self._disconnect_locked()
            self.start_reconnecting()
            raise
