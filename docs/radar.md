# Radar analysis for Nagaon, Assam

Start the [local demo](../README.md#start-the-demo) and open [Radar](http://127.0.0.1:8000/#radar). Choose a completed run from **Scene history** or select a Nagaon date and **Validate and run**. Download the manifest and GeoTIFFs for analysis. To compare detectors on the original labelled tile, select `India_285297`.

The original samples come from the [India working set](../README.md#separate-phase-0-data-check). The [additional inputs](datasets.md#phase-51-additions) cover the whole study. The raw rasters are excluded from Git. Without local samples, use **Upload GeoTIFF**. If no suitable reference is installed, the worker still estimates water and marks all change as unknown.

## What the Assam samples show

Select **Review road impact** in the report to see [physical road exposure and hospital access](impact.md). This opens a preview and leaves your closures unchanged.

Each row is a separate run. Counts are 10 m grid cells within the same 1,125,820-cell study. Assessed cells have both valid radar and a pre-event reference. Water counts use all valid radar. Possible new water uses only assessed cells. Dates are UTC.

| Scene | Valid radar | Assessed | Water | Possible new water | Change unknown |
| --- | ---: | ---: | ---: | ---: | ---: |
| Nagaon 2016-08-12 | 1,125,820 | 997,733 | 312,160 | 210,078 | 128,087 |
| Nagaon 2022-06-18 | 1,125,820 | 1,002,689 | 346,039 | 248,125 | 123,131 |
| India_285297 | 233,912 | 23,700 | 73,703 | 13,782 | 1,102,120 |
| India_5575237 | 63,000 | 20,751 | 32,820 | 10,299 | 1,105,069 |
| India_627783 | 233,859 | 24,094 | 88,688 | 11,596 | 1,101,726 |
| India_3227107 | 63,075 | 1,457 | 3,974 | 385 | 1,124,363 |

Both Nagaon scenes have valid radar and reference at the mapped B.P. Civil Hospital point (OSM node 7153255125). The original four 2016 tiles miss that point. These estimates cannot establish historical road closures or hospital access. Road scenarios remain simulations on a 2026 map.

### How change coverage improved

The annual reference uses the most recent nonzero JRC class in the five preceding calendar years. This supplies 79,405 cells in 2016 and 83,102 cells in 2022 across the full study. Older observations may no longer reflect local conditions. Annual classes are resampled from a coarser grid.

Only the two pinned Nagaon scenes use additional radar references. Where the annual reference is missing, two earlier observations from orbit 77 must both be valid and agree. The passes on 9 January and 2 February 2016 add 918,328 cells. The passes on 1 January and 6 February 2022 add 919,587 cells. Disagreement or missing data leaves change unknown. The resulting assessment coverage is **88.62%** and **89.06%** respectively. Most of that coverage depends on the same detector used for the event. Agreement does not independently validate water. Seasonal water and changes in land cover can trigger false flood indications.

## Input requirements

- Upload a north-up, georeferenced Sentinel-1 GRD GeoTIFF covering part of the study. Use EPSG:4326 or EPSG:32646 with approximately 10 m pixels (8–12 m on both axes).
- Supply calibrated, terrain-corrected sigma-zero values in dB. The two float32 bands must have descriptions `VV` then `VH`, unit scales and zero offsets. Raw products are unsupported.
- Enter the acquisition date as `YYYY-MM-DD` from 2016 through 2022. Each year has a separate pre-event reference. Only the two listed dates have full local event imagery.
- For files outside the pinned catalogue, both band units must be `dB`. Include dataset tags `SENSOR=Sentinel-1`, `PROCESSING=GRD_sigma0_terrain_corrected` and `ACQUISITION_DATE=YYYY-MM-DD` matching the submitted date. These checks verify metadata only. The uploader is responsible for the underlying calibration. Known samples use the [catalogue](../manifests/assets.json) and file SHA-256 to verify provenance and date.
- Defaults are 64 MiB on disk, 16 million pixels per band and two bands. Set `FLOODLENS_MAX_BYTES`, `FLOODLENS_MAX_PIXELS` and `FLOODLENS_MAX_BANDS` before startup to change the limits. The profile still requires exactly two bands. Each side is capped at 16,384 pixels and each raster block at 4,194,304 pixels.
- The pinned Nagaon crops use RTC gamma-zero backscatter converted from positive linear power by 10 log10. Only exact matches to the RTC catalogue use the gamma-zero model. Arbitrary gamma-zero uploads are unsupported.

## Analysis grid and downloads

The worker reads local rasters in 256 × 256 windows. The Nagaon grid is 1,046 × 1,084 pixels in EPSG:32646 with upper-left corner (466540, 2915600) metres. Counts include only cells whose centres fall inside the study bounds. Continuous backscatter uses bilinear interpolation in dB. Categorical values use nearest-neighbour sampling. Byte rasters reserve 255 for no data.

| File | Interpretation |
| --- | --- |
| `radar.tif` | Aligned VV and VH, with NaN for invalid pairs |
| `valid.tif` | 1 for a finite, unmasked radar pair, 0 for missing radar inside the study |
| `reference.tif` | 0 missing, JRC 1 non-water, 2 seasonal, 3 permanent, prior radar 4 non-water, 5 water |
| `origin.tif` | 0 missing, 11–21 for the JRC year minus 2000, 100 for earlier radar agreement |
| `water.tif` | 1 when the dual-band score is at or below its threshold, 0 otherwise on valid radar |
| `new_water.tif` | 1 for estimated water on reference class 1, 2 or 4, 0 for other assessed cells, 255 if change is unknown |
| `unknown.tif` | 1 if either radar or reference is missing, 0 if both are available |
| `labels.tif` | Optional hand labels, 1 water, 0 non-water, 255 for ignored or missing labels |
| `preview.png` | Leaflet display in EPSG:3857, transparent outside valid radar. Use the metric GeoTIFFs for measurements. |
| `manifest.json` | Scene metadata, provenance, grid, counts, warnings and artifact checksums |

## Baseline and verification

The **Water detector** menu also provides [four U-Net checkpoints](models.md) and [two v3 models](india-v3.md). They produce an additional `probability.tif` layer on the same grid. The default remains the threshold baseline described below. The scene inventory exposes availability for each detector. A missing checkpoint disables the corresponding choice.

The [original detector](../manifests/vh-baseline.json) used VH ≤ −22.5 dB. The [new detector](../manifests/dual-baseline.json) averages VV and VH in dB over 5 × 5 neighbourhoods with finite pairs. The centre must be valid. Two-pixel margins prevent processing seams. The thresholds are −14.4 dB for sigma-zero and −12.9 dB for RTC gamma-zero. Calibration searches −45 to −5 dB in 0.1 dB steps, giving equal weight to water intersection over union (IoU) on `India_773682` and `India_1018317`. The lower threshold wins ties.

On `India_285297`, water IoU rose from **0.258 to 0.341** across the same 218,587 labelled cells. The 2016 RTC crop scored **0.335** against those labels. IoU on the water-heavy validation tile fell from 0.868 to 0.840 for sigma-zero. A trial fitting only that validation tile gave poor Nagaon results, motivating the two-tile approach. These are development comparisons. The Nagaon tile was inspected during development. The [Phase 7 spatial test](india-v3.md) subsequently used the 14 reserved tiles. No 2022 hand labels are available here. Water detection remains uncertain.

## Reproduce the expanded data

Prepare the [original inputs](../README.md#separate-phase-0-data-check) first. Stop the demo while rebuilding. From `backend/`, run the commands below with network access for the RTC crops and missing annual or weak-label files. They regenerate the local data and inventories. Compare the resulting file hashes against the supplied inventories before restarting the demo.

~~~sh
uv run --offline --frozen python ../tools/assam_rtc.py
uv run --offline --frozen python -m floodlens.radar.dual
uv run --offline --frozen python -m floodlens.radar.expand
uv run --offline --frozen pytest -q tests/test_phase_five.py
~~~

The [optional weak training set](../manifests/assam-weak-train.json) contains 697,534 usable cells from three aligned S1Weak and S2IndexLabelWeak pairs. These machine-generated labels are excluded from the scores above. The original Phase 5 runs remain accessible in scene history. Their manifests identify the VH model and 2015 reference, and they predate the origin layer.

## Local API and storage

All paths are relative to `/api/v1`. GET `/studies/nagaon-v1/scenes` lists sample IDs, per-sample dates in `sample_dates` and previous jobs. POST multipart form data to the same path with `acquired` and exactly one of `sample` (tile ID) or `radar` (binary file). Optionally supply `graph_sha256` to detect a stale study. Include Content-Length. The server allows 64 KiB for multipart overhead beyond the file limit.

An accepted request returns HTTP 202. Poll GET `/jobs/{id}` until completion, then fetch GET `/scenes/{id}` for the report and GET `/scenes/{id}/artifacts/{name}` for each download. A size limit returns 413, invalid scene metadata returns 422 and a stale study returns 409.

The default storage directory is `data/local/scenes/{id}/` beside the database, outside the web root. It contains `input.tif` and a subdirectory for each processing attempt. The worker rechecks input identity before processing. Keep the imagery local under the [data contract](data-contract.md#sources).
