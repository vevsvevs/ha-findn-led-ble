"""Exercise the Findn effect controls through Home Assistant."""

from typing import TYPE_CHECKING
from unittest.mock import Mock, patch

import pytest
from bleak.backends.device import BLEDevice
from homeassistant.const import ATTR_ENTITY_ID, CONF_ADDRESS
from homeassistant.helpers import entity_registry, translation
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.findn_led_ble.const import DOMAIN, EFFECT_SPEED_MAX
from custom_components.findn_led_ble.device import FindnLedDevice, FindnLedTransport
from custom_components.findn_led_ble.device_protocol import EFFECTS_LIST

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from homeassistant.core import HomeAssistant

ADDRESS = "AA:BB:CC:DD:EE:FF"
NAME = "Findn Test"


@pytest.fixture
async def transport(
    hass: HomeAssistant,
    enable_custom_integrations: None,  # noqa: ARG001
) -> AsyncIterator[Mock]:
    """Load the integration against a mocked BLE transport."""
    fake = Mock(spec=FindnLedTransport, address=ADDRESS)
    fake.name = NAME
    ble_device = BLEDevice(ADDRESS, NAME, {})
    device = FindnLedDevice(ble_device, transport=fake)
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ADDRESS: ADDRESS})
    entry.add_to_hass(hass)
    with (
        patch("custom_components.findn_led_ble.FindnLedDevice", return_value=device),
        patch(
            "custom_components.findn_led_ble.bluetooth.async_ble_device_from_address",
            return_value=ble_device,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    yield fake

    assert await hass.config_entries.async_unload(entry.entry_id)
    fake.disconnect.assert_awaited_once()


def _entity_id(hass: HomeAssistant, domain: str, unique_id: str) -> str:
    """Return the ID created by the integration."""
    entity_id = entity_registry.async_get(hass).async_get_entity_id(
        domain, DOMAIN, unique_id
    )
    assert entity_id is not None
    return entity_id


async def test_start_effect_from_off(hass: HomeAssistant, transport: Mock) -> None:
    """Start the effect with direction and speed using a single action."""
    light_id = _entity_id(hass, "light", ADDRESS)
    slider_id = _entity_id(hass, "number", f"{ADDRESS}_effect_speed")
    assert hass.states.get(light_id).state == "off"

    await hass.services.async_call(
        DOMAIN,
        "set_effect",
        {
            ATTR_ENTITY_ID: light_id,
            "effect": EFFECTS_LIST[0],
            "direction": "backward",
            "speed": EFFECT_SPEED_MAX,
        },
        blocking=True,
    )

    transport.write.assert_awaited_once_with(
        [
            bytes.fromhex("BC 01 01 01 55"),
            bytes.fromhex("BC 06 02 00 01 55"),
            bytes.fromhex("BC 07 01 00 55"),
            bytes.fromhex("BC 08 01 64 55"),
        ]
    )
    assert float(hass.states.get(slider_id).state) == EFFECT_SPEED_MAX


async def test_change_running_effect(hass: HomeAssistant, transport: Mock) -> None:
    """Adjust speed and reverse direction without sending the scene command again."""
    light_id = _entity_id(hass, "light", ADDRESS)
    slider_id = _entity_id(hass, "number", f"{ADDRESS}_effect_speed")
    button_id = _entity_id(hass, "button", f"{ADDRESS}_reverse_effect_direction")
    await hass.services.async_call(
        DOMAIN,
        "set_effect",
        {ATTR_ENTITY_ID: light_id, "effect": EFFECTS_LIST[0], "direction": "backward"},
        blocking=True,
    )

    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: slider_id, "value": 1}, blocking=True
    )
    await hass.services.async_call(
        "button", "press", {ATTR_ENTITY_ID: button_id}, blocking=True
    )

    assert [write.args[0] for write in transport.write.await_args_list] == [
        [
            bytes.fromhex("BC 01 01 01 55"),
            bytes.fromhex("BC 06 02 00 01 55"),
            bytes.fromhex("BC 07 01 00 55"),
        ],
        bytes.fromhex("BC 08 01 01 55"),
        bytes.fromhex("BC 07 01 01 55"),
    ]
    assert float(hass.states.get(slider_id).state) == 1
    assert hass.states.get(light_id).attributes["effect"] == EFFECTS_LIST[0]


@pytest.mark.usefixtures("transport")
async def test_russian_effect_labels(hass: HomeAssistant) -> None:
    """Load device and effect labels from the Russian translation."""
    translations = await translation.async_get_translations(
        hass, "ru", "entity", {DOMAIN}
    )
    prefix = f"component.{DOMAIN}.entity"

    assert translations[f"{prefix}.number.effect_speed.name"] == "Скорость эффекта"
    assert translations[f"{prefix}.button.reverse_effect_direction.name"] == (
        "Сменить направление эффекта"
    )
    assert translations[
        f"{prefix}.light.strip.state_attributes.effect.state.Symphony"
    ] == ("Симфония")
