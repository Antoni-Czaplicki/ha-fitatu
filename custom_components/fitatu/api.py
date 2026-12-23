"""Async client for the Fitatu API with direct login and token refresh."""

from __future__ import annotations

import asyncio
import base64
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
import json
import logging
import math
from typing import Any

import aiohttp

from .const import (
    DEFAULT_REGION,
    DEFAULT_TIMEZONE,
    FITATU_API_KEY,
    FITATU_API_SECRET,
    FITATU_APP_OS,
    FITATU_APP_UUID,
    FITATU_APP_VERSION,
    FITATU_BUCKETS,
    FITATU_USER_AGENT,
    NUTRIENTS,
)

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)
_RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})
_MAX_RETRY_AFTER_SECONDS = 5.0
# Fitatu sometimes rejects a token it issued moments ago (its `iat` can be ahead
# of the API servers' clocks), so give a fresh token time before calling it invalid.
_FRESH_TOKEN_RETRY_DELAYS = (1.0, 2.0, 4.0)

# `/diet-plan/{id}/settings` holds macro goals as energy (kcal) and *Weight (g);
# the *Percentage fields are the macro split and must not be read as grams.
TARGET_KEYS: dict[str, tuple[str, ...]] = {
    "calories": ("energy", "kcal", "calories", "energyTarget", "dailyEnergy"),
    "protein_g": ("proteinWeight", "protein", "proteins", "proteinTarget"),
    "fat_g": ("fatWeight", "fat", "fats", "fatTarget"),
    "carbs_g": (
        "carbohydrateWeight",
        "carbohydrate",
        "carbohydrates",
        "carbs",
        "carbohydrateTarget",
    ),
}


class FitatuError(Exception):
    """Base error for the Fitatu API client."""


class FitatuAuthError(FitatuError):
    """Authentication failed or the session could not be refreshed."""


class FitatuConnectionError(FitatuError):
    """Fitatu could not be reached."""


class FitatuUpstreamError(FitatuError):
    """Fitatu answered with an unexpected status or payload."""


@dataclass(frozen=True)
class FitatuTokens:
    """Persisted token session for a Fitatu account (never includes password)."""

    user_id: str
    access_token: str
    refresh_token: str | None = None


def region_base_url(region: str) -> str:
    """Return the Fitatu API base URL for a region code like 'pl-pl'."""
    cleaned = region.strip().lower() or DEFAULT_REGION
    return f"https://{cleaned}.fitatu.com/api"


def region_locale(region: str) -> str:
    """Convert a region code like 'pl-pl' into a Fitatu locale like 'pl_PL'."""
    cleaned = region.strip().lower() or DEFAULT_REGION
    lang, sep, country = cleaned.partition("-")
    if sep and country:
        return f"{lang}_{country.upper()}"
    return "pl_PL"


def region_cluster(region: str) -> str:
    """Return the Fitatu api-cluster header value for a region code."""
    cleaned = region.strip().lower() or DEFAULT_REGION
    return f"{cleaned}0"


def parse_jwt_payload(token: str) -> dict[str, Any]:
    """Decode the payload section of a JWT without verifying the signature."""
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    padded = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001 - treat malformed JWT as empty claims
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _extract_user_id(token: str, body: dict[str, Any] | None = None) -> str | None:
    payload = parse_jwt_payload(token)
    for source in (payload, body or {}):
        for key in ("user_id", "uid", "id", "sub"):
            value = source.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
    return None


def _build_headers(
    *,
    region: str,
    timezone: str,
    access_token: str | None = None,
) -> dict[str, str]:
    locale = region_locale(region)
    headers = {
        "accept": "application/json, text/plain, */*",
        "content-type": "application/json;charset=UTF-8",
        "api-key": FITATU_API_KEY,
        "api-secret": FITATU_API_SECRET,
        "app-uuid": FITATU_APP_UUID,
        "api-cluster": region_cluster(region),
        "app-locale": locale,
        "app-searchlocale": locale,
        "app-storagelocale": locale,
        "app-timezone": timezone or DEFAULT_TIMEZONE,
        "app-os": FITATU_APP_OS,
        "app-version": FITATU_APP_VERSION,
        "user-agent": FITATU_USER_AGENT,
    }
    if access_token:
        headers["authorization"] = f"Bearer {access_token}"
    return headers


