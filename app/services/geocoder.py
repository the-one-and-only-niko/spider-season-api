import asyncio
import math
import os
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Optional

import httpx


NOMINATIM_URL = os.environ.get(
    "NOMINATIM_SEARCH_URL", "https://nominatim.openstreetmap.org/search"
).rstrip("/")
USER_AGENT = "Spider-Season-API/0.1 (mailto:contato@kolja.com.br)"
REQUEST_TIMEOUT_SECONDS = 10.0
CACHE_TTL_SECONDS = 3600.0
CACHE_MAX_ENTRIES = 128


@dataclass(frozen=True)
class Place:
    label: str
    latitude: float
    longitude: float


class GeocoderError(Exception):
    pass


class GeocoderNotFound(GeocoderError):
    pass


class GeocoderUnavailable(GeocoderError):
    def __init__(self, message: str, retry_after: Optional[str] = None):
        super().__init__(message)
        self.retry_after = retry_after


class NominatimClient:
    """End-user city lookup with a process-local throttle and short memory cache."""

    def __init__(
        self,
        http: Optional[httpx.AsyncClient] = None,
        min_interval_seconds: float = 1.1,
        search_url: Optional[str] = None,
    ):
        self._http = http
        self._min_interval = max(0.0, min_interval_seconds)
        self._search_url = (search_url or NOMINATIM_URL).rstrip("/")
        self._lock = asyncio.Lock()
        self._last_request_at = 0.0
        self._cache = OrderedDict()

    async def _request(self, query: str):
        params = {"q": query, "format": "jsonv2", "limit": "1"}
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if self._http is None:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                return await client.get(self._search_url, params=params, headers=headers)
        return await self._http.get(
            self._search_url,
            params=params,
            headers=headers,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

    async def resolve(self, query: str) -> Place:
        normalized = query.strip()
        if not normalized:
            raise GeocoderNotFound("No place found")
        cache_key = normalized.casefold()
        now = time.monotonic()
        cached = self._cache.get(cache_key)
        if cached is not None:
            expires_at, place = cached
            if now < expires_at:
                self._cache.move_to_end(cache_key)
                return place
            del self._cache[cache_key]

        async with self._lock:
            now = time.monotonic()
            cached = self._cache.get(cache_key)
            if cached is not None and now < cached[0]:
                self._cache.move_to_end(cache_key)
                return cached[1]
            delay = self._min_interval - (now - self._last_request_at)
            if delay > 0:
                await asyncio.sleep(delay)
            self._last_request_at = time.monotonic()
            try:
                response = await self._request(normalized)
            except httpx.TimeoutException as exc:
                raise GeocoderUnavailable("Place lookup timed out") from exc
            except httpx.RequestError as exc:
                raise GeocoderUnavailable("Place lookup failed") from exc

            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After") or "1"
                if len(retry_after) > 64:
                    retry_after = "1"
                raise GeocoderUnavailable(
                    "Place lookup is temporarily unavailable", retry_after=retry_after
                )
            if response.status_code >= 500:
                raise GeocoderUnavailable("Place lookup is temporarily unavailable")
            if response.status_code >= 400:
                raise GeocoderUnavailable("Place lookup rejected the query")
            try:
                results = response.json()
            except ValueError as exc:
                raise GeocoderUnavailable("Place lookup returned invalid JSON") from exc
            if not isinstance(results, list) or not results:
                raise GeocoderNotFound("No place found")

            result = results[0]
            try:
                latitude = float(result["lat"])
                longitude = float(result["lon"])
                label = str(result["display_name"]).strip()
            except (KeyError, TypeError, ValueError) as exc:
                raise GeocoderUnavailable("Place lookup returned incomplete data") from exc
            if (
                not label
                or not math.isfinite(latitude)
                or not math.isfinite(longitude)
                or not -90 <= latitude <= 90
                or not -180 <= longitude <= 180
            ):
                raise GeocoderUnavailable("Place lookup returned invalid coordinates")

            place = Place(label=label, latitude=latitude, longitude=longitude)
            self._cache[cache_key] = (time.monotonic() + CACHE_TTL_SECONDS, place)
            self._cache.move_to_end(cache_key)
            while len(self._cache) > CACHE_MAX_ENTRIES:
                self._cache.popitem(last=False)
            return place
