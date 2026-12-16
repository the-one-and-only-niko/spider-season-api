import re

import pytest
from pydantic import ValidationError

from app.location import build_search_geometry, generalize_coordinates
from app.models import LocationQuery


def test_location_query_requires_a_place_or_complete_coordinate_pair():
    with pytest.raises(ValidationError):
        LocationQuery()
    with pytest.raises(ValidationError):
        LocationQuery(latitude=-23.5)
    with pytest.raises(ValidationError):
        LocationQuery(place="São Paulo", latitude=-23.5, longitude=-46.6)


def test_location_query_accepts_city_or_coordinates_and_defaults_to_25_km():
    city = LocationQuery(place="São Paulo")
    coords = LocationQuery(latitude=-23.5, longitude=-46.6)

    assert city.place == "São Paulo"
    assert city.radius_km == 25
    assert coords.radius_km == 25
    assert LocationQuery(latitude=0, longitude=0, radius_km=18).radius_km == 18


def test_gps_coordinates_require_an_explicit_consent_flag():
    with pytest.raises(ValidationError):
        LocationQuery(latitude=-23.5, longitude=-46.6, location_source="gps")

    request = LocationQuery(
        latitude=-23.5,
        longitude=-46.6,
        location_source="gps",
        gps_consent=True,
    )

    assert request.location_source == "gps"


@pytest.mark.parametrize(
    "payload",
    [
        {"latitude": 91, "longitude": 0},
        {"latitude": 0, "longitude": -181},
        {"latitude": 0, "longitude": 0, "radius_km": 0},
        {"latitude": 0, "longitude": 0, "radius_km": 17.9},
        {"latitude": 0, "longitude": 0, "radius_km": 51},
    ],
)
def test_location_query_rejects_out_of_range_values(payload):
    with pytest.raises(ValidationError):
        LocationQuery(**payload)


def test_generalized_geometry_does_not_encode_raw_coordinate_values():
    latitude, longitude = -23.512345, -46.612345
    coarse_lat, coarse_lon = generalize_coordinates(latitude, longitude)
    geometry = build_search_geometry(latitude, longitude, 25)

    assert coarse_lat != latitude
    assert coarse_lon != longitude
    assert "-23.512345" not in geometry
    assert "-46.612345" not in geometry
    assert geometry.startswith("POLYGON((")
    assert len(re.findall(r"-?\d+\.\d+ -?\d+\.\d+", geometry)) == 9


def test_search_geometry_splits_at_the_dateline_for_global_locations():
    geometry = build_search_geometry(0.0, 179.95, 25)

    assert geometry.startswith("MULTIPOLYGON((")
    longitudes = [float(pair.split()[0]) for pair in re.findall(r"-?\d+\.\d+ -?\d+\.\d+", geometry)]
    assert all(-180 <= longitude <= 180 for longitude in longitudes)
