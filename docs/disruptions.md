# Phase 8 · Disruption scenarios in Nagaon

Planning simulation • road closures are assumptions

## Try the generator

1. In [Impact](http://127.0.0.1:8000/#impact), select the 18 June 2022 Nagaon baseline radar scene. If needed, prepare it in [Radar](http://127.0.0.1:8000/#radar) with the VV/VH threshold baseline.
2. Set **Starting scenario** to **No closures** and expand **Generate disruption scenarios**. The generator uses the saved starting scenario. To include manual Impact decisions, apply them first and select the saved result.
3. Try **50 m**, seed **42**, maximum **4**. Select **Generate and save**. Use the cards to compare hospital access, shortest road distances, isolation from the anchor and the three highest ranked reopenings. **Open map** shows a saved result. **Edit a new copy** creates a child and opens the existing map editor.
4. Select **Export JSON** to save the batch. After a restart, choose it in **Saved batches** or use **Replay JSON** with the same starting scenario and compatible local radar scene.

On the local 2022 baseline run, this example found 978 eligible roads and 24 crossings for review. The two single closures and two nearby pairs all retained hospital paths for eight eligible neighbourhoods. These are simulated paths. They cannot establish travel safety or actual historical road closures.

## Selection and comparison

- The [generator](../backend/floodlens/graph/disruptions.py) uses shared pixel edges between 0 and 1 in the 10 m possible new water mask in EPSG:32646. Edges next to unknown cells and the outer image perimeter cannot establish a boundary.
- Search by minimum geometric distance to that boundary. The radius accepts 1–500 metres. A road need not already be flagged for exposure. The Impact panel's percentage threshold and pending changes do not affect this search.
- Canonicalize physical roads, including both directions and reviewed groups. Exclude existing closures and any unit with a member below 80% assessed length. Keep eligible crossings in a separate review list. They require manual consideration.
- Sort units by ID. Version `nagaon-boundary-v1` puts them in a reproducible order using SHA-256 of the seed and ID. Pair each anchor with at most one neighbour within the same radius, using the seed and both IDs to order neighbours. Skip duplicate unordered pairs. Alternate singles and pairs up to the requested maximum of 1–20 cases. Seeds range from 0 to 2,147,483,647. An empty pool returns an explanation.
- Each case adds closures to the same parent. The [Phase 4 engine](scenarios.md) computes the shortest available hospital path per eligible neighbourhood and tests each reopening independently, including inherited closures. The comparison includes unknown roads. Isolation means losing a directed connection to the study anchor. Reopening benefits are independent and cannot be added.
- Store all generated snapshots and their batch together in SQLite. Repeating an identical request verifies and reuses it. The batch keeps the original radar run ID. The routing engine's separate synthetic fixture field stays empty.

## Offline replay

The JSON contains relative artifact names, checksums, graph and starting scenario fingerprints, selection parameters, sorted candidate and crossing pools, exact closure units, physical segments, access results and reopening scores. It contains no absolute paths or imagery. Keep the original local study, starting snapshot and radar artifacts available.

The server looks up the study and published change mask through its own local inventory. It never opens file paths or URLs supplied in JSON. The prepared graph and mask files must pass their own integrity checks. A different local job ID is supported when the starting snapshot, radar input, date, detector configuration, reference, grid, pixel values and reproduced results match. Equivalent runs receive local snapshot IDs. A custom saved parent must already exist with its original fingerprint. The checksums detect changes and do not establish authorship.

## API

Use the [generated contract](../contracts/openapi.json) under `/api/v1`.

- `POST /scenes/{scene_id}/generate` accepts `parent_id`, `parent_digest`, `graph_sha256`, `radius_m`, `seed` and `limit`.
- `GET /scenes/{scene_id}/disruptions?parent_id=open` lists saved batches for that starting point.
- `GET /disruptions/{checksum}` verifies and exports a batch.
- `POST /disruptions/replay` accepts the bundle. The optional `scene_id` query parameter selects a compatible local run. A graph or result mismatch returns HTTP 409.
- `POST /scenarios` with the generated scenario as parent and `action=save` creates a manual copy.

The [focused tests](../backend/tests/test_phase_eight.py) exercise geometry, sampling, inheritance, version checks and replay. The [browser check](../apps/web/tests/disruptions.mjs) needs a disposable instance with a completed full radar scene and `FLOODLENS_TEST_URL` set to its base URL.
