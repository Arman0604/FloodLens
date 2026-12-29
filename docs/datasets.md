# Nagaon and Assam datasets

## Phase 7 expanded hand labels

The [expanded inventory](../manifests/india-v3-inputs.json) lists direct download links and SHA-256 hashes for all 39 training and 14 validation pairs. Each pair contains Sentinel-1 VV/VH radar and a hand-labelled water mask. The [published partition files](../manifests/sources.json) include the full India split. The local app continues to use the original Nagaon subset. See the [v3 training and evaluation protocol](india-v3.md).

The [test inventory](../manifests/india-v3-test-inputs.json) lists the 14 held-out radar and label pairs for the frozen spatial evaluation. These files stay in a separate test folder and are excluded from training.

## Phase 7 calibration data

The [calibration inventory](../manifests/assam-calibration.json) lists the radar, S2IndexLabelWeak and matching RTC URLs and checksums for India_8495295, India_8739506 and India_1677419. These three additional Assam areas are reserved for threshold selection. The [preparation tool](../tools/assam_calibration.py) checks for geographic overlap before downloading and cropping inputs. See [model cards and reproduction](models.md).

## Phase 5.1 additions

- [Copernicus Sentinel-1 RTC](https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-1-rtc) supplies [12 August 2016](https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-1-rtc/items/S1A_IW_GRDH_1SDV_20160812T234651_20160812T234716_012574_013B43_rtc) and [18 June 2022](https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-1-rtc/items/S1A_IW_GRDH_1SDV_20220618T234718_20220618T234743_043724_05385D_rtc). The [RTC inventory](../manifests/assam-rtc.json) includes the earlier passes, calibration windows and original band URLs. The [download tool](../tools/assam_rtc.py) obtains temporary read URLs and extracts Assam windows.
- [JRC Yearly Classification](https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GSWE/YearlyClassification/) supplies prior water observations. The [reference inventory](../manifests/assam-reference.json) lists each source URL and checksum. Years 2011–2020 use VER4-0 and 2021 uses VER5-0. See the [water class definitions](https://developers.google.com/earth-engine/datasets/catalog/JRC_GSW1_4_YearlyHistory).
- [India_5575237](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/WeaklyLabeled/S2IndexLabelWeak/India_5575237_S2IndexLabelWeak.tif), [India_627783](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/WeaklyLabeled/S2IndexLabelWeak/India_627783_S2IndexLabelWeak.tif) and [India_3227107](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/WeaklyLabeled/S2IndexLabelWeak/India_3227107_S2IndexLabelWeak.tif) provide [optional weak labels](../manifests/assam-weak-train.json). These automatically generated masks are excluded from evaluation.

## Original India working set

[Sen1Floods11 India](https://github.com/cloudtostreet/Sen1Floods11) provides the 12 August 2016 radar data. S1Hand pairs with LabelHand. S1Weak is imagery only in the original set. The [India test list](../manifests/india-test.json) reserves 14 footprints. Only India rows from the global split tables are active.

- [catalog.zip](https://storage.googleapis.com/sen1floods11/v1.1/catalog.zip)
- [flood_train_data.csv](https://storage.googleapis.com/sen1floods11/v1.1/splits/flood_handlabeled/flood_train_data.csv)
- [flood_valid_data.csv](https://storage.googleapis.com/sen1floods11/v1.1/splits/flood_handlabeled/flood_valid_data.csv)
- [Sen1Floods11_Metadata.geojson](https://storage.googleapis.com/sen1floods11/v1.1/Sen1Floods11_Metadata.geojson)
- [flood_test_data.csv](https://storage.googleapis.com/sen1floods11/v1.1/splits/flood_handlabeled/flood_test_data.csv)
- [India_285297_S1Hand.tif](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/HandLabeled/S1Hand/India_285297_S1Hand.tif)
- [India_285297_LabelHand.tif](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/HandLabeled/LabelHand/India_285297_LabelHand.tif)
- [India_285297_JRCWaterHand.tif](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/HandLabeled/JRCWaterHand/India_285297_JRCWaterHand.tif)
- [India_773682_S1Hand.tif](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/HandLabeled/S1Hand/India_773682_S1Hand.tif)
- [India_773682_LabelHand.tif](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/HandLabeled/LabelHand/India_773682_LabelHand.tif)
- [India_773682_JRCWaterHand.tif](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/HandLabeled/JRCWaterHand/India_773682_JRCWaterHand.tif)
- [India_1018317_S1Hand.tif](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/HandLabeled/S1Hand/India_1018317_S1Hand.tif)
- [India_1018317_LabelHand.tif](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/HandLabeled/LabelHand/India_1018317_LabelHand.tif)
- [India_1018317_JRCWaterHand.tif](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/HandLabeled/JRCWaterHand/India_1018317_JRCWaterHand.tif)
- [India_5575237_S1Weak.tif](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/WeaklyLabeled/S1Weak/India_5575237_S1Weak.tif)
- [India_627783_S1Weak.tif](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/WeaklyLabeled/S1Weak/India_627783_S1Weak.tif)
- [India_3227107_S1Weak.tif](https://storage.googleapis.com/sen1floods11/v1.1/data/flood_events/WeaklyLabeled/S1Weak/India_3227107_S1Weak.tif)
- [yearlyClassification2015-0000200000-0001080000.tif](https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GSWE/YearlyClassification/VER4-0/tiles/yearlyClassification2015/yearlyClassification2015-0000200000-0001080000.tif)
- [nagaon.osm](https://api.openstreetmap.org/api/0.6/map?bbox=92.6650000,26.2624270,92.7693787,26.3600000)

Use the [bundled OSM snapshot](../backend/floodlens/data/NOTICE.md) for replay. The live URL changes. The [source inventory](../manifests/sources.json) records original download hashes and credits. The shared catalogue, three split tables, event metadata and regional JRC raster are stored in `data/sources/`. The [preparation script](../tools/india_inputs.py) creates Indian subsets in `data/raw/` alongside the 12 India imagery and label files and Nagaon XML. The [working inventory](../manifests/assets.json) pins those 19 files. See the [replay instructions](../README.md#separate-phase-0-data-check). See [coverage](data-readiness.md) and [class codes](data-contract.md).
