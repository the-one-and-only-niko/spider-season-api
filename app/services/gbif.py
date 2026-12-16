from typing import Any, Dict, Optional

import httpx


GBIF_API = "https://api.gbif.org/v1"
USER_AGENT = "Spider-Season-API/0.1 (mailto:contato@kolja.com.br)"
REQUEST_TIMEOUT_SECONDS = 10.0
OCCURRENCE_LICENSES = ("CC0_1_0", "CC_BY_4_0")
OCCURRENCE_FACETS = ("month", "year", "speciesKey", "datasetKey")


class UpstreamError(Exception):
    def __init__(self, provider: str, message: str, retry_after: Optional[str] = None):
        super().__init__(message)
        self.provider = provider
        self.retry_after = retry_after


class UpstreamRateLimited(UpstreamError):
    def __init__(self, retry_after: Optional[str] = None):
        super().__init__("GBIF", "GBIF rate limit reached", retry_after)


class UpstreamNotFound(UpstreamError):
    def __init__(self, provider: str, message: str):
        super().__init__(provider, message)


class UpstreamUnavailable(UpstreamError):
    def __init__(self, provider: str, message: str):
        super().__init__(provider, message)


class GBIFClient:
    def __init__(self, http: Optional[httpx.AsyncClient] = None):
        self._http = http

    async def _get_json(self, path: str, params=None) -> Dict[str, Any]:
        url = "{}{}".format(GBIF_API, path)
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        try:
            if self._http is None:
                async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                    response = await client.get(url, params=params, headers=headers)
            else:
                response = await self._http.get(
                    url, params=params, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS
                )
        except httpx.TimeoutException as exc:
            raise UpstreamUnavailable("GBIF", "GBIF request timed out") from exc
        except httpx.RequestError as exc:
            raise UpstreamUnavailable("GBIF", "GBIF request failed") from exc

        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After")
            raise UpstreamRateLimited(retry_after if retry_after and len(retry_after) <= 64 else None)
        if response.status_code >= 500:
            raise UpstreamUnavailable("GBIF", "GBIF is temporarily unavailable")
        if response.status_code == 404 and path.startswith("/species/"):
            raise UpstreamNotFound("GBIF", "Taxon not found")
        if response.status_code >= 400:
            raise UpstreamUnavailable("GBIF", "GBIF rejected the query")
        try:
            data = response.json()
        except ValueError as exc:
            raise UpstreamUnavailable("GBIF", "GBIF returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise UpstreamUnavailable("GBIF", "GBIF returned an unexpected response")
        return data

    async def search_spider_records(self, geometry: str) -> Dict[str, Any]:
        params = [
            ("taxonKey", "1496"),
            ("basisOfRecord", "HUMAN_OBSERVATION"),
            ("hasCoordinate", "true"),
            ("geometry", geometry),
            ("limit", "0"),
            ("facetLimit", "1000"),
            ("facetMincount", "1"),
        ]
        params.extend(("license", license_key) for license_key in OCCURRENCE_LICENSES)
        params.extend(("facet", facet) for facet in OCCURRENCE_FACETS)
        return await self._get_json("/occurrence/search", params=params)

    async def get_species(self, gbif_key: int) -> Dict[str, Any]:
        return await self._get_json("/species/{}".format(gbif_key))

    async def get_synonyms(self, gbif_key: int) -> Dict[str, Any]:
        return await self._get_json(
            "/species/{}/synonyms".format(gbif_key), params={"limit": 100}
        )
