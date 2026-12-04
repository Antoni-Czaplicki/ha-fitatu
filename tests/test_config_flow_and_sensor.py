"""Config flow, reauth, options, diagnostics, and today's sensors."""

from __future__ import annotations

from datetime import datetime

import aiohttp

from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from custom_components.fitatu.const import DOMAIN
from custom_components.fitatu.diagnostics import async_get_config_entry_diagnostics

from .conftest import (
    ACCESS_TOKEN,
    API_BASE,
    DEFAULT_ENTRY_DATA,
    EMAIL,
    LOGIN_URL,
    REFRESH_TOKEN,
    REFRESH_URL,
    REGION,
    USER_ID,
    make_jwt,
    make_planner_payload,
    mock_fitatu_days,
    sequence_side_effect,
)


async def test_user_flow_creates_token_only_entry(
    hass: HomeAssistant, warsaw, aioclient_mock
) -> None:
    aioclient_mock.post(
        LOGIN_URL,
        json={"token": ACCESS_TOKEN, "refresh_token": REFRESH_TOKEN},
    )
    mock_fitatu_days(aioclient_mock)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"email": f" {EMAIL} ", "password": "my-secret-password", "region": REGION},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == EMAIL
    assert result["data"] == DEFAULT_ENTRY_DATA
    assert "password" not in result["data"]

    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


async def test_user_flow_errors(
    hass: HomeAssistant, warsaw, aioclient_mock
) -> None:
    aioclient_mock.post(LOGIN_URL, status=401, json={"message": "Invalid credentials."})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"email": EMAIL, "password": "bad", "region": REGION},
    )
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    aioclient_mock.post(LOGIN_URL, exc=aiohttp.ClientConnectionError())
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"email": EMAIL, "password": "bad", "region": REGION},
    )
    assert result["errors"] == {"base": "cannot_connect"}

    aioclient_mock.clear_requests()
    aioclient_mock.post(LOGIN_URL, status=503, json={"message": "Unavailable"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"email": EMAIL, "password": "bad", "region": REGION},
    )
    assert result["errors"] == {"base": "service_error"}


