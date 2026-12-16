from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx
from fastapi import Depends, FastAPI, HTTPException, Path, Request, Response

from app.aggregation import (
    GBIF_BACKBONE_DATASET_KEY,
    GBIF_BACKBONE_DOI,
    build_season_response,
)
from app.location import build_search_geometry
from app.models import LocationQuery
from app.services.gbif import (
    GBIFClient,
    UpstreamError,
    UpstreamNotFound,
    UpstreamRateLimited,
)
from app.services.geocoder import (
    GeocoderNotFound,
    GeocoderUnavailable,
    NominatimClient,
)


@asynccontextmanager
async def lifespan(application):
    async with httpx.AsyncClient(timeout=10.0) as http:
        application.state.gbif = GBIFClient(http)
        application.state.geocoder = NominatimClient(http)
        yield


app = FastAPI(
    title="Spider Season API",
    version="0.1.0",
    description=(
        "Read-only, source-backed monthly published spider observation-record counts. "
        "Clients must obtain explicit user consent before sending GPS coordinates."
    ),
    lifespan=lifespan,
)


def get_gbif_client(request: Request):
    return request.app.state.gbif


def get_geocoder(request: Request):
    return request.app.state.geocoder


def _retry_after_header(error):
    retry_after = getattr(error, "retry_after", None)
    if not retry_after:
        return None
    if retry_after.isdigit() and 0 <= int(retry_after) <= 86400:
        return retry_after
    try:
        parsedate_to_datetime(retry_after)
        return retry_after
    except (TypeError, ValueError, OverflowError):
        return None


def _upstream_http_error(error):
    headers = {}
    retry_after = _retry_after_header(error)
    if retry_after:
        headers["Retry-After"] = retry_after
    provider = getattr(error, "provider", "location")
    raise HTTPException(
        status_code=503,
        detail={"error": "upstream_unavailable", "provider": provider},
        headers=headers,
    )


def _species_source_url(gbif_key):
    return "https://www.gbif.org/species/{}".format(gbif_key)


def _species_taxon_payload(details):
    return {
        "gbif_key": details.get("key"),
        "scientific_name": details.get("scientificName"),
        "canonical_name": details.get("canonicalName"),
        "vernacular_name": details.get("vernacularName"),
        "authorship": details.get("authorship"),
        "rank": details.get("rank"),
        "taxonomic_status": details.get("taxonomicStatus"),
        "accepted_key": details.get("acceptedKey"),
        "accepted_name": details.get("accepted"),
        "classification": {
            rank: details.get(rank)
            for rank in ("kingdom", "phylum", "class", "order", "family", "genus", "species")
            if details.get(rank)
        },
        "gbif_source_taxon_key": details.get("sourceTaxonKey"),
        "source_url": _species_source_url(details.get("key")),
    }


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post(
    "/v1/location-season",
    summary="Monthly published spider observation records for a location",
    description=(
        "Read-only query. Send either a city/place or a coordinate pair. "
        "Before sending GPS coordinates, the caller must obtain explicit user consent. "
        "Input coordinates are generalized before the GBIF request and are not returned or logged."
    ),
)
async def location_season(
    query: LocationQuery,
    response: Response,
    gbif: GBIFClient = Depends(get_gbif_client),
    geocoder: NominatimClient = Depends(get_geocoder),
):
    if query.place is not None:
        try:
            place = await geocoder.resolve(query.place)
        except GeocoderNotFound:
            raise HTTPException(status_code=404, detail={"error": "place_not_found"})
        except GeocoderUnavailable as error:
            headers = {}
            retry_after = _retry_after_header(error)
            if retry_after:
                headers["Retry-After"] = retry_after
            raise HTTPException(
                status_code=503,
                detail={"error": "upstream_unavailable", "provider": "OpenStreetMap Nominatim"},
                headers=headers,
            )
        latitude, longitude = place.latitude, place.longitude
        location = {
            "label": place.label,
            "input_type": "city",
            "radius_km": query.radius_km,
            "query_area_description": "Search radius around a center generalized to a 25 km grid",
            "coordinate_generalization_km": 25,
            "query_area_generalized": True,
            "raw_coordinates_retained": False,
            "attribution": "© OpenStreetMap contributors",
            "attribution_url": "https://www.openstreetmap.org/copyright",
        }
    else:
        latitude, longitude = query.latitude, query.longitude
        location = {
            "label": "Generalized coordinate area",
            "input_type": query.location_source,
            "radius_km": query.radius_km,
            "query_area_description": "Search radius around a center generalized to a 25 km grid",
            "coordinate_generalization_km": 25,
            "query_area_generalized": True,
            "raw_coordinates_retained": False,
            "gps_consent_provided": query.gps_consent,
            "attribution": None,
            "attribution_url": None,
        }

    geometry = build_search_geometry(latitude, longitude, query.radius_km)
    try:
        occurrence_payload = await gbif.search_spider_records(geometry)
    except UpstreamError as error:
        _upstream_http_error(error)

    species_keys = []
    for facet in occurrence_payload.get("facets", []) or []:
        if str(facet.get("field", "")).upper() == "SPECIES_KEY":
            for item in facet.get("counts", []) or []:
                try:
                    key = int(item.get("name"))
                except (TypeError, ValueError, AttributeError):
                    continue
                if key > 0:
                    species_keys.append(key)
            break

    species_details = {}
    taxonomy_failures = []
    retry_after_values = []
    for key in species_keys[:5]:
        try:
            species_details[key] = await gbif.get_species(key)
        except UpstreamError as error:
            species_details[key] = None
            taxonomy_failures.append(key)
            retry_after = _retry_after_header(error)
            if retry_after:
                retry_after_values.append(retry_after)

    if retry_after_values:
        if all(value.isdigit() for value in retry_after_values):
            response.headers["Retry-After"] = str(max(int(value) for value in retry_after_values))
        else:
            response.headers["Retry-After"] = retry_after_values[0]

    return build_season_response(
        occurrence_payload,
        location,
        species_details,
        taxonomy_failures=taxonomy_failures,
        queried_at=datetime.now(timezone.utc).isoformat(),
    )


