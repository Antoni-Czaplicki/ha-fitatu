"""Sensors for today's Fitatu summary."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy, UnitOfMass, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import FitatuConfigEntry, FitatuCoordinator, FitatuDay

PARALLEL_UPDATES = 0

KCAL = UnitOfEnergy.KILO_CALORIE
GRAMS = UnitOfMass.GRAMS


def _value(section: str, key: str) -> Callable[[dict[str, Any]], float | None]:
    def value(day: dict[str, Any]) -> float | None:
        part = day.get(section)
        if not isinstance(part, dict):
            return None
        raw = part.get(key)
        return None if raw is None else round(float(raw), 1)

    return value


def _remaining_calories(day: dict[str, Any]) -> float | None:
    target = _value("targets", "calories")(day)
    logged = _value("totals", "calories")(day)
    if target is None or logged is None:
        return None
    return round(target - logged, 1)


def _water(day: dict[str, Any]) -> float | None:
    raw = day.get("water_ml")
    return None if raw is None else float(raw)


@dataclass(frozen=True, kw_only=True)
class FitatuSensorDescription(SensorEntityDescription):
    """Describe a Fitatu sensor."""

    value_fn: Callable[[dict[str, Any]], float | int | None]
    # Daily totals: TOTAL with last_reset at local midnight of the summary day.
    daily_total: bool = False


def _daily(key: str, section: str, nutrient: str, unit: str) -> FitatuSensorDescription:
    return FitatuSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=unit,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=0,
        daily_total=True,
        value_fn=_value(section, nutrient),
    )


def _target(key: str, nutrient: str, unit: str) -> FitatuSensorDescription:
    return FitatuSensorDescription(
        key=key,
        translation_key=key,
        native_unit_of_measurement=unit,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=_value("targets", nutrient),
    )


SENSORS: tuple[FitatuSensorDescription, ...] = (
    _daily("calories_logged", "totals", "calories", KCAL),
    _daily("protein_logged", "totals", "protein_g", GRAMS),
    _daily("fat_logged", "totals", "fat_g", GRAMS),
    _daily("carbs_logged", "totals", "carbs_g", GRAMS),
    _target("calories_target", "calories", KCAL),
    _target("protein_target", "protein_g", GRAMS),
    _target("fat_target", "fat_g", GRAMS),
    _target("carbs_target", "carbs_g", GRAMS),
    FitatuSensorDescription(
        key="calories_remaining",
        translation_key="calories_remaining",
        native_unit_of_measurement=KCAL,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=_remaining_calories,
    ),
    FitatuSensorDescription(
        key="water",
        translation_key="water",
        native_unit_of_measurement=UnitOfVolume.MILLILITERS,
        device_class=SensorDeviceClass.VOLUME,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=0,
        daily_total=True,
        value_fn=_water,
    ),
)

MEALS_DESCRIPTION = SensorEntityDescription(key="meals", translation_key="meals")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FitatuConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Fitatu sensors."""
    coordinator = entry.runtime_data.coordinator
    entities: list[SensorEntity] = [
        FitatuSensor(coordinator, description) for description in SENSORS
    ]
    entities.append(FitatuMealsSensor(coordinator, MEALS_DESCRIPTION))
    async_add_entities(entities)


class FitatuEntity(CoordinatorEntity[FitatuCoordinator]):
    """Common device and naming for Fitatu entities."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: FitatuCoordinator, description: SensorEntityDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            entry_type=DeviceEntryType.SERVICE,
            name="Fitatu",
            manufacturer="Fitatu",
            model=None,
            configuration_url="https://www.fitatu.com",
        )


class FitatuSensor(FitatuEntity, SensorEntity):
    """A number from today's summary."""

    entity_description: FitatuSensorDescription

    @property
    def native_value(self) -> float | int | None:
        return self.entity_description.value_fn(self.coordinator.data.raw)

    @property
    def last_reset(self) -> datetime | None:
        if not self.entity_description.daily_total:
            return None
        day: FitatuDay = self.coordinator.data
        return dt_util.start_of_local_day(day.day)


class FitatuMealsSensor(FitatuEntity, SensorEntity):
    """Number of items logged today; the meals are an (unrecorded) attribute."""

    _unrecorded_attributes = frozenset({"meals", "date"})

    @property
    def native_value(self) -> int:
        return int(self.coordinator.data.raw.get("item_count") or 0)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        day = self.coordinator.data
        meals = [
            {
                "bucket": meal.get("bucket"),
                "name": meal.get("name"),
                "calories": meal.get("calories"),
                "protein_g": meal.get("protein_g"),
                "fat_g": meal.get("fat_g"),
                "carbs_g": meal.get("carbs_g"),
            }
            for meal in day.raw.get("meals") or []
            if isinstance(meal, dict)
        ]
        return {"date": day.day.isoformat(), "meals": meals}
