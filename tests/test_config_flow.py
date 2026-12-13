"""Tests for the Findn LED BLE config flow."""

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, Mock, patch

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from homeassistant import config_entries
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.findn_led_ble.ble import FindnLedBleTransport
from custom_components.findn_led_ble.const import CONF_KEEP_CONNECTION, DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

TEST_ADDRESS = "AA:BB:CC:DD:EE:FF"
TEST_NAME = "GATT--DEMO"
FLOW_SOURCE = "source"
RESULT_TYPE = "type"
ADVERTISEMENT_TIME = float("0")


def _service_info(name: str = TEST_NAME) -> BluetoothServiceInfoBleak:
    """Create Bluetooth service info for config-flow tests."""
    device = BLEDevice(TEST_ADDRESS, name, {})
    advertisement = AdvertisementData(name, {}, {}, [], None, -60, ())
    return BluetoothServiceInfoBleak.from_device_and_advertisement_data(
        device,
        advertisement,
        "local",
        ADVERTISEMENT_TIME,
        connectable=True,
    )


async def test_user_step_shows_discovered_devices(
    hass: object,
    enable_custom_integrations: None,  # noqa: ARG001
) -> None:
    """Test user step form includes discovered Findn devices."""
    with patch(
        "custom_components.findn_led_ble.config_flow.async_discovered_service_info",
        return_value=[_service_info(), _service_info("Other")],
    ):
        flow_result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={FLOW_SOURCE: config_entries.SOURCE_USER},
        )

    assert flow_result[RESULT_TYPE] is FlowResultType.FORM
    assert flow_result["step_id"] == "user"
    assert flow_result["errors"] == {}


async def test_user_step_creates_entry_after_identify(
    hass: object,
    enable_custom_integrations: None,  # noqa: ARG001
) -> None:
    """Test user step creates an entry after validating the BLE device."""
    service_info = _service_info()
    mock_device = AsyncMock()

    with patch(
        "custom_components.findn_led_ble.config_flow.async_discovered_service_info",
        return_value=[service_info],
    ):
        flow_result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={FLOW_SOURCE: config_entries.SOURCE_USER},
        )

    with (
        patch(
            "custom_components.findn_led_ble.config_flow.FindnLedDevice",
            return_value=mock_device,
        ),
        patch(
            "custom_components.findn_led_ble.async_setup_entry",
            return_value=True,
        ) as setup_entry,
    ):
        flow_result = await hass.config_entries.flow.async_configure(
            flow_result["flow_id"],
            {CONF_ADDRESS: TEST_ADDRESS},
        )
        await hass.async_block_till_done()

    assert flow_result[RESULT_TYPE] is FlowResultType.CREATE_ENTRY
    assert flow_result["title"] == TEST_NAME
    assert flow_result["data"] == {CONF_ADDRESS: TEST_ADDRESS}
    mock_device.identify.assert_awaited_once()
    mock_device.stop.assert_awaited_once()
    assert len(setup_entry.mock_calls) == 1


async def test_user_step_shows_identify_error(
    hass: object,
    enable_custom_integrations: None,  # noqa: ARG001
) -> None:
    """Test user step reports validation errors."""
    service_info = _service_info()
    mock_device = AsyncMock()
    mock_device.identify.side_effect = RuntimeError

    with patch(
        "custom_components.findn_led_ble.config_flow.async_discovered_service_info",
        return_value=[service_info],
    ):
        flow_result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={FLOW_SOURCE: config_entries.SOURCE_USER},
        )

    with patch(
        "custom_components.findn_led_ble.config_flow.FindnLedDevice",
        return_value=mock_device,
    ):
        flow_result = await hass.config_entries.flow.async_configure(
            flow_result["flow_id"],
            {CONF_ADDRESS: TEST_ADDRESS},
        )

    assert flow_result[RESULT_TYPE] is FlowResultType.FORM
    assert flow_result["step_id"] == "user"
    assert flow_result["errors"] == {"base": "unknown"}
    mock_device.stop.assert_awaited_once()


async def test_bluetooth_step_for_existing_entry_aborts(
    hass: object,
    enable_custom_integrations: None,  # noqa: ARG001
) -> None:
    """Test bluetooth discovery aborts for configured devices."""
    MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ADDRESS: TEST_ADDRESS},
        unique_id=TEST_ADDRESS,
    ).add_to_hass(hass)

    flow_result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={FLOW_SOURCE: config_entries.SOURCE_BLUETOOTH},
        data=_service_info(),
    )

    assert flow_result[RESULT_TYPE] is FlowResultType.ABORT
    assert flow_result["reason"] == "already_configured"


async def test_connection_option_reloads_integration(  # noqa: WPS210
    hass: HomeAssistant,
    enable_custom_integrations: None,  # noqa: ARG001
) -> None:
    """Apply the saved setting to an already configured device."""
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ADDRESS: TEST_ADDRESS})
    entry.add_to_hass(hass)
    device = _service_info().device
    idle_transport = Mock(spec=FindnLedBleTransport(device), address=TEST_ADDRESS)
    idle_transport.name = TEST_NAME
    persistent_transport = Mock(spec=FindnLedBleTransport(device), address=TEST_ADDRESS)
    persistent_transport.name = TEST_NAME
    with (
        patch(
            "custom_components.findn_led_ble.bluetooth.async_ble_device_from_address",
            return_value=device,
        ),
        patch(
            "custom_components.findn_led_ble.FindnLedBleTransport",
            side_effect=(idle_transport, persistent_transport),
        ) as transport,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        form = await hass.config_entries.options.async_init(entry.entry_id)
        assert form["data_schema"]({}) == {CONF_KEEP_CONNECTION: False}
        flow_result = await hass.config_entries.options.async_configure(
            form["flow_id"], {CONF_KEEP_CONNECTION: True}
        )
        await hass.async_block_till_done()
        transport.assert_called_with(device, keep_connection=True)

    assert flow_result[RESULT_TYPE] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_KEEP_CONNECTION] is True
    idle_transport.ensure_connected.assert_awaited_once()
    idle_transport.disconnect.assert_awaited_once()
    persistent_transport.start_reconnecting.assert_called_once()
    assert await hass.config_entries.async_unload(entry.entry_id)
    persistent_transport.disconnect.assert_awaited_once()
