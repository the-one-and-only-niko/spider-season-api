from datetime import datetime, timezone


MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
FACET_LIMIT = 1000
GBIF_OCCURRENCE_API = "https://techdocs.gbif.org/en/openapi/v1/occurrence"
GBIF_DATA_USER_AGREEMENT = "https://www.gbif.org/terms/data-user"
GBIF_CITATION_GUIDELINES = "https://www.gbif.org/citation-guidelines"
GBIF_BACKBONE_DATASET_KEY = "d7dddbf4-2cf0-4f39-9b2a-bb099caae36c"
GBIF_BACKBONE_DOI = "https://doi.org/10.15468/39omei"


def _facets_by_field(payload):
    facets = {}
    for facet in payload.get("facets", []) or []:
        field = str(facet.get("field", "")).upper()
        if field:
            facets[field] = facet.get("counts", []) or []
    return facets


def _count_map(items):
    counts = {}
    for item in items:
        try:
            key = int(item.get("name"))
            count = max(0, int(item.get("count", 0)))
        except (TypeError, ValueError, AttributeError):
            continue
        counts[key] = count
    return counts


def _name_count_map(items):
    counts = []
    for item in items:
        try:
            name = str(item.get("name", "")).strip()
            count = max(0, int(item.get("count", 0)))
        except (TypeError, ValueError, AttributeError):
            continue
        if name:
            counts.append((name, count))
    return counts


def _timestamp(value):
    if value:
        return value
    return datetime.now(timezone.utc).isoformat()


