"""Fixtures for the Fitatu integration tests."""

from __future__ import annotations

import annotationlib
import base64
import inspect
import json
import re
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

# The test harness autospecs recorder helpers; on Python 3.14 inspect.signature
# evaluates their TYPE_CHECKING-only annotations and raises NameError. Resolve
# annotations as forward references instead (test-only workaround).
_signature = inspect.signature


def _forwardref_signature(obj, *args, **kwargs):
    kwargs.setdefault("annotation_format", annotationlib.Format.FORWARDREF)
    return _signature(obj, *args, **kwargs)


inspect.signature = _forwardref_signature

REGION = "pl-pl"
API_BASE = "https://pl-pl.fitatu.com/api"
USER_ID = "424242"
EMAIL = "user@example.com"

LOGIN_URL = f"{API_BASE}/login"
REFRESH_URL = f"{API_BASE}/token/refresh"
DIET_SETTINGS_URL = f"{API_BASE}/diet-plan/{USER_ID}/settings"
USER_SETTINGS_URL = re.compile(
    rf"^https://pl-pl\.fitatu\.com/api/users/{USER_ID}/settings(\?.*)?$"
)
DAY_SETTINGS_URL = re.compile(
    rf"^https://pl-pl\.fitatu\.com/api/users/{USER_ID}/settings/\d{{4}}-\d{{2}}-\d{{2}}$"
)
PLANNER_DAY_URL = re.compile(
    rf"^https://pl-pl\.fitatu\.com/api/diet-and-activity-plan/{USER_ID}/day/(\d{{4}}-\d{{2}}-\d{{2}})$"
)
WATER_DAY_URL = re.compile(
    rf"^https://pl-pl\.fitatu\.com/api/water/{USER_ID}/(\d{{4}}-\d{{2}}-\d{{2}})$"
)


def make_jwt(payload: dict[str, Any]) -> str:
    """Create an unsigned JWT carrying ``payload`` for tests."""
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
    body = (
        base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    )
    return f"{header}.{body}.signature"


ACCESS_TOKEN = make_jwt({"user_id": USER_ID})
REFRESH_TOKEN = "refresh-token-1"

DEFAULT_ENTRY_DATA = {
    "email": EMAIL,
    "region": REGION,
    "user_id": USER_ID,
    "access_token": ACCESS_TOKEN,
    "refresh_token": REFRESH_TOKEN,
}


def make_planner_payload(calories: float) -> dict[str, Any]:
    """Build a raw Fitatu planner day payload matching the test totals."""
    breakfast_kcal = 300.0
    return {
        "dietPlan": {
            "breakfast": {
                "items": [
                    {
                        "planDayDietItemId": "item-1",
                        "name": "Owsianka",
                        "energy": breakfast_kcal,
                        "protein": 20.0,
                        "fat": 10.0,
                        "carbohydrate": 40.0,
                    },
                    {
                        "planDayDietItemId": "deleted-item",
                        "name": "Ignored deleted",
                        "deletedAt": "2026-11-16 08:00:00",
                        "energy": 999.0,
                        "protein": 50.0,
                        "fat": 50.0,
                        "carbohydrate": 50.0,
                    },
                ]
            },
            "dinner": {
                "items": [
                    {
                        "planDayDietItemId": "item-2",
                        "name": "Lasagne",
                        "energy": calories - breakfast_kcal,
                        "protein": 60.0,
                        "fat": 40.0,
                        "carbohydrate": 110.0,
                    },
                    {
                        "planDayDietItemId": "hidden-item",
                        "name": "Ignored hidden",
                        "visible": False,
                        "energy": 500.0,
                        "protein": 20.0,
                        "fat": 20.0,
                        "carbohydrate": 20.0,
                    },
                ]
            },
        }
    }


DIET_SETTINGS_PAYLOAD = {
    "energy": 2000.0,
    "proteinWeight": 120.0,
    "proteinPercentage": 25,
    "fatPercentage": 30,
    "carbohydratePercentage": 45,
}

DAY_DATA = {
    "2026-11-14": (1800.0, 1500.0),
    "2026-11-15": (1600.0, None),
    "2026-11-16": (1520.0, 750.0),
}


def sequence_side_effect(*responses: AiohttpClientMockResponse):
    """Return an aioclient_mock side_effect yielding responses in sequence."""
    iterator = iter(responses)
    last = responses[-1]

    async def _side_effect(method, url, data):
        return next(iterator, last)

    return _side_effect


def mock_fitatu_days(
    aioclient_mock,
    days: dict[str, tuple[float, float | None]] | None = None,
    *,
    diet_settings: dict[str, Any] | None = None,
) -> None:
    """Register mock Fitatu API endpoints for the supplied day map."""
    selected = days if days is not None else DAY_DATA
    aioclient_mock.get(
        DIET_SETTINGS_URL,
        json=DIET_SETTINGS_PAYLOAD if diet_settings is None else diet_settings,
    )
    aioclient_mock.get(USER_SETTINGS_URL, json={})
    aioclient_mock.get(DAY_SETTINGS_URL, json={})
    for iso, (calories, water_ml) in selected.items():
        aioclient_mock.get(
            f"{API_BASE}/diet-and-activity-plan/{USER_ID}/day/{iso}",
            json=make_planner_payload(calories),
        )
        water_body = (
            {"water": {"waterConsumption": water_ml}}
            if water_ml is not None
            else {"water": {}}
        )
        aioclient_mock.get(f"{API_BASE}/water/{USER_ID}/{iso}", json=water_body)
    # Fallback for earlier days inside the default 14-day statistics backfill window.
    aioclient_mock.get(PLANNER_DAY_URL, json={"dietPlan": {}})
    aioclient_mock.get(WATER_DAY_URL, json={"water": {}})


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    recorder_mock, enable_custom_integrations: None
) -> None:
    """Start the recorder (a dependency of fitatu) before hass, and load custom_components/."""


@pytest.fixture
async def warsaw(hass: HomeAssistant, freezer) -> None:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    freezer.move_to("2026-11-16T09:00:00+00:00")
