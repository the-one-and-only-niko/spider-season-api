import logging

from fastapi.testclient import TestClient

from app.main import app, get_gbif_client, get_geocoder
from app.services.gbif import UpstreamRateLimited, UpstreamUnavailable
from app.services.geocoder import GeocoderUnavailable, Place


def occurrence_response(count=3):
    return {
        "count": count,
        "results": [],
        "facets": [
            {"field": "MONTH", "counts": [{"name": "6", "count": count}] if count else []},
            {"field": "YEAR", "counts": [{"name": "2025", "count": count}] if count else []},
            {"field": "SPECIES_KEY", "counts": [{"name": "10886629", "count": count}] if count else []},
            {"field": "DATASET_KEY", "counts": [{"name": "dataset-1", "count": count}] if count else []},
        ],
    }


class FakeGBIF:
    def __init__(
        self,
        search_result=None,
        fail_taxonomy=False,
        search_error=None,
        taxonomy_error=None,
        synonym_error=None,
    ):
        self.search_result = search_result or occurrence_response()
        self.fail_taxonomy = fail_taxonomy
        self.search_error = search_error
        self.taxonomy_error = taxonomy_error
        self.synonym_error = synonym_error
        self.geometry = None

    async def search_spider_records(self, geometry):
        self.geometry = geometry
        if self.search_error:
            raise self.search_error
        return self.search_result

    async def get_species(self, gbif_key):
        if self.taxonomy_error:
            raise self.taxonomy_error
        if self.fail_taxonomy:
            raise UpstreamUnavailable("GBIF", "GBIF is temporarily unavailable")
        if gbif_key == 999999999:
            from app.services.gbif import UpstreamNotFound

            raise UpstreamNotFound("GBIF", "Taxon not found")
        if gbif_key == 1:
            return {
                "key": 1,
                "scientificName": "Homo sapiens",
                "canonicalName": "Homo sapiens",
                "rank": "SPECIES",
                "taxonomicStatus": "ACCEPTED",
                "order": "Primates",
                "datasetKey": "other-dataset",
            }
        return {
            "key": gbif_key,
            "scientificName": "Trichonephila clavipes (Linnaeus, 1767)",
            "canonicalName": "Trichonephila clavipes",
            "rank": "SPECIES",
            "taxonomicStatus": "ACCEPTED",
            "acceptedKey": gbif_key,
            "accepted": "Trichonephila clavipes (Linnaeus, 1767)",
            "kingdom": "Animalia",
            "phylum": "Arthropoda",
            "class": "Arachnida",
            "order": "Araneae",
            "family": "Araneidae",
            "genus": "Trichonephila",
            "species": "Trichonephila clavipes",
            "datasetKey": "d7dddbf4-2cf0-4f39-9b2a-bb099caae36c",
        }

    async def get_synonyms(self, gbif_key):
        if self.synonym_error:
            raise self.synonym_error
        return {
            "endOfRecords": True,
            "results": [
                {
                    "key": 9529947,
                    "scientificName": "Aranea clavipes Linnaeus, 1767",
                    "canonicalName": "Aranea clavipes",
                    "rank": "SPECIES",
                    "taxonomicStatus": "SYNONYM",
                }
            ],
        }


class FakeGeocoder:
    async def resolve(self, query):
        return Place("São Paulo, Brasil", -23.55, -46.63)


class RateLimitedGeocoder:
    async def resolve(self, query):
        raise GeocoderUnavailable("Place lookup is temporarily unavailable", retry_after="2")


