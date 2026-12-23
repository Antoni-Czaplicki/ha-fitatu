"""Unit tests for the direct Fitatu async API client."""

from __future__ import annotations

import asyncio
from datetime import date

import aiohttp
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from custom_components.fitatu.api import (
    FitatuAuthError,
    FitatuClient,
    FitatuConnectionError,
    FitatuTokens,
    FitatuUpstreamError,
    build_day_summary,
    extract_water_ml,
    find_daily_targets,
    parse_jwt_payload,
    region_base_url,
    region_cluster,
    region_locale,
)

from .conftest import (
    ACCESS_TOKEN,
    API_BASE,
    DIET_SETTINGS_URL,
    EMAIL,
    LOGIN_URL,
    REFRESH_TOKEN,
    REFRESH_URL,
    USER_ID,
    make_jwt,
    make_planner_payload,
    mock_fitatu_days,
    sequence_side_effect,
)


def test_region_helpers() -> None:
    assert region_base_url("pl-pl") == "https://pl-pl.fitatu.com/api"
    assert region_locale("pl-pl") == "pl_PL"
    assert region_cluster("pl-pl") == "pl-pl0"
    assert region_base_url("en-gb") == "https://en-gb.fitatu.com/api"
    assert region_locale("en-gb") == "en_GB"
    assert region_cluster("de-de") == "de-de0"


def test_parse_jwt_payload_handles_urlsafe_and_malformed() -> None:
    token = make_jwt({"user_id": "999", "extra": "a+b/c"})
    assert parse_jwt_payload(token)["user_id"] == "999"
    assert parse_jwt_payload("not-a-jwt") == {}
    assert parse_jwt_payload("a.!!!.c") == {}


def test_find_daily_targets_prefers_earlier_sources_and_ignores_percentages() -> None:
    diet_settings = {
        "energy": 2100,
        "proteinWeight": 160,
        "proteinPercentage": 30,
        "fatWeight": 70,
        "fatPercentage": 30,
        "carbohydrateWeight": 208,
        "carbohydratePercentage": 40,
        "fat": False,
    }
    assert find_daily_targets([{"bmr": 2000}, diet_settings]) == {
        "calories": 2100.0,
        "protein_g": 160.0,
        "fat_g": 70.0,
        "carbs_g": 208.0,
    }
    assert find_daily_targets([{"energy": 2300}, {"energy": 1800, "protein": 120}]) == {
        "calories": 2300.0,
        "protein_g": 120.0,
        "fat_g": None,
        "carbs_g": None,
    }


def test_extract_water_ml() -> None:
    assert extract_water_ml({"water": {"waterConsumption": 750}}) == 750.0
    assert extract_water_ml({"waterConsumption": "1250"}) == 1250.0
    assert extract_water_ml({"water": {"waterConsumption": True}}) is None
    assert extract_water_ml(None) is None


def test_build_day_summary_filters_deleted_and_hidden_items() -> None:
    summary = build_day_summary(
        date(2026, 11, 16),
        make_planner_payload(1520.0),
        {"energy": 2000},
        {"water": {"waterConsumption": 750}},
    )
    assert summary["date"] == "2026-11-16"
    assert summary["item_count"] == 2
    assert summary["totals"] == {
        "calories": 1520.0,
        "protein_g": 80.0,
        "fat_g": 50.0,
        "carbs_g": 150.0,
    }
    assert "eaten" not in summary
    assert summary["targets"]["calories"] == 2000.0
    assert summary["water_ml"] == 750.0
    assert [m["name"] for m in summary["meals"]] == ["Owsianka", "Lasagne"]
    assert all("eaten" not in m for m in summary["meals"])


async def test_login_success_and_errors(hass: HomeAssistant, aioclient_mock) -> None:
    session = async_get_clientsession(hass)
    aioclient_mock.post(
        LOGIN_URL,
        json={"token": ACCESS_TOKEN, "refresh_token": REFRESH_TOKEN},
    )
    tokens = await FitatuClient.async_login(session, EMAIL, "secret")
    assert tokens == FitatuTokens(
        user_id=USER_ID,
        access_token=ACCESS_TOKEN,
        refresh_token=REFRESH_TOKEN,
    )

    aioclient_mock.clear_requests()
    aioclient_mock.post(LOGIN_URL, status=401, json={"message": "Invalid credentials."})
    with pytest.raises(FitatuAuthError):
        await FitatuClient.async_login(session, EMAIL, "wrong")

    aioclient_mock.clear_requests()
    aioclient_mock.post(LOGIN_URL, exc=aiohttp.ClientConnectionError())
    with pytest.raises(FitatuConnectionError):
        await FitatuClient.async_login(session, EMAIL, "secret")

    aioclient_mock.clear_requests()
    aioclient_mock.post(LOGIN_URL, status=502, json={"message": "Bad Gateway"})
    with pytest.raises(FitatuUpstreamError):
        await FitatuClient.async_login(session, EMAIL, "secret")


