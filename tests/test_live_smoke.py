import os

import pytest
from fastapi.testclient import TestClient

from app.main import app


pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_LIVE_SMOKE") != "1",
    reason="Set RUN_LIVE_SMOKE=1 to query the public GBIF API",
)


def test_live_gbif_location_calendar_and_species_detail():
    with TestClient(app) as client:
        health = client.get("/health")
        season = client.post(
            "/v1/location-season",
            json={"place": "São Paulo, Brazil", "radius_km": 25},
        )

        assert health.status_code == 200
        assert season.status_code == 200, season.text
        season_data = season.json()
        assert season_data["observations"]["source"] == "GBIF"
        assert season_data["location"]["attribution"] == "© OpenStreetMap contributors"
        assert season_data["observations"]["sample_size"] > 0
        assert len(season_data["observations"]["calendar"]) == 12
        assert season_data["observations"]["monthly_dated_record_count"] > 0
        assert season_data["source_provenance"]["included_occurrence_licenses"] == [
            "CC0 1.0",
            "CC BY 4.0",
        ]
        assert season_data["species"]

        gbif_key = season_data["species"][0]["gbif_key"]
        detail = client.get("/v1/species/{}".format(gbif_key))
        no_data = client.post(
            "/v1/location-season",
            json={"latitude": 0, "longitude": 179.95, "radius_km": 25},
        )

    assert detail.status_code == 200, detail.text
    detail_data = detail.json()
    assert detail_data["taxon"]["gbif_key"] == gbif_key
    assert detail_data["source"]["provider"] == "GBIF Backbone Taxonomy"
    assert detail_data["source"]["license"] == "CC BY 4.0"
    assert no_data.status_code == 200, no_data.text
    assert no_data.json()["status"] == "no_data"
    assert "does not mean spiders are absent" in no_data.json()["observations"]["interpretation"]