def _positive_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def is_active_item(item: dict[str, Any]) -> bool:
    """Return True when a Fitatu planner item is neither deleted nor hidden."""
    return not item.get("deletedAt") and item.get("visible") is not False


def find_daily_targets(settings: Any) -> dict[str, float | None]:
    """Pick the day's energy and macro targets from Fitatu's settings payloads.

    The settings payloads are undocumented, so search nested objects
    breadth-first and take the shallowest positive value for each known key.
    """
    targets: dict[str, float | None] = {name: None for name in NUTRIENTS}
    queue: deque[Any] = deque([settings])
    while queue and any(value is None for value in targets.values()):
        current = queue.popleft()
        if isinstance(current, list):
            queue.extend(current)
            continue
        if not isinstance(current, dict):
            continue
        for name, keys in TARGET_KEYS.items():
            if targets[name] is None:
                for key in keys:
                    value = _positive_number(current.get(key))
                    if value is not None:
                        targets[name] = value
                        break
        queue.extend(
            value for value in current.values() if isinstance(value, (dict, list))
        )
    return targets


def extract_water_ml(payload: Any) -> float | None:
    """Extract water consumption in mL from Fitatu's water day response."""
    if not isinstance(payload, dict):
        return None
    water = (
        payload.get("water")
        if isinstance(payload.get("water"), dict)
        else payload
    )
    return _number(water.get("waterConsumption"))


def build_day_summary(
    target: date,
    planner: Any,
    settings: Any,
    water: Any,
) -> dict[str, Any]:
    """Build a whole-day nutrition summary from raw Fitatu API payloads."""
    diet_plan = planner.get("dietPlan") if isinstance(planner, dict) else None
    if not isinstance(diet_plan, dict):
        raise FitatuUpstreamError("Fitatu day response has no dietPlan")

    ordered_buckets = list(FITATU_BUCKETS) + [
        bucket
        for bucket in diet_plan
        if bucket not in FITATU_BUCKETS and isinstance(diet_plan.get(bucket), dict)
    ]

    totals = {name: 0.0 for name in NUTRIENTS}
    meals: list[dict[str, Any]] = []
    item_count = 0

    for bucket in ordered_buckets:
        raw_bucket = diet_plan.get(bucket)
        if not isinstance(raw_bucket, dict):
            continue
        raw_items = raw_bucket.get("items")
        if not isinstance(raw_items, list):
            continue
        for item in raw_items:
            if not isinstance(item, dict) or not is_active_item(item):
                continue
            item_count += 1
            raw_nutrients = {
                "calories": item.get("energy", item.get("calories")),
                "protein_g": item.get("protein"),
                "fat_g": item.get("fat"),
                "carbs_g": item.get("carbohydrate", item.get("carbohydrates")),
            }
            for name in NUTRIENTS:
                numeric = _number(raw_nutrients[name])
                if numeric is not None:
                    totals[name] += numeric
            meals.append(
                {
                    "bucket": bucket,
                    "name": item.get("name"),
                    **raw_nutrients,
                }
            )

    return {
        "date": target.isoformat(),
        "item_count": item_count,
        "totals": {name: round(totals[name], 1) for name in NUTRIENTS},
        "targets": find_daily_targets(settings),
        "water_ml": extract_water_ml(water),
        "meals": meals,
    }


async def _error_detail(response: aiohttp.ClientResponse) -> str:
    reason = getattr(response, "reason", None) or "error"
    try:
        body = await response.json(content_type=None)
    except (aiohttp.ContentTypeError, ValueError):
        return reason
    if isinstance(body, dict):
        for key in ("message", "error", "detail"):
            if isinstance(body.get(key), str) and body[key].strip():
                return body[key].strip()
    return reason


