# Assam data readiness

**Nagaon, Assam, India** is the active study. The [19 original downloads](../manifests/sources.json) total 51,276,908 bytes. The [India working set](../manifests/assets.json) contains 19 files totalling 16,947,016 bytes.

Planning simulation • road closures are assumptions

## Phase 5.1 · Expanded local inputs

The [expanded radar analysis](radar.md) adds full scenes for 12 August 2016 and 18 June 2022, four earlier passes, two calibration windows and annual JRC inputs for 2011–2021. The original audit below applies only to the Phase 0 dataset. Its 14 reserved test footprints were excluded from fitting and later scored in the [Phase 7 spatial test](india-v3.md).

## 12 August 2016 · Sen1Floods11 India

Each chip has 262,144 valid radar cells. The 2015 reference covers only part of each chip. The table counts known JRC classes 1–3 at radar pixel centres. Class 0 stays unknown.

| Use | Chip | Usable labels | Water labels | Known JRC 2015 | Permanent JRC 2015 |
| --- | --- | ---: | ---: | ---: | ---: |
| Train | India_285297 | 245,042 | 36,006 | 26,023 | 0 |
| Train | India_773682 | 252,793 | 30,959 | 7,850 | 0 |
| Validation | India_1018317 | 196,977 | 150,710 | 212,670 | 33,817 |
| Context | India_5575237 | — | — | 34,339 | 0 |
| Context | India_627783 | — | — | 27,017 | 0 |
| Context | India_3227107 | — | — | 5,092 | 0 |

No context labels are used. Only India_285297 and the three context footprints intersect the road area. They cover parts of the south and west. **The hospital and central Nagaon lie outside these radar chips.** Lack of coverage cannot imply dry roads.

The published India test subset has 14 chips. Only their footprints and IDs were checked. No selected footprints overlap. These are spatial holdouts from the same event. There is no accuracy claim.

## Road feasibility

A 21 December 2026 OpenStreetMap extract contains Daccapatty and B.P. Civil Hospital. The mapped hospital point lies about 6 m from road node 9919169685. No verified entrance was found. Daccapatty is about 32 m from node 12578922106.

The preliminary check retained 6,483 road nodes and 1,014 junctions. Removing both directions of way 1082320811 between nodes 9919169682 and 9919169683 breaks the previously connected pair within the extract. This is a simulated access change on a later road snapshot. The preliminary filter is separate from the Phase 2 network policy.

Budget about 1 GiB each for disk and RAM for the data check, excluding older archives and training. Keep the original raw files for exact replay. See the [data contract](data-contract.md).
