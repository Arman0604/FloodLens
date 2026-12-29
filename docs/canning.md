# Canning, West Bengal · May 2020

[Open the study selector](http://localhost:8000/#studies). The study covers Canning in South 24 Parganas. [DLR's Amphan activation](https://activations.zki.dlr.de/en/activations/items/ACT146/) includes a 25 May map for Canning. The map provided event context. FloodLens computes its own masks.

## Radar sources and processing

The following are Copernicus Sentinel-1 RTC item records on Microsoft Planetary Computer. [Pinned assets](../manifests/bengal-rtc.json) include band URLs, acquisition dates and local checksums.

- [2020-05-07 Sentinel-1 RTC](https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-1-rtc/items/S1A_IW_GRDH_1SDV_20200507T121229_20200507T121254_032459_03C246_rtc)
- [2020-05-19 Sentinel-1 RTC](https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-1-rtc/items/S1A_IW_GRDH_1SDV_20200519T121230_20200519T121255_032634_03C797_rtc)
- [2020-05-25 Sentinel-1 RTC](https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-1-rtc/items/S1B_IW_GRDH_1SDV_20200525T121151_20200525T121216_021738_029423_rtc)
- [2020-05-31 Sentinel-1 RTC](https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-1-rtc/items/S1A_IW_GRDH_1SDV_20200531T121231_20200531T121256_032809_03CCE0_rtc)

The pre-event pair is 7 and 19 May. The event and follow-up are 25 and 31 May. All use relative orbit 12. The pipeline crops the VV and VH gamma-zero bands, converts positive linear intensities to dB, and preserves missing cells. It processes a 10 m grid in UTM zone 45N. Both pre-event scans must agree under the frozen Assam gamma-zero threshold before a cell is treated as prior water or non-water. Disagreement stays unknown. Possible new water means detected water over a previously non-water cell with known reference.

The threshold detector and six Assam model checkpoints use the existing preprocessing, weights and operating thresholds. The 56 stress results cover two dates, seven detectors, and four conditions (original, mask, coarse, shift). For Bengal, the clean threshold mask is the comparison reference. A perfect original baseline score is self-agreement. No independent hand labels were used for Bengal and these measurements do not establish local accuracy.

## Geography and assumptions

The [road extract](../backend/floodlens/data/NOTICE.md) is from December 2026. The [vegetation layer](https://doi.org/10.5281/zenodo.7254221) is ESA WorldCover 2021 v200, tile N21E087, cropped and generalized under CC BY 4.0. Neither layer reconstructs conditions in 2020. The road network supports simulation, not live travel decisions. Impact measures water intersections along road centerlines. Whole segments are highlighted even when the overlap is partial.

| Region | Places |
| --- | --- |
| North-West | Matla Halt, Matla, Khas Kumarkhali |
| North-East | North junction, North riverside junction, East junction |
| South-West | Dighirpar, Kara Kati, Canning Sub-Divisional Hospital |
| South-East | Canning railway station, Nikarighata, Kathalberia |

The three North-East names are descriptive labels for real mapped road junctions. [Place IDs](../backend/floodlens/data/canning-places.json) are pinned. The hospital uses the centroid of [way 836678829](https://www.openstreetmap.org/way/836678829) linked to a road node 37.63 m away. The route endpoints use nearest road nodes within 160 m. Entrance access is unverified. [Closure presets](../manifests/bengal-routing.json) identify physical road segments and are simulations.

## Rebuild the Bengal inputs

The current workspace already contains the processed studies. For a rebuild use the repository root, the original archived OSM extract, the local Assam checkpoints and the bootstrapped backend environment. Stop the demo before seeding. The first two commands require internet access if their source files are missing.

```powershell
backend\.venv\Scripts\python.exe tools/bengal_rtc.py
backend\.venv\Scripts\python.exe tools/nagaon_vegetation.py --bengal
backend\.venv\Scripts\python.exe tools/bengal_reference.py
backend\.venv\Scripts\python.exe tools/seed_bengal.py
npm.cmd --prefix apps/web run build
python manage.py demo
```

The seed script skips completed full runs and generates a stress report if none exists. Local results live in `data/local/bengal`. The two historical studies have separate workers. Keep ports 8000 and 8001 available, or set a different consecutive pair with `python manage.py demo --port 8100`.
