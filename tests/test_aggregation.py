from app.aggregation import build_season_response


def occurrence_response(count=5):
    return {
        "offset": 0,
        "limit": 0,
        "endOfRecords": False,
        "count": count,
        "results": [],
        "facets": [
            {
                "field": "MONTH",
                "counts": [{"name": "2", "count": 3}, {"name": "3", "count": 2}],
            },
            {
                "field": "YEAR",
                "counts": [{"name": "2024", "count": 3}, {"name": "2025", "count": 2}],
            },
            {"field": "SPECIES_KEY", "counts": [{"name": "10886629", "count": 5}]},
            {"field": "DATASET_KEY", "counts": [{"name": "dataset-1", "count": 5}]},
        ],
    }


def test_calendar_has_12_months_and_calls_peak_published_records():
    response = build_season_response(
        occurrence_response(),
        {"label": "São Paulo, Brasil", "input_type": "city", "radius_km": 25},
        {10886629: {"key": 10886629, "scientificName": "Trichonephila clavipes"}},
        queried_at="2026-12-16T20:00:00+00:00",
    )

    assert len(response["observations"]["calendar"]) == 12
    assert response["observations"]["calendar"][1] == {
        "month": 2,
        "month_name": "February",
        "published_occurrence_records": 3,
    }
    assert response["observations"]["sample_size"] == 5
    assert response["observations"]["monthly_dated_record_count"] == 5
    assert response["observations"]["peak_months"] == [2]
    assert response["observations"]["peak_label"] == "most_published_occurrence_records"
    assert response["observations"]["month_source"] == "GBIF-published event month"
    assert response["observations"]["timezone_policy"] == "No time-zone shift is applied"
    assert response["seasonal_evidence"]["status"] == "not_integrated"
    assert response["species"][0]["scientific_name"] == "Trichonephila clavipes"
    assert response["source_provenance"]["taxonomy_source"]["license"] == "CC BY 4.0"


def test_tied_peaks_keep_both_months_and_zero_months_are_explicit():
    data = occurrence_response()
    data["facets"][0]["counts"] = [
        {"name": "1", "count": 2},
        {"name": "12", "count": 2},
    ]
    response = build_season_response(
        data,
        {"label": "Generalized coordinate area", "input_type": "coordinates", "radius_km": 25},
        {},
        queried_at="2026-12-16T20:00:00+00:00",
    )

    assert response["observations"]["peak_months"] == [1, 12]
    assert response["observations"]["calendar"][1]["published_occurrence_records"] == 0


def test_no_data_says_records_were_not_returned_without_claiming_species_absence():
    response = build_season_response(
        {"count": 0, "results": [], "facets": []},
        {"label": "Generalized coordinate area", "input_type": "coordinates", "radius_km": 25},
        {},
        queried_at="2026-12-16T20:00:00+00:00",
    )

    assert response["status"] == "no_data"
    assert "does not mean spiders are absent" in response["observations"]["interpretation"]
    assert all(month["published_occurrence_records"] == 0 for month in response["observations"]["calendar"])


def test_taxonomy_failure_keeps_occurrence_counts_and_marks_partial():
    data = occurrence_response()
    response = build_season_response(
        data,
        {"label": "São Paulo, Brasil", "input_type": "city", "radius_km": 25},
        {10886629: None},
        taxonomy_failures=[10886629],
        queried_at="2026-12-16T20:00:00+00:00",
    )

    assert response["status"] == "partial"
    assert response["observations"]["sample_size"] == 5
    assert response["species"][0]["gbif_key"] == 10886629
    assert response["species"][0]["scientific_name"] is None


def test_source_dataset_ids_and_license_terms_are_visible():
    response = build_season_response(
        occurrence_response(),
        {"label": "São Paulo, Brasil", "input_type": "city", "radius_km": 25},
        {},
        queried_at="2026-12-16T20:00:00+00:00",
    )

    provenance = response["source_provenance"]
    assert provenance["provider"] == "GBIF"
    assert provenance["included_occurrence_licenses"] == ["CC0 1.0", "CC BY 4.0"]
    assert provenance["source_datasets"][0]["dataset_key"] == "dataset-1"
    assert provenance["source_datasets"][0]["url"] == "https://www.gbif.org/dataset/dataset-1"
