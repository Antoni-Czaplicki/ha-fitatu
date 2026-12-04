"""Config flow for Fitatu."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import dt as dt_util

from .api import (
    FitatuAuthError,
    FitatuClient,
    FitatuConnectionError,
    FitatuError,
    FitatuTokens,
)
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_EMAIL,
    CONF_HISTORY_DAYS,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    CONF_REGION,
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_USER_ID,
    COUNTRY_TO_REGION,
    DEFAULT_HISTORY_DAYS,
    DEFAULT_REGION,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_TIMEZONE,
    DOMAIN,
    FITATU_REGIONS,
    MAX_HISTORY_DAYS,
    MAX_SCAN_INTERVAL_MINUTES,
    MIN_SCAN_INTERVAL_MINUTES,
)
from .coordinator import FitatuConfigEntry

_LOGGER = logging.getLogger(__name__)

EMAIL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL))
PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
REGION_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=list(FITATU_REGIONS),
        mode=SelectSelectorMode.DROPDOWN,
        translation_key="region",
    )
)


def _default_region_for_hass(hass: HomeAssistant) -> str:
    country = (hass.config.country or "").upper()
    return COUNTRY_TO_REGION.get(country, DEFAULT_REGION)


async def _async_authenticate(
    hass: HomeAssistant, email: str, password: str, region: str
) -> tuple[FitatuTokens | None, str | None]:
    """Log in to Fitatu and verify diary access; return (tokens, error_key)."""
    session = async_get_clientsession(hass)
    timezone = hass.config.time_zone or DEFAULT_TIMEZONE
    try:
        tokens = await FitatuClient.async_login(
            session, email, password, region=region, timezone=timezone
        )
        client = FitatuClient(
            session,
            user_id=tokens.user_id,
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
            region=region,
            timezone=timezone,
        )
        await client.async_get_summary(dt_util.now().date(), include_targets=False)
    except FitatuAuthError:
        return None, "invalid_auth"
    except FitatuConnectionError:
        return None, "cannot_connect"
    except FitatuError as err:
        _LOGGER.warning("Fitatu login check failed: %s", err)
        return None, "service_error"
    return client.tokens, None


class FitatuConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Fitatu."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]
            region = user_input[CONF_REGION]
            tokens, error = await _async_authenticate(
                self.hass, email, password, region
            )
            if error is None and tokens is not None:
                await self.async_set_unique_id(tokens.user_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=email,
                    data={
                        CONF_EMAIL: email,
                        CONF_REGION: region,
                        CONF_USER_ID: tokens.user_id,
                        CONF_ACCESS_TOKEN: tokens.access_token,
                        CONF_REFRESH_TOKEN: tokens.refresh_token,
                    },
                )
            errors["base"] = error or "service_error"

        suggested = (
            {
                CONF_EMAIL: user_input[CONF_EMAIL],
                CONF_REGION: user_input[CONF_REGION],
            }
            if user_input is not None
            else {CONF_REGION: _default_region_for_hass(self.hass)}
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_EMAIL): EMAIL_SELECTOR,
                        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
                        vol.Required(CONF_REGION): REGION_SELECTOR,
                    }
                ),
                suggested,
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        is_legacy = CONF_USER_ID not in entry.data
        default_region = entry.data.get(CONF_REGION) or _default_region_for_hass(
            self.hass
        )
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]
            region = user_input.get(CONF_REGION, default_region)
            tokens, error = await _async_authenticate(
                self.hass, email, password, region
            )
            if error is None and tokens is not None:
                await self.async_set_unique_id(tokens.user_id)
                if not is_legacy:
                    self._abort_if_unique_id_mismatch(reason="wrong_account")
                new_data = {
                    CONF_EMAIL: email,
                    CONF_REGION: region,
                    CONF_USER_ID: tokens.user_id,
                    CONF_ACCESS_TOKEN: tokens.access_token,
                    CONF_REFRESH_TOKEN: tokens.refresh_token,
                }
                if is_legacy:
                    self.hass.config_entries.async_update_entry(
                        entry, unique_id=tokens.user_id
                    )
                return self.async_update_reload_and_abort(
                    entry,
                    title=email,
                    data=new_data,
                )
            errors["base"] = error or "service_error"

        suggested: dict[str, Any] = {
            CONF_EMAIL: (
                user_input[CONF_EMAIL]
                if user_input is not None
                else entry.data.get(CONF_EMAIL, "")
            )
        }
        schema_fields: dict[Any, Any] = {
            vol.Required(CONF_EMAIL): EMAIL_SELECTOR,
            vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
        }
        if is_legacy:
            schema_fields[vol.Required(CONF_REGION)] = REGION_SELECTOR
            suggested[CONF_REGION] = (
                user_input.get(CONF_REGION, default_region)
                if user_input is not None
                else default_region
            )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(schema_fields),
                suggested,
            ),
            description_placeholders={"email": entry.data.get(CONF_EMAIL) or "Fitatu"},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: FitatuConfigEntry) -> FitatuOptionsFlow:
        return FitatuOptionsFlow()


class FitatuOptionsFlow(OptionsFlowWithReload):
    """Polling interval and statistics backfill window."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_SCAN_INTERVAL_MINUTES: int(
                        user_input[CONF_SCAN_INTERVAL_MINUTES]
                    ),
                    CONF_HISTORY_DAYS: int(user_input[CONF_HISTORY_DAYS]),
                }
            )
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_SCAN_INTERVAL_MINUTES): NumberSelector(
                            NumberSelectorConfig(
                                min=MIN_SCAN_INTERVAL_MINUTES,
                                max=MAX_SCAN_INTERVAL_MINUTES,
                                step=1,
                                unit_of_measurement="min",
                                mode=NumberSelectorMode.BOX,
                            )
                        ),
                        vol.Required(CONF_HISTORY_DAYS): NumberSelector(
                            NumberSelectorConfig(
                                min=1,
                                max=MAX_HISTORY_DAYS,
                                step=1,
                                unit_of_measurement="d",
                                mode=NumberSelectorMode.BOX,
                            )
                        ),
                    }
                ),
                {
                    CONF_SCAN_INTERVAL_MINUTES: options.get(
                        CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES
                    ),
                    CONF_HISTORY_DAYS: options.get(
                        CONF_HISTORY_DAYS, DEFAULT_HISTORY_DAYS
                    ),
                },
            ),
        )