def build_season_response(
    occurrence_payload,
    location,
    species_details,
    taxonomy_failures=(),
    queried_at=None,
):
    """Turn GBIF aggregate facets into a clear, non-biological monthly summary."""
    facets = _facets_by_field(occurrence_payload)
    raw_sample_size = occurrence_payload.get("count", 0)
    try:
        sample_size = max(0, int(raw_sample_size))
    except (TypeError, ValueError):
        sample_size = 0

    month_counts = _count_map(facets.get("MONTH", []))
    calendar = [
        {
            "month": month,
            "month_name": MONTH_NAMES[month - 1],
            "published_occurrence_records": month_counts.get(month, 0),
        }
        for month in range(1, 13)
    ]
    monthly_dated_record_count = sum(month["published_occurrence_records"] for month in calendar)
    peak_months = []
    if monthly_dated_record_count:
        maximum = max(month["published_occurrence_records"] for month in calendar)
        peak_months = [
            month["month"]
            for month in calendar
            if month["published_occurrence_records"] == maximum
        ]
    peak_label = (
        "most_published_occurrence_records"
        if monthly_dated_record_count
        else "no_dated_records"
    )

    years = sorted(
        year for year in _count_map(facets.get("YEAR", [])).keys() if 1000 <= year <= 9999
    )
    species_counts = sorted(
        _name_count_map(facets.get("SPECIES_KEY", [])),
        key=lambda item: (-item[1], item[0]),
    )
    dataset_counts = sorted(
        _name_count_map(facets.get("DATASET_KEY", [])),
        key=lambda item: (-item[1], item[0]),
    )

    species = []
    for raw_key, record_count in species_counts[:5]:
        try:
            key = int(raw_key)
        except ValueError:
            continue
        taxon = species_details.get(key)
        species.append(
            {
                "gbif_key": key,
                "scientific_name": (
                    taxon.get("canonicalName") or taxon.get("scientificName")
                    if isinstance(taxon, dict)
                    else None
                ),
                "vernacular_name": (
                    taxon.get("vernacularName") if isinstance(taxon, dict) else None
                ),
                "rank": taxon.get("rank") if isinstance(taxon, dict) else None,
                "taxonomic_status": (
                    taxon.get("taxonomicStatus") if isinstance(taxon, dict) else None
                ),
                "published_occurrence_records": record_count,
                "source_url": "https://www.gbif.org/species/{}".format(key),
            }
        )

    source_datasets = [
        {
            "dataset_key": key,
            "published_occurrence_records": count,
            "url": "https://www.gbif.org/dataset/{}".format(key),
        }
        for key, count in dataset_counts[:FACET_LIMIT]
    ]
    required_facets = {"MONTH", "YEAR", "SPECIES_KEY", "DATASET_KEY"}
    missing_facets = sorted(required_facets.difference(facets.keys()))
    facet_capped = {
        "species": len(species_counts) >= FACET_LIMIT,
        "datasets": len(dataset_counts) >= FACET_LIMIT,
        "years": len(years) >= FACET_LIMIT,
    }
    failures = set(taxonomy_failures)
    taxonomy_partial = bool(failures)
    coverage_partial = bool(missing_facets or any(facet_capped.values()))
    status = "no_data" if sample_size == 0 else (
        "partial" if taxonomy_partial or coverage_partial else "complete"
    )

    interpretation = (
        "No matching GBIF records were returned; this does not mean spiders are absent."
        if sample_size == 0
        else (
            "Counts are records published to GBIF, not individual spiders or a measure of "
            "abundance, activity, encounter probability, migration, or reproduction."
        )
    )
    return {
        "status": status,
        "queried_at": _timestamp(queried_at),
        "location": dict(location),
        "observations": {
            "source": "GBIF",
            "taxon_key": 1496,
            "basis_of_record": "HUMAN_OBSERVATION",
            "sample_size": sample_size,
            "monthly_dated_record_count": monthly_dated_record_count,
            "calendar": calendar,
            "month_source": "GBIF-published event month",
            "timezone_policy": "No time-zone shift is applied",
            "peak_months": peak_months,
            "peak_label": peak_label,
            "coverage": {
                "years_with_records": len(years),
                "first_year": years[0] if years else None,
                "last_year": years[-1] if years else None,
                "taxonomic_species_keys_returned": len(species_counts),
                "source_dataset_keys_returned": len(dataset_counts),
                "missing_facets": missing_facets,
                "facet_capped": facet_capped,
            },
            "interpretation": interpretation,
        },
        "species": species,
        "seasonal_evidence": {
            "status": "not_integrated",
            "direct_reproductive_or_dispersal_evidence": [],
            "message": (
                "No direct reproductive or dispersal evidence source is integrated. "
                "Occurrence-record counts alone do not establish these events."
            ),
        },
        "source_provenance": {
            "provider": "GBIF",
            "occurrence_api": GBIF_OCCURRENCE_API,
            "data_user_agreement": GBIF_DATA_USER_AGREEMENT,
            "citation_guidelines": GBIF_CITATION_GUIDELINES,
            "included_occurrence_licenses": ["CC0 1.0", "CC BY 4.0"],
            "excluded_occurrence_licenses": ["CC BY-NC 4.0", "unknown or missing"],
            "taxonomy_source": {
                "provider": "GBIF Backbone Taxonomy",
                "dataset_key": GBIF_BACKBONE_DATASET_KEY,
                "doi": GBIF_BACKBONE_DOI,
                "license": "CC BY 4.0",
                "license_url": "https://creativecommons.org/licenses/by/4.0/",
                "url": "https://www.gbif.org/dataset/{}".format(GBIF_BACKBONE_DATASET_KEY),
            },
            "source_datasets": source_datasets,
            "dataset_attribution_complete": not facet_capped["datasets"],
            "citation_note": (
                "Dataset identifiers are included for publisher attribution; use each linked "
                "GBIF dataset page for its citation and DOI."
            ),
        },
        "limitations": [
            "Monthly values count published GBIF human-observation records, not spiders.",
            "A zero count means no matching records were returned, not that spiders are absent.",
            "Observation-record peaks do not establish abundance, activity, migration, or reproduction.",
            "Direct seasonal evidence, habitat, medical guidance, and conservation assessments are not integrated.",
            "Raw occurrence records are not returned or retained by this service.",
        ],
    }
