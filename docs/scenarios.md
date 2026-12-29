# Phase 4 · Road closures and hospital access

**Nagaon, Assam, India** · OpenStreetMap snapshot from 21 December 2026

This is a planning simulation. The hospital marker represents an unverified entrance. The full Nagaon scenes cover that point. Use [Impact](impact.md) to preview exposure and create a separate saved scenario. A simulated closure does not establish an actual road condition.

## Try a closure

1. Open [the dashboard](http://127.0.0.1:8000) and choose **No closures**. Keep Daccapatty and B.P. Civil Hospital selected.
2. Under **Road impact**, choose **Critical roads**. Select a road name to inspect its location. You can also click a road on the map or search for a segment ID.
3. Select **Close road segment**. The map marks the segment in red and updates the route, access matrix and isolation counts. **Reopenings** shows the effect of reopening each closed unit alone. Select **Reopen** to apply one change and recompute the others.
4. Choose **Save as** to name a copy. Every edit already creates a saved snapshot. Reopen a saved version from the **Scenario** list after refreshing. The map initially opens the no-closures preset.
5. **Undo** returns to the parent. **Reset** creates an open child while preserving history. Editing an older version starts a branch. The separate **Reset** control in the Layers panel only resets the map view.

Closing a physical segment blocks every recorded direction. A reviewed bridge group is one unit across all its segments. Nagaon has no verified bridge groups. Bridge tags alone do not justify grouping. The engine tests grouped crossings on separate synthetic data.

## Reproducible example

Use two consecutive segments of the hospital approach.

- A is `w1082320811.0.9919169682-9919169683`.
- B is `w1082320811.1.9919169683-9919169684`.

| Simulated state | Neighbourhoods reaching the hospital | Newly isolated from the main network | Benefit of reopening one segment |
| --- | ---: | ---: | --- |
| No closures | 8 | 0 | No closed segments |
| Close A | 0 | 0 | A restores 8 |
| Close A and B | 0 | 0 | Either alone restores 0 |
| Reopen A | 0 | 0 | B now restores 8 |
| Reopen B | 8 | 0 | No closed segments |

Three consecutive approach segments tie for the highest criticality score in the open study. Losing any one cuts the only mapped hospital approach. Each score refers to the same eight eligible origins. The [routing guide](routing.md) explains the two invalid snaps and one boundary exclusion.

## Interpreting the rankings

**Critical roads** ranks open units by the number of neighbourhoods that would lose their last hospital connection. **Reopenings** ranks closed units by how many would regain access to any hospital. Each neighbourhood counts once even if it reaches multiple hospitals. Ties use ascending unit ID. A zero score can still mean a longer trip or a dependency on another repair.

All candidates use the same endpoints, directed graph and closure policy. Roads with unknown evidence remain available in this distance-only comparison. The separate flood-aware route always enforces its strict filter. Editing or resetting the explicitly labelled synthetic fixture preserves that fixture's evidence. Reopening a road only removes the simulated closure.

**Do not add the scores.** The model omits repair costs, crew safety, feasibility and combined repair planning. Every change needs a fresh comparison.

## Implementation

The [ranking engine](../backend/floodlens/graph/ranking.py) reserves one bit for the unmodified snapshot and one for each candidate change. It propagates hospital reachability backwards along incoming arcs, retaining only the experiments in which each arc is open. The union at each node grows until no value changes. Differences at eligible origins give each score and affected origin list. This checks every unit, including zero-score units. Search and pagination only change the displayed rows.

[Scenario history](../backend/floodlens/graph/scenarios.py) stores the parent, action, original selection, canonical units, sorted physical closures, run, policy, seed, UTC creation time and graph digest. SQLite rejects updates and deletions of saved snapshots. The service checks the graph and scenario fingerprint before replay or ranking. The client uses the same fingerprint for routes, access and scores and discards superseded requests.

## Local API

All paths use `/api/v1`. See the [OpenAPI schema](../contracts/openapi.json).

- `GET /scenarios?study_id=nagaon-v1` lists presets, saved snapshots, endpoints and reviewed groups.
- `POST /scenarios` creates a snapshot. For manual edits send the parent ID and digest, graph digest, study version, action and the selected unit. Actions are `close`, `reopen`, `reset`, `save` or `snapshot`. The last accepts an explicit `closed_units` array. Overlapping group and segment inputs are canonicalised. The run is inherited.
- `GET /scenarios/{id}` loads a saved scenario. Its `/routes` and `/access` endpoints retain the Phase 3 contracts.
- `POST /scenarios/{id}/rank?scenario_digest={digest}` accepts `{"mode":"criticality"}` or `{"mode":"recovery"}`. The response field `gain` counts losses for criticality and gains for recovery. Every row includes affected origin IDs.
- Batches over 128 candidates return HTTP 202 with a job. Poll `GET /jobs/{id}`, then read `GET /scenarios/{id}/rank/{job_id}` for the matching snapshot. A matching completed job can be reused. Stale versions return HTTP 409.

The [browser test](../apps/web/tests/map.mjs) exercises scenario editing when `FLOODLENS_EDIT_TESTS=1`. Use a disposable local database for this check because it saves permanent snapshots.
