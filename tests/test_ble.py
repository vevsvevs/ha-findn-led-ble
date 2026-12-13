"""Tests for Findn LED BLE transport."""

import asyncio
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError

from custom_components.findn_led_ble.ble import (
    CharacteristicMissingError,
    FindnLedBleTransport,
)

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

EXPECTED_WRITE_COUNT = 2
EXPECTED_CONNECT_COUNT = 3


class FakeServices:
    """Fake BLE service collection."""

    def __init__(self, characteristic: BleakGATTCharacteristic | object) -> None:
        """Initialize fake services."""
        self.characteristic = characteristic

    def get_characteristic(self, _uuid: str) -> BleakGATTCharacteristic | object:
        """Return the configured characteristic."""
        return self.characteristic


class FakeClient:
    """Fake BLE client."""

    def __init__(self) -> None:
        """Initialize the fake client."""
        self.is_connected = True
        self.services = FakeServices(object())
        self.clear_cache = AsyncMock()
        self.disconnect = AsyncMock(side_effect=self._disconnect)
        self.write_gatt_char = AsyncMock()

    async def _disconnect(self) -> None:
        """Mark the fake client disconnected."""
        self.is_connected = False


async def test_write_reuses_connected_client() -> None:
    """Test command writes keep and reuse an active BLE connection."""
    client = FakeClient()
    transport = FindnLedBleTransport(BLEDevice("AA:BB:CC:DD:EE:FF", "Findn Test", {}))

    with (
        patch(
            "custom_components.findn_led_ble.ble.close_stale_connections",
            new=AsyncMock(),
        ) as close_stale_connections,
        patch(
            "custom_components.findn_led_ble.ble.establish_connection",
            new=AsyncMock(return_value=client),
        ) as establish_connection,
    ):
        await transport.write(b"first")
        await transport.write(b"second")
        await transport.disconnect()
        close_stale_connections.assert_awaited_once()
        establish_connection.assert_awaited_once()

    assert client.write_gatt_char.await_count == EXPECTED_WRITE_COUNT
    client.disconnect.assert_awaited_once()


async def test_missing_characteristic_clears_cache() -> None:
    """Test stale service cache is cleared when the write characteristic is absent."""
    client = FakeClient()
    client.services = FakeServices(None)
    transport = FindnLedBleTransport(BLEDevice("AA:BB:CC:DD:EE:FF", "Findn Test", {}))

    with (
        patch(
            "custom_components.findn_led_ble.ble.close_stale_connections",
            new=AsyncMock(),
        ),
        patch(
            "custom_components.findn_led_ble.ble.establish_connection",
            new=AsyncMock(return_value=client),
        ),
        pytest.raises(CharacteristicMissingError),
    ):
        await transport.write(b"command")

    client.clear_cache.assert_awaited_once()
    client.disconnect.assert_awaited_once()


async def test_restore_idle_link() -> None:  # noqa: WPS210,WPS213,WPS217
    """Keep the link during idle and retry an unexpected disconnect."""
    client = FakeClient()
    replacement = FakeClient()
    reconnect_attempted = asyncio.Event()
    transport = FindnLedBleTransport(
        BLEDevice("AA:BB:CC:DD:EE:FF", "Findn Test", {}), keep_connection=True
    )
    connect_results = iter((client, BleakError("Device unavailable"), replacement))

    async def connect(*_args: object, **_kwargs: object) -> FakeClient:  # noqa: WPS430
        connected_client = next(connect_results)
        if isinstance(connected_client, BleakError):
            raise connected_client
        if connected_client is replacement:
            reconnect_attempted.set()
        return connected_client

    try:  # noqa: WPS501
        with (
            patch(
                "custom_components.findn_led_ble.ble.close_stale_connections",
                new=AsyncMock(),
            ),
            patch(
                "custom_components.findn_led_ble.ble.establish_connection",
                new=AsyncMock(side_effect=connect),
            ) as establish_connection,
            patch("custom_components.findn_led_ble.ble.DISCONNECT_DELAY", 0),
            patch("custom_components.findn_led_ble.ble.RECONNECT_DELAY", 0),
        ):
            await transport.write(b"before disconnect")
            client.disconnect.assert_not_awaited()

            disconnected = establish_connection.call_args.args[3]
            client.is_connected = False
            disconnected(client)
            await asyncio.wait_for(reconnect_attempted.wait(), timeout=1)

            await transport.write(b"after reconnect")
            replacement.write_gatt_char.assert_awaited_once()
            await transport.disconnect()
            disconnected(replacement)
            await asyncio.sleep(0)
            assert establish_connection.await_count == EXPECTED_CONNECT_COUNT
    finally:
        await transport.disconnect()

    replacement.disconnect.assert_awaited_once()
