"""Manual polling without changing the cyclic schedule."""

from homeassistant.components.button import ButtonEntity
from homeassistant.helpers.entity import EntityCategory

from .sensor import meter_device


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([RefreshButton(entry)])


class RefreshButton(ButtonEntity):
    _attr_has_entity_name = True
    _attr_name = "Read now"
    _attr_icon = "mdi:refresh"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry):
        self.coordinator = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}:read_now"
        self._attr_device_info = meter_device(entry)

    async def async_press(self):
        await self.coordinator.async_request_refresh()
