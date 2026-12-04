"""Fitatu daily nutrition integration for Home Assistant."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval

from .api import FitatuClient, FitatuTokens
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_HISTORY_DAYS,
    CONF_REFRESH_TOKEN,
    CONF_REGION,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_USER_ID,
    DEFAULT_HISTORY_DAYS,
    DEFAULT_REGION,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_TIMEZONE,
    DOMAIN,
    STATISTICS_IMPORT_INTERVAL_MINUTES,
)
from .coordinator import FitatuConfigEntry, FitatuCoordinator, FitatuRuntimeData
from .statistics import FitatuStatisticsImporter

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: FitatuConfigEntry) -> bool:
    """Set up Fitatu from a config entry."""
    if CONF_USER_ID not in entry.data or CONF_ACCESS_TOKEN not in entry.data:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="invalid_auth"
        )

    @callback
    def _persist_refreshed_tokens(tokens: FitatuTokens) -> None:
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_USER_ID: tokens.user_id,
                CONF_ACCESS_TOKEN: tokens.access_token,
                CONF_REFRESH_TOKEN: tokens.refresh_token,
            },
        )

    client = FitatuClient(
        async_get_clientsession(hass),
        user_id=entry.data[CONF_USER_ID],
        access_token=entry.data[CONF_ACCESS_TOKEN],
        refresh_token=entry.data.get(CONF_REFRESH_TOKEN),
        region=entry.data.get(CONF_REGION, DEFAULT_REGION),
        timezone=hass.config.time_zone or DEFAULT_TIMEZONE,
        on_tokens_updated=_persist_refreshed_tokens,
    )
    scan_minutes = entry.options.get(
        CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES
    )
    coordinator = FitatuCoordinator(
        hass, entry, client, timedelta(minutes=scan_minutes)
    )
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = FitatuRuntimeData(client=client, coordinator=coordinator)

    importer = FitatuStatisticsImporter(
        hass, client, entry.options.get(CONF_HISTORY_DAYS, DEFAULT_HISTORY_DAYS)
    )
    entry.async_on_unload(
        async_track_time_interval(
            hass,
            importer.async_import,
            timedelta(minutes=STATISTICS_IMPORT_INTERVAL_MINUTES),
            name="Fitatu statistics import",
        )
    )
    entry.async_create_background_task(
        hass, importer.async_import(), "fitatu_statistics_initial_import"
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FitatuConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
