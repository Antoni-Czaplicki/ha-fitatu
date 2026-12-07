"""Whole-day external statistics for Fitatu.

Meals are often logged or edited after the day is over, so live sensor history
alone cannot be trusted for past days. Every run re-imports one hourly row per
day, at local midnight, for the backfill window. Each row's ``state`` is the
day's total and ``sum`` is a running sum, so a Statistics graph with ``change``
per day shows exact totals.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import logging
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    statistics_during_period,
)
from homeassistant.const import UnitOfEnergy, UnitOfMass, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .api import FitatuAuthError, FitatuClient, FitatuError
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# Look this far back for the running sum that precedes the backfill window.
_BASE_SUM_LOOKBACK = timedelta(days=800)


def _nested(section: str, key: str) -> Callable[[dict[str, Any]], float | None]:
    def value(day: dict[str, Any]) -> float | None:
        part = day.get(section)
        return _number(part.get(key)) if isinstance(part, dict) else None

    return value


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True, kw_only=True)
class FitatuStatistic:
    """One external statistic imported per day."""

    key: str
    name: str
    unit: str
    unit_class: str | None
    value: Callable[[dict[str, Any]], float | None]

    @property
    def statistic_id(self) -> str:
        return f"{DOMAIN}:{self.key}"

    def metadata(self) -> StatisticMetaData:
        return StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=self.name,
            source=DOMAIN,
            statistic_id=self.statistic_id,
            unit_class=self.unit_class,
            unit_of_measurement=self.unit,
        )


# unit_class None keeps kcal and grams unconverted: kcal is food energy, not an
# energy-meter reading, and grams of a macro are not a body/object mass.
STATISTICS: tuple[FitatuStatistic, ...] = (
    FitatuStatistic(
        key="calories_logged",
        name="Fitatu calories logged",
        unit=UnitOfEnergy.KILO_CALORIE,
        unit_class=None,
        value=_nested("totals", "calories"),
    ),
    FitatuStatistic(
        key="protein_logged",
        name="Fitatu protein logged",
        unit=UnitOfMass.GRAMS,
        unit_class=None,
        value=_nested("totals", "protein_g"),
    ),
    FitatuStatistic(
        key="fat_logged",
        name="Fitatu fat logged",
        unit=UnitOfMass.GRAMS,
        unit_class=None,
        value=_nested("totals", "fat_g"),
    ),
    FitatuStatistic(
        key="carbs_logged",
        name="Fitatu carbs logged",
        unit=UnitOfMass.GRAMS,
        unit_class=None,
        value=_nested("totals", "carbs_g"),
    ),
    FitatuStatistic(
        key="water",
        name="Fitatu water",
        unit=UnitOfVolume.MILLILITERS,
        unit_class="volume",
        value=lambda day: _number(day.get("water_ml")),
    ),
)


def day_start_utc(day: date) -> datetime:
    """Local midnight of ``day`` (HA time zone) as an aware UTC datetime."""
    return dt_util.as_utc(dt_util.start_of_local_day(day))


def build_statistic_rows(
    days: Iterable[dict[str, Any]], statistic: FitatuStatistic, base_sum: float
) -> list[StatisticData]:
    """Build one hourly row per day: state = day total, sum = running total.

    Unknown values count as 0 so every day in the window gets a row and the
    running sum stays continuous when the window is rewritten.
    """
    parsed: list[tuple[date, float]] = []
    for day in days:
        try:
            day_date = date.fromisoformat(str(day["date"]))
        except (KeyError, ValueError):
            continue
        parsed.append((day_date, statistic.value(day) or 0.0))
    rows: list[StatisticData] = []
    running = base_sum
    for day_date, value in sorted(parsed, key=lambda item: item[0]):
        running += value
        rows.append(
            StatisticData(start=day_start_utc(day_date), state=value, sum=running)
        )
    return rows


def _base_sum(hass: HomeAssistant, statistic_id: str, before: datetime) -> float:
    """Running sum of the last row before ``before`` (0 when there is none)."""
    stats = statistics_during_period(
        hass,
        before - _BASE_SUM_LOOKBACK,
        before,
        {statistic_id},
        "hour",
        None,
        {"sum"},
    )
    rows = stats.get(statistic_id) or []
    if not rows:
        return 0.0
    return float(rows[-1].get("sum") or 0.0)


class FitatuStatisticsImporter:
    """Re-import per-day statistics for the backfill window."""

    def __init__(
        self, hass: HomeAssistant, client: FitatuClient, history_days: int
    ) -> None:
        self._hass = hass
        self._client = client
        self._history_days = history_days
        self._lock = asyncio.Lock()

    async def async_import(self, _now: datetime | None = None) -> None:
        if self._lock.locked():
            return
        async with self._lock:
            today = dt_util.now().date()
            start = today - timedelta(days=self._history_days - 1)
            try:
                payload = await self._client.async_get_summary(
                    start, today, include_targets=False
                )
            except FitatuAuthError as err:
                # The today coordinator raises ConfigEntryAuthFailed for reauth.
                _LOGGER.warning(
                    "Skipping Fitatu statistics import (auth failed): %s", err
                )
                return
            except FitatuError as err:
                _LOGGER.warning("Fitatu statistics import failed: %s", err)
                return
            window_start = day_start_utc(start)
            recorder = get_instance(self._hass)
            for statistic in STATISTICS:
                base_sum = await recorder.async_add_executor_job(
                    _base_sum, self._hass, statistic.statistic_id, window_start
                )
                rows = build_statistic_rows(payload["days"], statistic, base_sum)
                if rows:
                    async_add_external_statistics(
                        self._hass, statistic.metadata(), rows
                    )
            _LOGGER.debug(
                "Imported Fitatu statistics for %s..%s", start.isoformat(), today
            )