def test_health_is_available_without_upstream_calls():
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_location_endpoint_returns_month_counts_and_hides_raw_coordinates():
    raw_latitude = "-23.512345"
    raw_longitude = "-46.612345"
    gbif = FakeGBIF()
    app.dependency_overrides[get_gbif_client] = lambda: gbif
    app.dependency_overrides[get_geocoder] = lambda: FakeGeocoder()
    try:
        with TestClient(app) as client:
            response = client.post(
                "/v1/location-season",
                json={"latitude": float(raw_latitude), "longitude": float(raw_longitude)},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.text
    assert raw_latitude not in body
    assert raw_longitude not in body
    assert raw_latitude not in gbif.geometry
    assert raw_longitude not in gbif.geometry
    assert len(response.json()["observations"]["calendar"]) == 12
    assert response.json()["location"]["coordinate_generalization_km"] == 25


def test_gps_location_is_returned_only_with_consent_flag():
    gbif = FakeGBIF()
    app.dependency_overrides[get_gbif_client] = lambda: gbif
    try:
        with TestClient(app) as client:
            response = client.post(
                "/v1/location-season",
                json={
                    "latitude": -23.512345,
                    "longitude": -46.612345,
                    "location_source": "gps",
                    "gps_consent": True,
                },
            )
            rejected = client.post(
                "/v1/location-season",
                json={"latitude": -23.512345, "longitude": -46.612345, "location_source": "gps"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["location"]["input_type"] == "gps"
    assert rejected.status_code == 422


def test_no_data_is_distinct_from_upstream_failure():
    gbif = FakeGBIF(search_result=occurrence_response(count=0))
    app.dependency_overrides[get_gbif_client] = lambda: gbif
    try:
        with TestClient(app) as client:
            response = client.post(
                "/v1/location-season",
                json={"latitude": 0, "longitude": 0},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["status"] == "no_data"


def test_taxonomy_failure_returns_partial_occurrence_result():
    gbif = FakeGBIF(fail_taxonomy=True)
    app.dependency_overrides[get_gbif_client] = lambda: gbif
    try:
        with TestClient(app) as client:
            response = client.post(
                "/v1/location-season",
                json={"latitude": 0, "longitude": 0},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["status"] == "partial"
    assert response.json()["observations"]["sample_size"] == 3
    assert response.json()["species"][0]["scientific_name"] is None


def test_partial_taxonomy_rate_limit_includes_retry_after():
    gbif = FakeGBIF(taxonomy_error=UpstreamRateLimited("15"))
    app.dependency_overrides[get_gbif_client] = lambda: gbif
    try:
        with TestClient(app) as client:
            response = client.post(
                "/v1/location-season",
                json={"latitude": 0, "longitude": 0},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["status"] == "partial"
    assert response.headers["Retry-After"] == "15"


def test_rate_limited_upstream_is_sanitized_and_retry_after_is_preserved(caplog):
    raw_latitude = "-23.512345"
    raw_longitude = "-46.612345"
    gbif = FakeGBIF(search_error=UpstreamRateLimited("30"))
    app.dependency_overrides[get_gbif_client] = lambda: gbif
    try:
        with TestClient(app) as client:
            with caplog.at_level(logging.INFO):
                response = client.post(
                    "/v1/location-season",
                    json={"latitude": float(raw_latitude), "longitude": float(raw_longitude)},
                )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "30"
    assert raw_latitude not in response.text
    assert raw_longitude not in response.text
    assert all(raw_latitude not in record.getMessage() for record in caplog.records)
    assert all(raw_longitude not in record.getMessage() for record in caplog.records)


def test_city_query_uses_geocoder_and_includes_openstreetmap_attribution():
    gbif = FakeGBIF()
    app.dependency_overrides[get_gbif_client] = lambda: gbif
    app.dependency_overrides[get_geocoder] = lambda: FakeGeocoder()
    try:
        with TestClient(app) as client:
            response = client.post("/v1/location-season", json={"place": "São Paulo"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["location"]["label"] == "São Paulo, Brasil"
    assert body["location"]["attribution"] == "© OpenStreetMap contributors"


def test_city_geocoder_rate_limit_is_forwarded_without_retrying():
    app.dependency_overrides[get_geocoder] = lambda: RateLimitedGeocoder()
    try:
        with TestClient(app) as client:
            response = client.post("/v1/location-season", json={"place": "São Paulo"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "2"


def test_species_detail_returns_backbone_source_and_synonyms():
    gbif = FakeGBIF()
    app.dependency_overrides[get_gbif_client] = lambda: gbif
    try:
        with TestClient(app) as client:
            response = client.get("/v1/species/10886629")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["taxon"]["canonical_name"] == "Trichonephila clavipes"
    assert body["synonyms"][0]["canonical_name"] == "Aranea clavipes"
    assert body["source"]["license"] == "CC BY 4.0"


def test_partial_synonyms_rate_limit_includes_retry_after():
    gbif = FakeGBIF(synonym_error=UpstreamRateLimited("20"))
    app.dependency_overrides[get_gbif_client] = lambda: gbif
    try:
        with TestClient(app) as client:
            response = client.get("/v1/species/10886629")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["status"] == "partial"
    assert response.headers["Retry-After"] == "20"


def test_species_detail_returns_404_for_unknown_gbif_key():
    gbif = FakeGBIF()
    app.dependency_overrides[get_gbif_client] = lambda: gbif
    try:
        with TestClient(app) as client:
            response = client.get("/v1/species/999999999")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "taxon_not_found"


def test_species_detail_rejects_taxa_outside_araneae():
    gbif = FakeGBIF()
    app.dependency_overrides[get_gbif_client] = lambda: gbif
    try:
        with TestClient(app) as client:
            response = client.get("/v1/species/1")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "taxon_not_spider"
