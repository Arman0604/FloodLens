# FloodLens AI

FloodLens helps you explore how flooding could affect roads and access to hospitals, and provides both the shortest and safest paths between places. It compares Sentinel-1 satellite radar with a pre-flood water map, estimates which roads overlap possible new water, and lets you simulate closures to see who would need a detour.

**Live demo:** https://floodlens-beryl.vercel.app/

Explore **Nagaon, Assam (2016)** or **Canning, West Bengal (2020)**, or upload imagery for a custom study.

> FloodLens is a planning simulator. Satellite observations and mapped roads cannot confirm current road conditions, flood depth or safe passage.

## Start the demo

Install [Python 3.12](https://www.python.org/downloads/), [uv](https://docs.astral.sh/uv/getting-started/installation/) and [Node.js 24 with npm](https://nodejs.org/). No API key or GPU is required.

1. Open a terminal in the FloodLens folder containing `manage.py`.
2. Run these commands in order. The first needs internet access to install dependencies and build the website.

   ```sh
   python manage.py bootstrap
   python manage.py demo
   ```

3. Leave the terminal open and visit **[http://localhost:8000](http://localhost:8000/)**. Select **Get Started** and choose a study.

**Try it first.** Open Assam, select two places on the Study Map and start with **No closures**. Click a road along the route, close that segment and compare the distance and connectivity. Select **Reset** to reopen it.

To stop the demo, press **Ctrl+C**. Next time, run only `python manage.py demo`. If ports 8000 or 8001 are busy, run `python manage.py demo --port 8010` and visit [localhost:8010](http://localhost:8010/). The demo needs two consecutive ports.

### What comes with a fresh checkout?

The bundled OpenStreetMap road networks support map exploration, shortest routes and simulated closures. Radar imagery, saved analyses and trained model weights are stored separately. Bootstrap installs the software and leaves these datasets and checkpoints for you to supply.

- **Historical flood analysis** requires the local imagery and reference files. See the [dataset catalogue](docs/datasets.md), [Assam preparation guide](docs/radar.md#reproduce-the-expanded-data) and [West Bengal guide](docs/canning.md).
- **Custom analysis** can use the built-in threshold detector with your own files. Open [Create a custom study](http://localhost:8000/#studies), choose the files and click **Validate & create study**.
- **Trained detectors and the full stress comparison** require the matching checkpoints in `data/models/`. See the [model guide](docs/models.md) and [advanced model instructions](docs/india-v3.md).

## Six main features

| Feature | What you can do |
| --- | --- |
| Study Map | Search roads and places, inspect crossings and explore the whole area or a neighbourhood. |
| Route planner | Choose any two linked places. Compare the shortest route with flood-aware and safest options when radar coverage permits. |
| Radar analysis | Compare seven detectors on the same scene and distinguish prior water, possible new water and unknown areas. |
| Road impact and hospital access | Compare 20% and 40% road exposure thresholds, simulate closures and see which trips become longer or disconnected. |
| Stress tests | Check how missing pixels, lower resolution and a one-pixel shift affect water, road and hospital-access estimates. |
| Custom studies | Upload GeoTIFFs to open a temporary study with the detected place, country and date. If no hospital links to the road network, the app explains why hospital results are unavailable. |

### Upload your own study

| Input | What to provide |
| --- | --- |
| Radar imagery | Sentinel-1 RTC gamma0 GeoTIFF, two float32 bands named VV then VH, in dB, approximately 10 m per pixel. Include the acquisition date in metadata or as YYYYMMDD in the filename. |
| Pre-flood water reference | A single-band uint8 GeoTIFF showing water before the event. |
| Optional comparison mask | A single-band uint8 GeoTIFF showing water on the radar date. |

Both water files must match the radar grid and use 0 for land, 1 for water and 255 for unknown. Each file can contain up to 16 million pixels and occupy up to 64 MiB. Errors appear on the upload page.

If map data is unavailable locally, the import sends the map centre and bounds to OpenStreetMap services for location and road data. Your GeoTIFFs stay on your computer. A comparison mask can measure agreement, but a proxy mask cannot establish independent accuracy. See the [custom study guide](docs/custom.md) for details.

## How it works

```mermaid
flowchart TD
    UI["Browser · React and Leaflet"] <--> API["FastAPI · study and route requests"]
    API <--> DB[("SQLite · studies, scenarios and jobs")]
    DB <--> Worker["Python background worker"]
    Radar["Radar and pre-flood GeoTIFFs"] --> Worker
    Worker --> Masks["Water and change maps"]
    Masks --> Impact["Measure road exposure"]
    OSM["OpenStreetMap roads and places"] --> Graph["Directed road network"]
    Graph --> Impact
    Graph --> Routes["Route and hospital access calculations"]
    Impact --> Routes
    Routes --> API
```

The worker aligns the radar and reference maps on a 10 m grid. FloodLens measures how much of each road overlaps possible new water. You can then test closures and compare routes. A flagged road stays open until a scenario closes it.

Each study has its own database and results. The demo serves Assam on port 8000 and West Bengal on 8001 by default. Custom studies open on a temporary local port. FloodLens keeps no upload history. To repeat an analysis later, upload the original files again on the [study selector](http://localhost:8000/#studies).

## Technology stack

| Layer | Tools | Purpose |
| --- | --- | --- |
| Website | React, TypeScript, Vite, Leaflet | Interactive maps, controls and comparison tables |
| API | Python 3.12, FastAPI, Pydantic, Uvicorn | Validate inputs and serve study results |
| Geospatial processing | Rasterio, NumPy, PyProj, Shapely | Align satellite images and measure road overlap |
| Routing | NetworkX and Python graph algorithms | Model one-way streets, closures and access |
| Water detection | PyTorch and a VV/VH threshold detector | Run six trained models and a baseline on CPU |
| Storage | SQLite, GeoTIFF, GeoJSON, GraphML | Save jobs, raster outputs, map layers and road networks |

## Developer reference

| Path | Contents |
| --- | --- |
| `apps/web/` | Website and browser tests |
| `backend/floodlens/` | API, study preparation, routing, radar, models and stress tests |
| `manifests/` | Required dataset metadata, checksums and model settings |
| `contracts/` | [OpenAPI specification](contracts/openapi.json) |
| `tools/` and `docs/` | Data preparation scripts and detailed guides |
| `data/local/` | Local databases and generated study data, excluded from Git |

| Command | Purpose |
| --- | --- |
| `npm --prefix apps/web run build` | Rebuild the website after editing it |
| `python manage.py test` | Run Python and frontend tests |
| `python manage.py check` | Run linting, type checks, the build and tests |
| `python manage.py contract` | Regenerate the API specification and TypeScript types |
| `python manage.py stress` | Compare detectors on the prepared Nagaon scenes |
| `python manage.py regression` | Replay a saved stress comparison |

Check [API health](http://localhost:8000/api/v1/health) while the demo is running. For deeper explanations, see [routing](docs/routing.md), [road impact](docs/impact.md), [stress tests](docs/experiments.md) and [map credits](backend/floodlens/data/NOTICE.md).

## Separate Phase 0 data check

The working data is excluded from Git. For a full replay, copy the 19 original files listed in [sources.json](manifests/sources.json) with relative paths preserved. The preparation script filters shared metadata and clips the JRC raster into the India-only [working set](manifests/assets.json). If you already have this working set, run just the final validation command. Keep the original OSM snapshot because the live endpoint changes.

The optional data audit uses its own environment at the project root. Skip the first two commands if it is already installed.

~~~powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r tools\requirements.txt
.\.venv\Scripts\python.exe tools\india_inputs.py
.\.venv\Scripts\python.exe tools\validate_data.py
~~~

The India audit checks 19 files, six radar chips, 14 held-out footprints and a simulated closure. It runs independently of the web app. To add full Nagaon scenes and multi-year references after this step, follow [Phase 5.1 preparation](docs/radar.md#reproduce-the-expanded-data). The road map and scenarios work without those rasters.
