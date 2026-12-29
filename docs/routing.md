# Phase 3 · Hospital routes in Nagaon

Planning simulation • road closures are assumptions

Run `python manage.py demo` after [bootstrap](../README.md). Open [the local map](http://127.0.0.1:8000) and choose a neighbourhood and hospital. The map starts at Daccapatty and B.P. Civil Hospital. **Fit routes** returns to the comparison. **Layers** opens the map controls. **Routes** returns to the active comparison.

## Reproduce the scenarios

| Scenario ID | Daccapatty to hospital | Interpretation |
| --- | --- | --- |
| `open` | 796.781 m | The shortest route on the December 2026 road snapshot. The other route is 838.085 m. |
| `detour` | 838.085 m | Closing one link adds 41.304 m. |
| `approach` | No path | The closure removes access to the only mapped hospital for all eight eligible origins. All eight retain access to the main-network anchor. |
| `fixture` | 796.781 m shortest, 838.085 m flood-aware | Synthetic evidence flags a segment on the shortest route. The optional proximity objective selects a 912.671 m route with zero simulated band exposure. |

The last scenario uses [explicit synthetic values](../backend/floodlens/data/fixture-flag-v1.json) on the Nagaon geometry. Its 25 m radius and 80 m of assigned proximity are test assumptions. No water mask, model or historical observations were used. The flag tests a positive overlap of 0.00001 m before rounding. The proximity experiment minimises band exposure first and distance second. No independent backup exists for the selected primary because the mapped hospital approach has a single incoming segment.

The purple line is the current shortest route. Green dashes show the flood-aware route. Blue dashes show the optional alternative and orange dots identify an independent backup when available. Red marks a simulated closure. Expand **Road exclusions and shared crossings** to highlight common roads in gold. Each shared segment or reviewed crossing is removed alone to check whether a third path exists. A count of shared roads by itself cannot establish dependency.

## Data limits

The available Assam radar footprints date from 12 August 2016. The road network dates from 21 December 2026. The hospital is outside the available footprints. The endpoint is an unverified mapped point linked to a road node 6.06 m away. Route distances cover snapped road nodes only. There are no validated hospital entrances or measured road flood observations in this release. Real scenarios display **Flood analysis required**. These results cannot establish travel safety, road conditions or water depth.

The access table excludes Uriagaon and Morikolong because their nearest nodes exceed 100 m. Khutikatia is within the study boundary margin. This leaves eight eligible places out of eleven. Hospital access and main-network connectivity are separate indicators. Losing the last reachable hospital and losing a route to the fixed anchor each require a previously reachable destination under the same policy. Switch the fixture table to flood-aware criteria to apply the strict filter to both columns. A missing observation alone cannot establish loss of access.

## Implementation and replay

- The [adapter](../backend/floodlens/graph/adapter.py) verifies the frozen graph and layer digests. It orients each road along its keyed arc, preserves one-way and parallel edges and checks endpoint snaps. No connections are drawn across geometry gaps. A different graph needs a reviewed set of presets.
- The [solver](../backend/floodlens/graph/routing.py) uses integer millimetres and directed Dijkstra. Each view filters physical closures and reviewed crossing groups without mutating the graph. Missing, invalid, partial, positively flagged or unresolved evidence blocks strict routing. No bridge groups have been verified for Nagaon. The current bridge, tunnel and nonzero layer tags trigger crossing review. Names alone cannot resolve identity.
- The ordinary alternative uses one exclusion search per unique primary segment. The independent backup excludes every primary segment and reviewed crossing simultaneously. Ordinary junctions may be shared. Independence applies to the selected primary and mapped dependencies only. Both searches are exhaustive on this bounded study.
- The [access calculations](../backend/floodlens/graph/analysis.py) use reversed searches per hospital, a multi-source search for any hospital and a separate anchor search. Results are cached in memory by study and graph, preset, evidence content, run, band settings and policy. Route keys also include endpoints, objective and backup selection. The service rechecks artifact hashes before using a cached result.
- [Backend tests](../backend/tests/test_phase_three.py) use a separate synthetic network for reviewed bridge group G, alternate hospitals, and independent crossings. The fixture network stays out of the study catalogue.

## Read-only API

| Request | Purpose |
| --- | --- |
| `GET /api/v1/scenarios?study_id=nagaon-v1` | Available endpoints, exclusion reasons, scenario IDs and graph digest |
| `GET /api/v1/scenarios/open/routes?origin=n11132408209&hospital=n7153255125&objective=distance&backup=true` | Baseline, current, strict, alternative and backup results with oriented GeoJSON where available |
| `GET /api/v1/scenarios/fixture/routes?origin=n11132408209&hospital=n7153255125&objective=proximity&backup=true` | Synthetic band comparison |
| `GET /api/v1/scenarios/approach/access` | Access matrices and excluded places |

The [contract](../contracts/openapi.json) defines optional version checks. Stale versions return 409. Invalid parameters return 422. A valid query with an unreachable endpoint returns a reason and null distance. Zero-length paths need no backup. The [scenario guide](scenarios.md) covers editing and road impact rankings.