class FitatuClient:
    """Direct async client for the Fitatu API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        user_id: str,
        access_token: str,
        refresh_token: str | None = None,
        region: str = DEFAULT_REGION,
        timezone: str = DEFAULT_TIMEZONE,
        on_tokens_updated: Callable[[FitatuTokens], None] | None = None,
        retry_max_attempts: int = 3,
        retry_base_delay: float = 0.5,
        fresh_token_retry_delays: Sequence[float] = _FRESH_TOKEN_RETRY_DELAYS,
    ) -> None:
        self._session = session
        self._user_id = str(user_id)
        self._access_token = access_token
        self._refresh_token = refresh_token
        self._region = region.strip().lower() or DEFAULT_REGION
        self._timezone = timezone or DEFAULT_TIMEZONE
        self._base_url = region_base_url(self._region)
        self._on_tokens_updated = on_tokens_updated
        self._retry_max_attempts = max(1, int(retry_max_attempts))
        self._retry_base_delay = max(0.0, float(retry_base_delay))
        self._fresh_token_retry_delays = tuple(fresh_token_retry_delays)
        self._refresh_lock = asyncio.Lock()

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def region(self) -> str:
        return self._region

    @property
    def user_id(self) -> str:
        return self._user_id

    @property
    def tokens(self) -> FitatuTokens:
        return FitatuTokens(
            user_id=self._user_id,
            access_token=self._access_token,
            refresh_token=self._refresh_token,
        )

    def token_metadata(self) -> dict[str, Any]:
        """Return non-secret session metadata (no token values)."""
        claims = parse_jwt_payload(self._access_token)

        def _iso_ts(claim: str) -> str | None:
            raw = claims.get(claim)
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                try:
                    return datetime.fromtimestamp(float(raw), tz=UTC).isoformat()
                except (OverflowError, OSError, ValueError):
                    return None
            return None

        return {
            "has_refresh_token": bool(self._refresh_token),
            "jwt_iat": _iso_ts("iat"),
            "jwt_exp": _iso_ts("exp"),
        }

    @classmethod
    async def async_login(
        cls,
        session: aiohttp.ClientSession,
        email: str,
        password: str,
        *,
        region: str = DEFAULT_REGION,
        timezone: str = DEFAULT_TIMEZONE,
    ) -> FitatuTokens:
        """Authenticate with Fitatu using email and password and return tokens."""
        cleaned_email = email.strip()
        if not cleaned_email or not password:
            raise FitatuAuthError("Email and password are required")

        url = f"{region_base_url(region)}/login"
        headers = _build_headers(region=region, timezone=timezone)
        try:
            async with session.post(
                url,
                json={"_username": cleaned_email, "_password": password},
                headers=headers,
                timeout=REQUEST_TIMEOUT,
            ) as response:
                if response.status in (400, 401, 403):
                    raise FitatuAuthError(
                        f"Fitatu login rejected (HTTP {response.status}): "
                        f"{await _error_detail(response)}"
                    )
                if response.status != 200:
                    raise FitatuUpstreamError(
                        f"Fitatu login failed with HTTP {response.status}: "
                        f"{await _error_detail(response)}"
                    )
                try:
                    data = await response.json(content_type=None)
                except ValueError as err:
                    raise FitatuUpstreamError("Fitatu login returned invalid JSON") from err
        except FitatuError:
            raise
        except (TimeoutError, aiohttp.ClientError) as err:
            raise FitatuConnectionError(str(err) or type(err).__name__) from err

        if not isinstance(data, dict):
            raise FitatuUpstreamError("Fitatu login returned an unexpected response")

        token = data.get("token") or data.get("access_token")
        if not isinstance(token, str) or not token.strip():
            raise FitatuUpstreamError("Fitatu login response did not contain a token")
        refresh = data.get("refresh_token") or data.get("refreshToken")
        user_id = _extract_user_id(token, data)
        if not user_id:
            raise FitatuUpstreamError("Fitatu login response did not contain a user ID")

        return FitatuTokens(
            user_id=user_id,
            access_token=token.strip(),
            refresh_token=str(refresh).strip() if refresh else None,
        )

    def _backoff_seconds(
        self, attempt: int, retry_after: str | None = None
    ) -> float:
        if retry_after:
            try:
                parsed = float(retry_after)
            except ValueError:
                parsed = None
            if parsed is not None and parsed >= 0:
                return min(parsed, _MAX_RETRY_AFTER_SECONDS)
        return self._retry_base_delay * (2 ** max(0, attempt - 1))

    async def _async_refresh_locked(self) -> FitatuTokens:
        """Refresh the access token. Caller must hold ``self._refresh_lock``."""
        if not self._refresh_token:
            raise FitatuAuthError("Missing refresh token")

        refresh_value = self._refresh_token
        payloads = (
            {"refresh_token": refresh_value},
            {"refreshToken": refresh_value},
            {"token": refresh_value},
        )
        headers = _build_headers(region=self._region, timezone=self._timezone)
        url = f"{self._base_url}/token/refresh"

        last_auth_error: FitatuAuthError | None = None
        for payload in payloads:
            payload_key = next(iter(payload))
            try:
                async with self._session.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=REQUEST_TIMEOUT,
                ) as response:
                    if response.status in (400, 401, 403, 422):
                        detail = await _error_detail(response)
                        _LOGGER.debug(
                            "Fitatu token refresh with '%s' rejected (HTTP %s): %s",
                            payload_key,
                            response.status,
                            detail,
                        )
                        last_auth_error = FitatuAuthError(
                            f"Refresh token rejected (HTTP {response.status}): {detail}"
                        )
                        continue
                    if response.status >= 500 or response.status != 200:
                        raise FitatuUpstreamError(
                            f"Token refresh failed with HTTP {response.status}: "
                            f"{await _error_detail(response)}"
                        )
                    try:
                        data = await response.json(content_type=None)
                    except ValueError as err:
                        raise FitatuUpstreamError(
                            "Token refresh returned invalid JSON"
                        ) from err
            except FitatuError:
                raise
            except (TimeoutError, aiohttp.ClientError) as err:
                raise FitatuConnectionError(str(err) or type(err).__name__) from err

            if not isinstance(data, dict):
                continue
            new_token = data.get("token") or data.get("access_token")
            if isinstance(new_token, str) and new_token.strip():
                new_refresh = data.get("refresh_token") or data.get("refreshToken")
                self._access_token = new_token.strip()
                if isinstance(new_refresh, str) and new_refresh.strip():
                    self._refresh_token = new_refresh.strip()
                extracted_user_id = _extract_user_id(self._access_token, data)
                if extracted_user_id:
                    self._user_id = extracted_user_id
                tokens = self.tokens
                if self._on_tokens_updated is not None:
                    self._on_tokens_updated(tokens)
                _LOGGER.debug(
                    "Refreshed Fitatu access token via '%s' for user %s",
                    payload_key,
                    self._user_id,
                )
                return tokens

        if last_auth_error is not None:
            raise last_auth_error
        raise FitatuAuthError("Token refresh did not return a new access token")

    async def _async_request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        allow_refresh: bool = True,
    ) -> Any:
        url = f"{self._base_url}{path}"
        method_upper = method.upper()
        retryable = method_upper in {"GET", "HEAD", "OPTIONS"}

        for attempt in range(1, self._retry_max_attempts + 1):
            used_token = self._access_token
            headers = _build_headers(
                region=self._region,
                timezone=self._timezone,
                access_token=used_token,
            )
            try:
                async with self._session.request(
                    method_upper,
                    url,
                    params=params,
                    headers=headers,
                    timeout=REQUEST_TIMEOUT,
                ) as response:
                    if response.status == 401 and allow_refresh:
                        # Leave the context first to free the connection.
                        break
                    if response.status == 401:
                        detail = await _error_detail(response)
                        raise FitatuAuthError(
                            f"Fitatu {method_upper} {path} rejected authentication "
                            f"(HTTP 401): {detail}"
                        )
                    if (
                        response.status in _RETRYABLE_STATUSES
                        and retryable
                        and attempt < self._retry_max_attempts
                    ):
                        delay = self._backoff_seconds(
                            attempt, response.headers.get("retry-after")
                        )
                        if delay > 0:
                            await asyncio.sleep(delay)
                        continue
                    if response.status >= 400:
                        raise FitatuUpstreamError(
                            f"Fitatu API {method_upper} {path} answered HTTP "
                            f"{response.status}: {await _error_detail(response)}"
                        )
                    text = await response.text()
                    if not text:
                        return None
                    try:
                        return json.loads(text)
                    except ValueError as err:
                        raise FitatuUpstreamError(
                            f"Fitatu API {method_upper} {path} returned invalid JSON"
                        ) from err
            except FitatuError:
                raise
            except (TimeoutError, aiohttp.ClientError) as err:
                if retryable and attempt < self._retry_max_attempts:
                    delay = self._backoff_seconds(attempt)
                    if delay > 0:
                        await asyncio.sleep(delay)
                    continue
                raise FitatuConnectionError(str(err) or type(err).__name__) from err
        else:
            raise FitatuUpstreamError(
                f"Fitatu API {method_upper} {path} failed after retries"
            )

        async with self._refresh_lock:
            if self._access_token == used_token:
                await self._async_refresh_locked()
        for delay in self._fresh_token_retry_delays:
            try:
                return await self._async_request(
                    method_upper, path, params=params, allow_refresh=False
                )
            except FitatuAuthError as err:
                _LOGGER.debug(
                    "Refreshed Fitatu token not accepted yet, retrying in %s s: %s",
                    delay,
                    err,
                )
                await asyncio.sleep(delay)
        return await self._async_request(
            method_upper, path, params=params, allow_refresh=False
        )

    async def _async_optional_get(
        self,
        path: str,
        what: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        """Fetch an optional endpoint; auth errors still propagate."""
        try:
            return await self._async_request("GET", path, params=params)
        except FitatuAuthError:
            raise
        except FitatuError as err:
            _LOGGER.debug("Fitatu %s unavailable: %s", what, err)
            return None

    async def async_get_summary(
        self,
        start: date,
        end: date | None = None,
        *,
        include_targets: bool = True,
    ) -> dict[str, Any]:
        """Return whole-day summaries for an inclusive date range."""
        end_day = end or start
        if end_day < start:
            raise ValueError("end cannot be earlier than start")

        days: list[dict[str, Any]] = []
        diet_settings: Any = None
        fetched_diet_settings = False

        current = start
        while current <= end_day:
            iso = current.isoformat()
            # Fetch planner first so an expired token refreshes cleanly once
            # before any concurrent optional requests run.
            planner = await self._async_request(
                "GET", f"/diet-and-activity-plan/{self._user_id}/day/{iso}"
            )

            water_task = self._async_optional_get(
                f"/water/{self._user_id}/{iso}", f"water for {iso}"
            )
            if include_targets:
                user_settings_task = self._async_optional_get(
                    f"/users/{self._user_id}/settings",
                    f"user settings for {iso}",
                    params={"date": iso},
                )
                day_settings_task = self._async_optional_get(
                    f"/users/{self._user_id}/settings/{iso}",
                    f"day settings for {iso}",
                )
                if not fetched_diet_settings:
                    fetched_diet_settings = True
                    water, user_settings, day_settings, diet_settings = (
                        await asyncio.gather(
                            water_task,
                            user_settings_task,
                            day_settings_task,
                            self._async_optional_get(
                                f"/diet-plan/{self._user_id}/settings",
                                "diet plan settings",
                            ),
                        )
                    )
                else:
                    water, user_settings, day_settings = await asyncio.gather(
                        water_task, user_settings_task, day_settings_task
                    )
                sources = [
                    source
                    for source in (user_settings, diet_settings, day_settings)
                    if source
                ]
            else:
                water = await water_task
                sources = []

            days.append(build_day_summary(current, planner, sources, water))
            current += timedelta(days=1)

        return {"days": days}