async def test_sensors(
    recorder_mock, hass: HomeAssistant, warsaw, aioclient_mock
) -> None:
    mock_fitatu_days(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=USER_ID, data=DEFAULT_ENTRY_DATA
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    logged = hass.states.get("sensor.fitatu_calories_logged_today")
    assert logged is not None
    assert logged.state == "1520.0"
    assert logged.attributes["state_class"] == "total"
    assert logged.attributes["unit_of_measurement"] == "kcal"
    assert dt_util.parse_datetime(
        logged.attributes["last_reset"]
    ) == dt_util.start_of_local_day(datetime(2026, 11, 16).date())
    assert hass.states.get("sensor.fitatu_calories_eaten_today") is None
    assert hass.states.get("sensor.fitatu_calorie_target").state == "2000.0"
    assert hass.states.get("sensor.fitatu_protein_target").state == "120.0"
    assert hass.states.get("sensor.fitatu_fat_target").state == "unknown"
    assert hass.states.get("sensor.fitatu_calories_remaining").state == "480.0"
    water = hass.states.get("sensor.fitatu_water_today")
    assert water.state == "750.0"
    assert water.attributes["unit_of_measurement"] == "mL"
    meals = hass.states.get("sensor.fitatu_meals_today")
    assert meals.state == "2"
    assert [m["name"] for m in meals.attributes["meals"]] == ["Owsianka", "Lasagne"]
    assert all("eaten" not in m for m in meals.attributes["meals"])

    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry"]["data"]["access_token"] == "**REDACTED**"
    assert diag["entry"]["data"]["refresh_token"] == "**REDACTED**"
    assert diag["entry"]["data"]["email"] == "**REDACTED**"
    assert diag["entry"]["data"]["user_id"] == "**REDACTED**"
    await async_wait_recording_done(hass)


async def test_token_refresh_updates_entry_data_silently(
    hass: HomeAssistant, warsaw, aioclient_mock
) -> None:
    new_access = make_jwt({"user_id": USER_ID, "iat": 99})
    new_refresh = "refresh-token-rotated"

    day_url = f"{API_BASE}/diet-and-activity-plan/{USER_ID}/day/2026-11-16"
    aioclient_mock.get(
        day_url,
        side_effect=sequence_side_effect(
            AiohttpClientMockResponse("GET", day_url, status=401),
            AiohttpClientMockResponse(
                "GET", day_url, status=200, json=make_planner_payload(1520.0)
            ),
        ),
    )
    aioclient_mock.post(
        REFRESH_URL,
        json={"token": new_access, "refresh_token": new_refresh},
    )
    mock_fitatu_days(aioclient_mock)

    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=USER_ID, data=DEFAULT_ENTRY_DATA
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.state is ConfigEntryState.LOADED
    assert entry.data["access_token"] == new_access
    assert entry.data["refresh_token"] == new_refresh
    await async_wait_recording_done(hass)


async def test_auth_failure_starts_reauth_and_rejects_wrong_account(
    hass: HomeAssistant, warsaw, aioclient_mock
) -> None:
    aioclient_mock.get(
        f"{API_BASE}/diet-and-activity-plan/{USER_ID}/day/2026-11-16",
        status=401,
    )
    aioclient_mock.post(REFRESH_URL, status=401)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=USER_ID, data=DEFAULT_ENTRY_DATA
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]

    # Attempting to sign in with a different Fitatu account aborts cleanly.
    other_token = make_jwt({"user_id": "999999"})
    aioclient_mock.clear_requests()
    aioclient_mock.post(
        LOGIN_URL, json={"token": other_token, "refresh_token": "other-refresh"}
    )
    aioclient_mock.get(
        f"{API_BASE}/diet-and-activity-plan/999999/day/2026-11-16",
        json=make_planner_payload(1000.0),
    )
    aioclient_mock.get(f"{API_BASE}/water/999999/2026-11-16", json={"water": {}})
    result = await hass.config_entries.flow.async_configure(
        flows[0]["flow_id"], {"email": "other@example.com", "password": "pw"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"

    # Trigger reauth again and complete with the matching account.
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        f"{API_BASE}/diet-and-activity-plan/{USER_ID}/day/2026-11-16",
        status=401,
    )
    aioclient_mock.post(REFRESH_URL, status=401)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1

    new_token = make_jwt({"user_id": USER_ID, "iat": 123})
    aioclient_mock.clear_requests()
    aioclient_mock.post(
        LOGIN_URL, json={"token": new_token, "refresh_token": "fresh-refresh"}
    )
    mock_fitatu_days(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        flows[0]["flow_id"], {"email": EMAIL, "password": "new-password"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["access_token"] == new_token
    assert entry.data["refresh_token"] == "fresh-refresh"
    assert "password" not in entry.data
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    await async_wait_recording_done(hass)


async def test_options_flow(
    hass: HomeAssistant, warsaw, aioclient_mock
) -> None:
    mock_fitatu_days(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=USER_ID, data=DEFAULT_ENTRY_DATA
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval_minutes": 5, "history_days": 7}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {"scan_interval_minutes": 5, "history_days": 7}
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.coordinator.update_interval.total_seconds() == 300
    await async_wait_recording_done(hass)


async def test_legacy_broccoli_entry_migrates_via_reauth(
    hass: HomeAssistant, warsaw, aioclient_mock
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="https://fitatu.example.com",
        data={"base_url": "https://fitatu.example.com", "token": "old-bridge-token"},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]

    aioclient_mock.post(
        LOGIN_URL, json={"token": ACCESS_TOKEN, "refresh_token": REFRESH_TOKEN}
    )
    mock_fitatu_days(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        flows[0]["flow_id"],
        {"email": EMAIL, "password": "pw", "region": REGION},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.unique_id == USER_ID
    assert entry.data == DEFAULT_ENTRY_DATA
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    await async_wait_recording_done(hass)
