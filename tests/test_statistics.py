"""Statistics row building (pure) and an end-to-end import into the recorder."""

from __future__ import annotations

from datetime import UTC, datetime

from homeassistant.components.recorder.statistics import (
    statistics_during_period,
    valid_statistic_id,
)
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.fitatu.const import DOMAIN
from custom_components.fitatu.statistics import (
    STATISTICS,
    FitatuStatisticsImporter,
    build_statistic_rows,
)

from .conftest import (
    DAY_DATA,
    DEFAULT_ENTRY_DATA,
    USER_ID,
    mock_fitatu_days,
)


def _stat(key: str):
    return next(s for s in STATISTICS if s.key == key)


SUMMARY_DAYS = [
    {
        "date": "2026-11-14",
        "totals": {"calories": 1800.0, "protein_g": 80.0, "fat_g": 50.0, "carbs_g": 150.0},
        "water_ml": 1500.0,
    },
    {
        "date": "2026-11-15",
        "totals": {"calories": 1600.0, "protein_g": 80.0, "fat_g": 50.0, "carbs_g": 150.0},
        "water_ml": None,
    },
    {
        "date": "2026-11-16",
        "totals": {"calories": 1520.0, "protein_g": 80.0, "fat_g": 50.0, "carbs_g": 150.0},
        "water_ml": 750.0,
    },
]


async def test_rows_are_local_midnight_with_running_sum(
    hass: HomeAssistant, warsaw
) -> None:
    rows = build_statistic_rows(SUMMARY_DAYS, _stat("calories_logged"), 100.0)
    # Europe/Warsaw is UTC+1 in November: local midnight is 23:00 UTC the day before.
    assert [row["start"] for row in rows] == [
        datetime(2026, 11, 13, 23, tzinfo=UTC),
        datetime(2026, 11, 14, 23, tzinfo=UTC),
        datetime(2026, 11, 15, 23, tzinfo=UTC),
    ]
    assert [row["state"] for row in rows] == [1800.0, 1600.0, 1520.0]
    assert [row["sum"] for row in rows] == [1900.0, 3500.0, 5020.0]


async def test_unknown_values_count_as_zero(hass: HomeAssistant, warsaw) -> None:
    rows = build_statistic_rows(SUMMARY_DAYS, _stat("water"), 0.0)
    assert [row["state"] for row in rows] == [1500.0, 0.0, 750.0]
    assert rows[-1]["sum"] == 2250.0


def test_statistic_ids_and_metadata_are_valid() -> None:
    for statistic in STATISTICS:
        meta = statistic.metadata()
        assert valid_statistic_id(meta["statistic_id"])
        assert meta["source"] == DOMAIN
        assert meta["has_sum"] is True
        assert "mean_type" in meta and "unit_class" in meta


async def test_import_writes_daily_change_and_skips_targets(
    recorder_mock, hass: HomeAssistant, warsaw, aioclient_mock
) -> None:
    mock_fitatu_days(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USER_ID,
        data=DEFAULT_ENTRY_DATA,
        options={"history_days": 3},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)

    stats = await recorder_mock.async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2026, 11, 13, 23, tzinfo=UTC),
        datetime(2026, 11, 16, 23, tzinfo=UTC),
        {"fitatu:calories_logged"},
        "day",
        None,
        {"change", "state", "sum"},
    )
    rows = stats["fitatu:calories_logged"]
    assert [row["change"] for row in rows] == [1800.0, 1600.0, 1520.0]

    # A late edit to yesterday is picked up by the next import, sums stay continuous,
    # and the backfill avoids fetching unneeded settings endpoints.
    edited = {**DAY_DATA, "2026-11-15": (2100.0, None)}
    aioclient_mock.clear_requests()
    mock_fitatu_days(aioclient_mock, edited)
    await FitatuStatisticsImporter(hass, entry.runtime_data.client, 3).async_import()
    await async_wait_recording_done(hass)

    called_urls = [str(call[1]) for call in aioclient_mock.mock_calls]
    assert not any("/settings" in url for url in called_urls)

    stats = await recorder_mock.async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2026, 11, 13, 23, tzinfo=UTC),
        datetime(2026, 11, 16, 23, tzinfo=UTC),
        {"fitatu:calories_logged"},
        "day",
        None,
        {"change", "sum"},
    )
    assert [row["change"] for row in stats["fitatu:calories_logged"]] == [
        1800.0,
        2100.0,
        1520.0,
    ]
    assert stats["fitatu:calories_logged"][-1]["sum"] == 5420.0
