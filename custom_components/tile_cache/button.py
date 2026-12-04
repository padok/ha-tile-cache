"""Clear cache button."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TileCacheConfigEntry
from .const import DOMAIN

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: TileCacheConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([ClearCacheButton(entry)])


class ClearCacheButton(ButtonEntity):
    """Deletes every cached image; the next requests fetch them again."""

    _attr_has_entity_name = True
    _attr_translation_key = "clear_cache"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: TileCacheConfigEntry) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_clear_cache"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name="Tile cache", entry_type=DeviceEntryType.SERVICE
        )

    async def async_press(self) -> None:
        await self._entry.runtime_data.async_clear()