async def test_auto_refresh_on_401_and_persists_tokens(
    hass: HomeAssistant, aioclient_mock
) -> None:
    session = async_get_clientsession(hass)
    new_access = make_jwt({"user_id": USER_ID, "iat": 2})
    new_refresh = "refresh-token-2"
    updated: list[FitatuTokens] = []

    day_url = f"{API_BASE}/diet-and-activity-plan/{USER_ID}/day/2026-11-16"
    aioclient_mock.get(
        day_url,
        side_effect=sequence_side_effect(
            AiohttpClientMockResponse(
                "GET", day_url, status=401, json={"message": "Expired JWT Token"}
            ),
            AiohttpClientMockResponse(
                "GET", day_url, status=200, json=make_planner_payload(1520.0)
            ),
        ),
    )
    aioclient_mock.post(
        REFRESH_URL,
        json={"token": new_access, "refresh_token": new_refresh},
    )
    aioclient_mock.get(
        f"{API_BASE}/water/{USER_ID}/2026-11-16",
        json={"water": {"waterConsumption": 500}},
    )

    client = FitatuClient(
        session,
        user_id=USER_ID,
        access_token=ACCESS_TOKEN,
        refresh_token=REFRESH_TOKEN,
        on_tokens_updated=updated.append,
        retry_base_delay=0.0,
    )
    summary = await client.async_get_summary(
        date(2026, 11, 16), include_targets=False
    )
    assert summary["days"][0]["totals"]["calories"] == 1520.0
    assert summary["days"][0]["water_ml"] == 500.0
    assert updated == [
        FitatuTokens(
            user_id=USER_ID,
            access_token=new_access,
            refresh_token=new_refresh,
        )
    ]
    assert client.tokens.access_token == new_access


async def test_concurrent_401_triggers_single_refresh(
    hass: HomeAssistant, aioclient_mock
) -> None:
    session = async_get_clientsession(hass)
    new_access = make_jwt({"user_id": USER_ID, "iat": 3})

    url1 = f"{API_BASE}/water/{USER_ID}/2026-11-15"
    url2 = f"{API_BASE}/water/{USER_ID}/2026-11-16"
    both_started = asyncio.Event()
    started_count = 0

    def _concurrent_401_then_ok(url: str, water_ml: int):
        calls = 0

        async def _side_effect(method, req_url, data):
            nonlocal calls, started_count
            calls += 1
            if calls == 1:
                started_count += 1
                if started_count == 2:
                    both_started.set()
                await both_started.wait()
                return AiohttpClientMockResponse("GET", url, status=401)
            return AiohttpClientMockResponse(
                "GET", url, status=200, json={"water": {"waterConsumption": water_ml}}
            )

        return _side_effect

    aioclient_mock.get(url1, side_effect=_concurrent_401_then_ok(url1, 100))
    aioclient_mock.get(url2, side_effect=_concurrent_401_then_ok(url2, 200))
    aioclient_mock.post(REFRESH_URL, json={"token": new_access})

    client = FitatuClient(
        session,
        user_id=USER_ID,
        access_token=ACCESS_TOKEN,
        refresh_token=REFRESH_TOKEN,
        retry_base_delay=0.0,
    )
    res1, res2 = await asyncio.gather(
        client._async_request("GET", f"/water/{USER_ID}/2026-11-15"),
        client._async_request("GET", f"/water/{USER_ID}/2026-11-16"),
    )
    assert res1["water"]["waterConsumption"] == 100
    assert res2["water"]["waterConsumption"] == 200
    refresh_calls = [
        call for call in aioclient_mock.mock_calls if str(call[1]).endswith("/token/refresh")
    ]
    assert len(refresh_calls) == 1


@pytest.mark.parametrize("rejections", [1, 3])
async def test_fresh_token_rejected_briefly_is_retried(
    hass: HomeAssistant, aioclient_mock, rejections: int
) -> None:
    """A just-issued token that Fitatu does not accept yet must not need reauth."""
    url = f"{API_BASE}/water/{USER_ID}/2026-11-16"
    new_access = make_jwt({"user_id": USER_ID, "iat": 4})
    rejected = AiohttpClientMockResponse(
        "GET", url, status=401, json={"message": "Invalid JWT Token"}
    )
    aioclient_mock.get(
        url,
        side_effect=sequence_side_effect(
            *[rejected] * (1 + rejections),
            AiohttpClientMockResponse(
                "GET", url, status=200, json={"water": {"waterConsumption": 250}}
            ),
        ),
    )
    aioclient_mock.post(REFRESH_URL, json={"token": new_access})

    client = FitatuClient(
        async_get_clientsession(hass),
        user_id=USER_ID,
        access_token=ACCESS_TOKEN,
        refresh_token=REFRESH_TOKEN,
        fresh_token_retry_delays=(0.0, 0.0, 0.0),
    )
    result = await client._async_request("GET", f"/water/{USER_ID}/2026-11-16")

    assert result["water"]["waterConsumption"] == 250
    refreshes = [c for c in aioclient_mock.mock_calls if str(c[1]) == REFRESH_URL]
    assert len(refreshes) == 1


