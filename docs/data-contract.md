# India data contract v2

Use [India](../manifests/india.json) and its [reserved test list](../manifests/india-test.json). Each artifact in [assets.json](../manifests/assets.json) has a relative path, byte count, SHA-256, source and rights. A null date is unknown. Annual products use a year. The [source inventory](../manifests/sources.json) pins unmodified downloads. The `derived_from` field identifies the source of each filtered or cropped file.

Pair by event and tile ID using published split rows. The STAC source record supplies a WGS84 bounding box in west, south, east, north order. Reject overlap above 1e-10 degrees on both axes. The original Phase 0 working set and the app keep only metadata for the India spatial test set. The [Phase 7 evaluation](india-v3.md) reads a separate local copy of the test pairs after freezing models and thresholds. Sen1Floods11 has a single India event so spatial testing cannot measure generalisation to a different flood.

| Input | Encoding | Interpretation |
| --- | --- | --- |
| S1Hand and S1Weak | 512 × 512 EPSG:4326 float32 VV then VH | Sentinel-1 GRD in dB. Both bands must be finite and unmasked. Weak collection imagery provides context only. |
| LabelHand | One aligned band | −1 ignored, 0 non-water, 1 water |
| JRCWaterHand | Aligned binary | Comparison only. Reference year unclear. |
| JRC 2015 VER4-0 | Assam crop 92.62–92.96°E, 26.25–26.73°N | 0 unknown, 1 non-water, 2 seasonal, 3 permanent |

Use nearest-neighbour sampling for categorical coverage with source and destination no-data set to 0. Keep radar, reference and label validity separate. Pixel counts on a geographic grid are not square metres. See the [policy record](decisions.md).

The [radar analysis grid](radar.md#analysis-grid-and-downloads) uses bilinear sampling for continuous dB values and nearest-neighbour sampling for classes. The Phase 5 exports reserve 255 for unavailable categorical values so that class 0 can represent valid non-water or missing JRC observations according to the layer.

Phase 5.1 keeps the original inventory intact. Pinned Sentinel-1 RTC gamma-zero observations and Sen1Floods11 sigma-zero observations have separate thresholds. JRC fallback uses only the preceding five years. The two pinned Nagaon scenes also use agreement between two earlier radar estimates where JRC is absent. The optional S2IndexLabelWeak pairs are for training only and use −1 for ignored cells. See [additional sources](datasets.md#phase-51-additions).

The initial road probe checks paths inside a bounded XML extract, retaining local roads through primary roads. It excludes explicit no/private access and respects one-way tags. The closure key includes the way and both node IDs. Missing turns, omitted roads, clipping and unverified entrances can affect results.

## Sources

- Bonafilia, Tellman, Anderson and Issenberg, [Sen1Floods11](https://github.com/cloudtostreet/Sen1Floods11), CVPR Workshops 2020. The local collection declares proprietary licensing. Keep imagery local pending redistribution clearance.
- EC JRC and Google, [Global Surface Water](https://global-surface-water.appspot.com/download), Copernicus. See the [annual class table](https://developers.google.com/earth-engine/datasets/catalog/JRC_GSW1_4_YearlyHistory).
- © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) under [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). The local derived map extract retains the same licence.

The [local checkpoints](models.md) were trained on Assam inputs. Keep the imagery and weights local pending redistribution clearance. Planning simulation • road closures are assumptions.
