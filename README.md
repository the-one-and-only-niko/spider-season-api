# Spider Season API

Read-only API for monthly spider observation records published through GBIF, with GBIF taxonomy details. Monthly counts describe records, not spider abundance or activity.

## Run locally

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Open `http://127.0.0.1:8000/docs` for the API schema. The service binds to localhost and makes live requests to GBIF. It does not persist occurrence records, coordinates, or query history; a bounded one-hour city-name geocoder cache exists in process memory.

Run tests with `.venv/bin/python -m pytest -q`. For a live GBIF/Nominatim check, run `RUN_LIVE_SMOKE=1 .venv/bin/python -m pytest -q tests/test_live_smoke.py`.

## Endpoints

- `GET /health`
- `POST /v1/location-season` with `{"place":"São Paulo, Brazil"}`, manual coordinates, or GPS coordinates with explicit consent: `{"latitude":-23.55,"longitude":-46.63,"location_source":"gps","gps_consent":true}`
- `GET /v1/species/{gbif_key}` for GBIF taxonomy and synonyms

Location queries use a 25 km radius by default and accept 18–50 km. The radius is measured from a center generalized to an approximately 25 km grid, so it may be shifted by up to about 18 km from the input location. Coordinates are generalized before the GBIF request. Request bodies are not logged; input coordinates are not persisted or cached. A client must obtain explicit consent before sending GPS coordinates and set both `location_source` and `gps_consent` as shown above. Enter a city or region name for geocoding, not a street address or other personal information. City lookup uses [OpenStreetMap Nominatim](https://operations.osmfoundation.org/policies/nominatim/), limited to one request per second, with attribution shown in the response. Set `NOMINATIM_SEARCH_URL` to switch to a compatible replacement service.

The calendar counts GBIF `HUMAN_OBSERVATION` records with a published month and filters occurrence records to CC0 1.0 and CC BY 4.0. Results include dataset identifiers, sample size, years represented and explicit no-data status. Dataset attribution and licensing are independent from the code license; see the linked GBIF dataset pages and [GBIF data use agreement](https://www.gbif.org/terms/data-user). City lookup uses [OpenStreetMap data](https://www.openstreetmap.org/copyright) under ODbL. No occurrence records, images, or third-party datasets are bundled or redistributed.

Observation peaks are published-record peaks only. They do not establish abundance, encounter probability, migration, reproduction, or species absence. Direct reproductive and dispersal evidence, habitat, medical guidance, and conservation status are not integrated.

## Code license

The code is under the Prosperity Public License 3.0.0: free noncommercial use and a 30-day commercial trial are allowed. Continued commercial use requires a separately negotiated paid license; contact [contato@kolja.com.br](mailto:contato@kolja.com.br). This code license does not change the independent licenses or attribution requirements for GBIF and OpenStreetMap data.
