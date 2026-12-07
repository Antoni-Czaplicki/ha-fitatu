"""Coordinator polling today's Fitatu summary."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import FitatuAuthError, FitatuClient, FitatuError
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


@dataclass
class FitatuRuntimeData:
    """Objects shared by the entry's platforms."""

    client: FitatuClient
    coordinator: FitatuCoordinator


type FitatuConfigEntry = ConfigEntry[FitatuRuntimeData]


@dataclass(frozen=True)
class FitatuDay:
    """Today's summary as returned by the API, plus its parsed date."""

    day: date
    raw: dict[str, Any]


class FitatuCoordinator(DataUpdateCoordinator[FitatuDay]):
    """Fetch today's whole-day summary."""

    config_entry: FitatuConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: FitatuConfigEntry,
        client: FitatuClient,
        scan_interval: timedelta,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=scan_interval,
        )
        self.client = client

    async def _async_update_data(self) -> FitatuDay:
        today = dt_util.now().date()
        try:
            payload = await self.client.async_get_summary(today)
        except FitatuAuthError as err:
            _LOGGER.warning(
                "Fitatu authentication failed (has_refresh_token=%s, jwt_exp=%s): %s",
                self.client.token_metadata()["has_refresh_token"],
                self.client.token_metadata()["jwt_exp"],
                err,
            )
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except FitatuError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        for day in payload["days"]:
            if isinstance(day, dict) and day.get("date") == today.isoformat():
                return FitatuDay(day=today, raw=day)
        raise UpdateFailed(
            translation_domain=DOMAIN,
            translation_key="update_failed",
            translation_placeholders={"error": "today missing from response"},
        )
