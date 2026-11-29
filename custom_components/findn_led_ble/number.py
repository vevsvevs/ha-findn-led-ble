"""Effect speed slider for Findn LED BLE."""

from typing import TYPE_CHECKING, override

from homeassistant.components.number import NumberEntity, NumberMode

from custom_components.findn_led_ble.const import EFFECT_SPEED_MAX, EFFECT_SPEED_MIN
from custom_components.findn_led_ble.entity import FindnLedEntity

if TYPE_CHECKING:
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from custom_components.findn_led_ble.data import FindnLedConfigEntry
    from custom_components.findn_led_ble.device import FindnLedDevice


async def async_setup_entry(
    _: object,
    entry: FindnLedConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the effect speed slider."""
    async_add_entities([FindnLedEffectSpeed(entry, entry.runtime_data.device)])


class FindnLedEffectSpeed(FindnLedEntity, NumberEntity):
    """Control the speed of Findn LED effects."""

    _attr_translation_key = "effect_speed"
    _attr_icon = "mdi:speedometer"
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = EFFECT_SPEED_MIN
    _attr_native_max_value = EFFECT_SPEED_MAX
    _attr_native_step = 1

    def __init__(self, entry: FindnLedConfigEntry, device: FindnLedDevice) -> None:
        """Initialize the slider."""
        super().__init__(entry, device)
        self._attr_unique_id = f"{device.address}_effect_speed"

    @property
    @override
    def native_value(self) -> float:
        """Return the speed last set from Home Assistant."""
        return self.device.state.speed

    @override
    async def async_added_to_hass(self) -> None:
        """Subscribe to speed updates from the device and actions."""
        await super().async_added_to_hass()
        self.async_on_remove(self.device.subscribe(self.async_write_ha_state))

    @override
    async def async_set_native_value(self, value: float) -> None:  # noqa: WPS110
        """Set the effect speed."""
        await self.device.set_effect_speed(round(value))
