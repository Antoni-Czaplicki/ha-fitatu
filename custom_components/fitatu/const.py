"""Constants for the Fitatu integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "fitatu"

# Config entry data keys (password is never persisted).
CONF_EMAIL: Final = "email"
CONF_PASSWORD: Final = "password"
CONF_REGION: Final = "region"
CONF_USER_ID: Final = "user_id"
CONF_ACCESS_TOKEN: Final = "access_token"
CONF_REFRESH_TOKEN: Final = "refresh_token"

# Config entry option keys.
CONF_SCAN_INTERVAL_MINUTES: Final = "scan_interval_minutes"
CONF_HISTORY_DAYS: Final = "history_days"

DEFAULT_REGION: Final = "pl-pl"
DEFAULT_TIMEZONE: Final = "Europe/Warsaw"
DEFAULT_SCAN_INTERVAL_MINUTES: Final = 10
MIN_SCAN_INTERVAL_MINUTES: Final = 2
MAX_SCAN_INTERVAL_MINUTES: Final = 180
DEFAULT_HISTORY_DAYS: Final = 14
MAX_HISTORY_DAYS: Final = 31

# How often the per-day statistics for the backfill window are rewritten.
STATISTICS_IMPORT_INTERVAL_MINUTES: Final = 60

# Fitatu regional API hosts: https://{region}.fitatu.com/api
FITATU_REGIONS: Final[tuple[str, ...]] = (
    "pl-pl",
    "en-gb",
    "en-us",
    "de-de",
    "es-es",
    "fr-fr",
    "it-it",
    "nl-nl",
    "pt-pt",
    "cs-cz",
)

COUNTRY_TO_REGION: Final[dict[str, str]] = {
    "PL": "pl-pl",
    "GB": "en-gb",
    "IE": "en-gb",
    "US": "en-us",
    "CA": "en-us",
    "DE": "de-de",
    "AT": "de-de",
    "CH": "de-de",
    "ES": "es-es",
    "FR": "fr-fr",
    "IT": "it-it",
    "NL": "nl-nl",
    "BE": "nl-nl",
    "PT": "pt-pt",
    "CZ": "cs-cz",
}

# Fitatu web/mobile API client identifiers.
FITATU_API_KEY: Final = "FITATU-MOBILE-APP"
FITATU_API_SECRET: Final = "PYRXtfs88UDJMuCCrNpLV"
FITATU_APP_UUID: Final = "64c2d1b0-c8ad-11e8-8956-0242ac120008"
FITATU_APP_OS: Final = "WEB"
FITATU_APP_VERSION: Final = "4.13.1"
FITATU_USER_AGENT: Final = "Mozilla/5.0"

FITATU_BUCKETS: Final[tuple[str, ...]] = (
    "breakfast",
    "second_breakfast",
    "lunch",
    "dinner",
    "snack",
    "supper",
)
NUTRIENTS: Final[tuple[str, ...]] = ("calories", "protein_g", "fat_g", "carbs_g")
