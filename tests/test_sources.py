import asyncio

import httpx
import pytest

from app.services.gbif import GBIFClient, UpstreamNotFound, UpstreamRateLimited
from app.services.geocoder import GeocoderUnavailable, NominatimClient


def test_gbif_occurrence_query_filters_licenses_and_requests_summary_facets():
    captured = {}

    def handler(request):
        captured["request"] = request
        return httpx.Response(
            200,
            json={"count": 12, "results": [], "facets": []},
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = GBIFClient(http)
            return await client.search_spider_records("POLYGON((1 1,2 1,2 2,1 2,1 1))")

    data = asyncio.run(run())
    request = captured["request"]
    params = request.url.params

    assert request.url.path == "/v1/occurrence/search"
    assert params["taxonKey"] == "1496"
    assert params["basisOfRecord"] == "HUMAN_OBSERVATION"
    assert params["hasCoordinate"] == "true"
    assert params["limit"] == "0"
    assert params.get_list("license") == ["CC0_1_0", "CC_BY_4_0"]
    assert params.get_list("facet") == ["month", "year", "speciesKey", "datasetKey"]
    assert "spider-season-api" in request.headers["user-agent"].lower()
    assert data["count"] == 12


def test_gbif_429_is_reported_without_retrying():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, headers={"Retry-After": "30"}, json={"status": 429})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = GBIFClient(http)
            try:
                await client.search_spider_records("POLYGON((1 1,2 1,2 2,1 2,1 1))")
            except UpstreamRateLimited as exc:
                return exc
        raise AssertionError("Expected an upstream rate-limit error")

    error = asyncio.run(run())

    assert len(calls) == 1
    assert error.retry_after == "30"


def test_missing_gbif_taxon_is_distinguished_from_provider_failure():
    def handler(request):
        return httpx.Response(404, json={"status": 404, "error": "Not found"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = GBIFClient(http)
            try:
                await client.get_species(999999999)
            except UpstreamNotFound as exc:
                return exc
        raise AssertionError("Expected a missing-taxon error")

    error = asyncio.run(run())

    assert error.provider == "GBIF"


def test_city_geocoder_uses_one_result_and_identifies_the_application():
    captured = {}

    def handler(request):
        captured["request"] = request
        return httpx.Response(
            200,
            json=[{"display_name": "São Paulo, Brasil", "lat": "-23.55", "lon": "-46.63"}],
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = NominatimClient(http, min_interval_seconds=0)
            return await client.resolve("São Paulo")

    place = asyncio.run(run())
    request = captured["request"]

    assert request.url.params["q"] == "São Paulo"
    assert request.url.params["format"] == "jsonv2"
    assert request.url.params["limit"] == "1"
    assert "spider-season-api" in request.headers["user-agent"].lower()
    assert place.label == "São Paulo, Brasil"
    assert place.latitude == -23.55


def test_geocoder_service_url_can_be_switched_by_configuration():
    captured = {}

    def handler(request):
        captured["request"] = request
        return httpx.Response(
            200,
            json=[{"display_name": "Example City", "lat": "1", "lon": "2"}],
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = NominatimClient(
                http,
                min_interval_seconds=0,
                search_url="https://geocoder.example.test/search",
            )
            await client.resolve("Example City")

    asyncio.run(run())

    assert captured["request"].url.host == "geocoder.example.test"


def test_city_geocoder_enforces_the_application_rate_limit(monkeypatch):
    captured = []
    delays = []

    def handler(request):
        captured.append(request)
        return httpx.Response(
            200,
            json=[{"display_name": "A city", "lat": "1", "lon": "2"}],
        )

    async def fake_sleep(delay):
        delays.append(delay)

    async def run():
        monkeypatch.setattr("app.services.geocoder.asyncio.sleep", fake_sleep)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = NominatimClient(http, min_interval_seconds=1.0)
            await client.resolve("First City")
            await client.resolve("Second City")

    asyncio.run(run())

    assert len(captured) == 2
    assert delays and delays[0] > 0


def test_geocoder_429_is_reported_as_provider_throttling():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, headers={"Retry-After": "2"}, json={"error": "slow down"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = NominatimClient(http, min_interval_seconds=0)
            with pytest.raises(GeocoderUnavailable) as raised:
                await client.resolve("Example City")
            return raised.value

    error = asyncio.run(run())

    assert len(calls) == 1
    assert error.retry_after == "2"
