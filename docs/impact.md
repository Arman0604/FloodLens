# Road exposure and hospital access in Nagaon

Open [Impact](http://127.0.0.1:8000/#impact) or select **Review road impact** in a completed [Radar](radar.md) report. A fresh installation needs at least one successful scene. The map shows the chosen scene over the local Assam road network. A water estimate cannot establish whether a particular road is passable.

## Review a simulation

1. Choose a dated radar scene and a starting scenario. The default has no closures. A saved manual closure stays in effect. The synthetic fixture belongs to a separate comparison and is excluded here.
2. Inspect the water overlay and road colours. Click a segment or choose a category and a segment sorted by exposed length. **Fit area** returns to the full study. **Evidence** downloads the complete road measurements and facility classifications.
3. Read the closure preview. Each ordinary flagged segment is a candidate. Select **Leave this candidate open** to omit one. An exposed bridge, tunnel or other tagged crossing requires an explicit decision before it is added. Existing closures can be reopened separately on the study map.
4. Compare access before and after the proposed changes. Switching the starting scenario, scene or exposure threshold resets unsaved choices. Saved scenarios remain unchanged.
5. **Apply as new scenario** saves a child of the starting scenario, including the radar decision record. **Open saved map** loads those closures into the routing and road impact tools. Use **Undo** to return to the parent. A preview with no new closures cannot be applied.

## Local results

The [Phase 7 comparison](models.md#nagaon-comparisons) applies the same policy to both U-Nets. Select the detector and date in **Radar scene** to inspect a particular result.

The following previews use the Phase 5.1 dual-band detector, the open road network and the default 20% exposure threshold. Each scene is separate. All lengths count a physical segment once across travel directions.

| Measure | 12 August 2016 | 18 June 2022 |
| --- | ---: | ---: |
| Possible new water | 21.0078 km² | 24.8125 km² |
| Unknown change | 12.8087 km² | 12.3131 km² |
| Flagged segments | 170 | 94 |
| Full length of flagged segments | 9.2386 km | 6.8939 km |
| Exposed length across all roads | 8.2069 km | 5.8458 km |
| Segments below minimum coverage | 471 | 513 |
| Crossings for review | 15 | 10 |
| Hospital points in possible new water | 0 of 1 | 0 of 1 |
| Eligible paths with unknown roads included | 8 of 8 | 8 of 8 |
| Eligible paths with unknown roads excluded | 8 of 8 | 8 of 8 |

B.P. Civil Hospital lies on an assessed, unflagged cell on both dates. Its entrance remains unverified. An unflagged point alone says nothing about roads leading to it. For example, the partial `India_285297` run leaves that point unknown. All eight origins have a modelled route when unknown segments are included and none have a route when they are excluded. The dashboard marks all eight **Uncertain**. No actual loss of access has been established.

The road snapshot dates from December 2026. The [detector comparison](radar.md#baseline-and-verification) shows limited agreement with hand labels and there are no independent 2022 water labels here. The results are exploratory planning estimates. Historical closures, road depths and real hospital journeys have not been verified.

## Measurement policy

The versioned `nagaon-impact-v1` policy uses a fixed 80% minimum coverage and a 20% minimum exposure fraction. A 40% setting is available for comparison. These are simulation assumptions checked against controlled geometries. No independently labelled road conditions were available for empirical threshold selection.

- The backend verifies the graph and the scene's change-mask checksum, CRS, affine transform, dimensions and counts. Code 1 means possible new water, 0 means another assessed cell and 255 means unavailable. Within the study each 10 m cell contributes 100 m². Areas exclude padding. The map preview is for display only.
- The [measurement code](../backend/floodlens/graph/exposure.py) projects physical lines into EPSG:32646 and uses a spatial index of observed raster blocks. It splits each line at pixel boundaries and assigns each piece by its midpoint. A point on a shared edge belongs to the cell to the east or south. Length outside observed cells stays in the denominator. Reverse arcs share one segment ID.
- Coverage equals assessed length divided by total length. Exposure equals exposed length divided by assessed length and is unavailable if nothing was assessed. A flagged road must meet both minimums. The total flagged length includes whole candidate roads. Exposed length includes every observed overlap, including short overlaps that fall below the threshold.
- A crossing with positive overlap goes into review even with low coverage. A low-coverage crossing appears in both the unknown and review counts. Review takes precedence for map colour. Ordinary permanent or prior water alone does not flag a bridge.
- Facility impact samples each unique mapped hospital point at its original coordinates. The routing comparison uses the separately validated node snaps, one-way rules and eligible origins. Both proposed views block inherited and selected closures. One view also blocks low-coverage segments and unresolved exposed crossings. A change in reachability means uncertain access. Distances may differ even when both views find a route.

## Reproducibility

The endpoints below are under `/api/v1`.

| Method and path | Result |
| --- | --- |
| GET `/scenes/{id}/impact?exposure_pct=20` | Per-segment measurements, classification, policy and aggregate metrics |
| POST `/scenes/{id}/impact/preview` | Send `measurement_id`, `parent_id`, `parent_digest`, `exposure_pct` and optional arrays `omit` and `reviewed`. Returns the proposed additions, access table and preview digest. |
| POST `/scenes/{id}/impact/apply` | Send the same selection with its `preview_digest`. The server recomputes the proposal and rejects changed inputs. |
| GET `/scenarios/{id}/impact` | Read the saved application decision, including scene, parent, thresholds, exclusions and reviewed crossings. |

The SQLite migration separates measurements from scenario decisions. Applying saves the child and decision record in one transaction. The normal routing view consumes the saved closures. Use Impact for the two unknown-road assumptions.

The [focused tests](../backend/tests/test_phase_six.py) cover synthetic geometry, facility deduplication, access bounds, evidence integrity and scenario replay. The [browser check](../apps/web/tests/impact.mjs) requires a disposable local database with the expanded Assam data because it saves a scenario.
