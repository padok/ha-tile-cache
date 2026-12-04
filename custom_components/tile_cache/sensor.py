"""Sensors: cache size and request counters of the relay, read from the loaded entry every minute."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfInformation
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TileCacheConfigEntry
from .const import DOMAIN
from .relay import Relay

SCAN_INTERVAL = timedelta(minutes=1)
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class TileCacheSensorDescription(SensorEntityDescription):
    value: Callable[[Relay], float | int]


def _counter(key: str) -> TileCacheSensorDescription:
    return TileCacheSensorDescription(
        key=key,
        translation_key=key,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement="requests",
        value=lambda relay: relay.stats[key],
    )


SENSORS = (
    TileCacheSensorDescription(
        key="cache_size",
        translation_key="cache_size",
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        suggested_display_precision=2,
        value=lambda relay: relay.cache_bytes,
    ),
    TileCacheSensorDescription(
        key="cache_limit",
        translation_key="cache_limit",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        suggested_display_precision=0,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda relay: relay.settings.cap_bytes,
    ),
    _counter("hits"),
    _counter("fetches"),
    _counter("limited"),
    _counter("errors"),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: TileCacheConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities(TileCacheSensor(entry, description) for description in SENSORS)


class TileCacheSensor(SensorEntity):
    """One number of the relay; polled, because counting must not cost anything per tile."""

    _attr_has_entity_name = True
    entity_description: TileCacheSensorDescription

    def __init__(self, entry: TileCacheConfigEntry, description: TileCacheSensorDescription) -> None:
        self.entity_description = description
        self._relay = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Tile cache",
            entry_type=DeviceEntryType.SERVICE,
        )
        self._attr_native_value = description.value(self._relay)

    async def async_update(self) -> None:
        self._attr_native_value = self.entity_description.value(self._relay)
