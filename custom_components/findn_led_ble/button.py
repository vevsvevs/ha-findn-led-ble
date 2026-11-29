"""Effect direction button for Findn LED BLE."""

from typing import TYPE_CHECKING, override

from homeassistant.components.button import ButtonEntity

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
    """Add the effect direction button."""
    async_add_entities([FindnLedReverseDirection(entry, entry.runtime_data.device)])


class FindnLedReverseDirection(FindnLedEntity, ButtonEntity):
    """Reverse the current effect."""

    _attr_translation_key = "reverse_effect_direction"
    _attr_icon = "mdi:swap-horizontal"

    def __init__(self, entry: FindnLedConfigEntry, device: FindnLedDevice) -> None:
        """Initialize the direction button."""
        super().__init__(entry, device)
        self._attr_unique_id = f"{device.address}_reverse_effect_direction"

    @override
    async def async_press(self) -> None:
        """Switch between forward and backward."""
        await self.device.reverse_effect_direction()