async def test_fresh_token_rejected_persistently_raises_auth_error(
    hass: HomeAssistant, aioclient_mock
) -> None:
    url = f"{API_BASE}/water/{USER_ID}/2026-11-16"
    aioclient_mock.get(url, status=401, json={"message": "Invalid JWT Token"})
    aioclient_mock.post(
        REFRESH_URL, json={"token": make_jwt({"user_id": USER_ID, "iat": 5})}
    )
    client = FitatuClient(
        async_get_clientsession(hass),
        user_id=USER_ID,
        access_token=ACCESS_TOKEN,
        refresh_token=REFRESH_TOKEN,
        fresh_token_retry_delays=(0.0, 0.0),
    )
    with pytest.raises(FitatuAuthError, match="Invalid JWT Token"):
        await client._async_request("GET", f"/water/{USER_ID}/2026-11-16")

    calls = [str(c[1]) for c in aioclient_mock.mock_calls]
    assert calls.count(url) == 4  # original, then once per delay plus a final try
    assert calls.count(REFRESH_URL) == 1


async def test_refresh_network_error_does_not_raise_auth_error(
    hass: HomeAssistant, aioclient_mock
) -> None:
    session = async_get_clientsession(hass)
    day_url = f"{API_BASE}/diet-and-activity-plan/{USER_ID}/day/2026-11-16"
    aioclient_mock.get(day_url, status=401)
    aioclient_mock.post(REFRESH_URL, exc=aiohttp.ClientConnectionError())

    client = FitatuClient(
        session,
        user_id=USER_ID,
        access_token=ACCESS_TOKEN,
        refresh_token=REFRESH_TOKEN,
        retry_base_delay=0.0,
    )
    with pytest.raises(FitatuConnectionError):
        await client.async_get_summary(date(2026, 11, 16), include_targets=False)


async def test_optional_endpoint_failure_does_not_break_summary(
    hass: HomeAssistant, aioclient_mock
) -> None:
    session = async_get_clientsession(hass)
    mock_fitatu_days(aioclient_mock)
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        f"{API_BASE}/diet-and-activity-plan/{USER_ID}/day/2026-11-16",
        json=make_planner_payload(1520.0),
    )
    aioclient_mock.get(f"{API_BASE}/water/{USER_ID}/2026-11-16", status=503)
    aioclient_mock.get(DIET_SETTINGS_URL, status=500)
    aioclient_mock.get(
        f"{API_BASE}/users/{USER_ID}/settings",
        params={"date": "2026-11-16"},
        status=500,
    )
    aioclient_mock.get(f"{API_BASE}/users/{USER_ID}/settings/2026-11-16", status=500)

    client = FitatuClient(
        session,
        user_id=USER_ID,
        access_token=ACCESS_TOKEN,
        refresh_token=REFRESH_TOKEN,
        retry_max_attempts=1,
        retry_base_delay=0.0,
    )
    summary = await client.async_get_summary(date(2026, 11, 16))
    day = summary["days"][0]
    assert day["totals"]["calories"] == 1520.0
    assert day["water_ml"] is None
    assert day["targets"]["calories"] is None


async def test_refresh_falls_back_to_alternate_payload_key_on_401(
    hass: HomeAssistant, aioclient_mock
) -> None:
    session = async_get_clientsession(hass)
    new_access = make_jwt({"user_id": USER_ID, "iat": 1700000000, "exp": 1700259200})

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
        side_effect=sequence_side_effect(
            AiohttpClientMockResponse(
                "POST", REFRESH_URL, status=401, json={"message": "Missing refresh token"}
            ),
            AiohttpClientMockResponse(
                "POST", REFRESH_URL, status=200, json={"token": new_access}
            ),
        ),
    )
    aioclient_mock.get(f"{API_BASE}/water/{USER_ID}/2026-11-16", json={"water": {}})

    client = FitatuClient(
        session,
        user_id=USER_ID,
        access_token=ACCESS_TOKEN,
        refresh_token=REFRESH_TOKEN,
        retry_base_delay=0.0,
    )
    summary = await client.async_get_summary(
        date(2026, 11, 16), include_targets=False
    )
    assert summary["days"][0]["totals"]["calories"] == 1520.0
    meta = client.token_metadata()
    assert meta["has_refresh_token"] is True
    assert meta["jwt_iat"] == "2023-11-14T22:13:20+00:00"
    assert meta["jwt_exp"] == "2023-11-17T22:13:20+00:00"


async def test_http_403_on_data_endpoint_is_upstream_error_not_auth_error(
    hass: HomeAssistant, aioclient_mock
) -> None:
    session = async_get_clientsession(hass)
    day_url = f"{API_BASE}/diet-and-activity-plan/{USER_ID}/day/2026-11-16"
    aioclient_mock.get(day_url, status=403, json={"message": "Forbidden"})

    client = FitatuClient(
        session,
        user_id=USER_ID,
        access_token=ACCESS_TOKEN,
        refresh_token=REFRESH_TOKEN,
        retry_max_attempts=1,
        retry_base_delay=0.0,
    )
    with pytest.raises(FitatuUpstreamError):
        await client.async_get_summary(date(2026, 11, 16), include_targets=False)