@app.get("/v1/species/{gbif_key}", summary="GBIF taxonomy details for a spider taxon")
async def species_detail(
    response: Response,
    gbif_key: int = Path(..., ge=1),
    gbif: GBIFClient = Depends(get_gbif_client),
):
    try:
        details = await gbif.get_species(gbif_key)
    except UpstreamNotFound:
        raise HTTPException(status_code=404, detail={"error": "taxon_not_found"})
    except UpstreamError as error:
        _upstream_http_error(error)
    if str(details.get("order", "")).casefold() != "araneae":
        raise HTTPException(status_code=404, detail={"error": "taxon_not_spider"})
    try:
        synonym_result = await gbif.get_synonyms(gbif_key)
        synonyms = [
            {
                "gbif_key": item.get("key"),
                "scientific_name": item.get("scientificName"),
                "canonical_name": item.get("canonicalName"),
                "rank": item.get("rank"),
                "taxonomic_status": item.get("taxonomicStatus"),
            }
            for item in synonym_result.get("results", []) or []
        ]
        synonyms_complete = bool(synonym_result.get("endOfRecords", False))
        status = "complete" if synonyms_complete else "partial"
    except UpstreamError as error:
        synonyms = []
        synonyms_complete = False
        status = "partial"
        retry_after = _retry_after_header(error)
        if retry_after:
            response.headers["Retry-After"] = retry_after

    return {
        "status": status,
        "queried_at": datetime.now(timezone.utc).isoformat(),
        "taxon": _species_taxon_payload(details),
        "synonyms": synonyms,
        "synonyms_complete": synonyms_complete,
        "source": {
            "provider": "GBIF Backbone Taxonomy",
            "dataset_key": details.get("datasetKey") or GBIF_BACKBONE_DATASET_KEY,
            "doi": GBIF_BACKBONE_DOI,
            "license": "CC BY 4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "url": "https://www.gbif.org/dataset/{}".format(
                details.get("datasetKey") or GBIF_BACKBONE_DATASET_KEY
            ),
        },
        "limitations": [
            "Taxonomic details are from the GBIF Backbone Taxonomy and may change over time.",
            "Habitat, medical guidance, conservation status, and direct seasonal evidence are not included.",
            "The source dataset license is separate from this API's code license.",
        ],
    }
