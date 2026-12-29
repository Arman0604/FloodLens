# Nagaon map and road network

**Planning simulation • road closures are assumptions**

The default study is Nagaon, Assam, India. The [manifest](../manifests/nagaon.json) pins a [local OSM extract](../backend/floodlens/data/NOTICE.md) downloaded on 21 December 2026. The [satellite footprints](datasets.md) are dated 12 August 2016. The source dates differ by a decade. This cannot reconstruct historical access.

## Using the map

Use **City** for a close view around the mapped hospital and **Full area** for the complete road extent. The layer switches control non-bridge roads and bridge segments independently. Search for Lover Bridge, Daccapatty, Uriagaon, a road name or a feature ID. Select a feature for its identifier, direction, measurements and source. The small diamond marks the fixed network anchor. Dashed place markers indicate that the nearest node exceeds the configured limit.

Turning on **Radar footprints** fits the study extent and shows the intersection with each of four original Sen1Floods11 chips. Those chips miss central Nagaon and B.P. Civil Hospital. The 2016 and 2022 Nagaon scenes in [Radar](radar.md) cover both locations. The road map keeps simulated closures separate from radar results.

## Reproduce or import

Run `python manage.py prepare` or `make prepare` after bootstrap. The demo also prepares the default package at first launch. No public tile service or remote OSM query is required.

For another small study in India, copy the Nagaon manifest and assign a new ID. Keep `country` set to `India`. Choose a local OSM XML or gzipped XML file with complete node references. Use a repository-relative path or an absolute local path and the SHA-256 of the stored bytes. Set a metric CRS, WGS84 bounds in west/south/east/north order, dates, road anchor, snap tolerance and boundary margin. Supply a dictionary of radar tile IDs to WGS84 bounds, or an empty object if no tiles are available. Run `python manage.py prepare --manifest manifests/your-study.json` or `make prepare MANIFEST=manifests/your-study.json`. Refresh the study selector. PBF is outside this importer.

The package lives alongside the database in `prepared/<study-id>/`. The default location is `data/local/prepared/nagaon-v1/`. A staging directory contains the projected GraphML, WGS84 GeoJSON and study metadata until publication. Reusing a version verifies hashes. Assign a new ID to changed input or policy. Reset preserves the Nagaon study and its jobs.

## Network policy v1

The [importer](../backend/floodlens/network.py) uses direct XML parsing and NetworkX to keep the original OSM way order and each consecutive node pair. It performs no geometry simplification or inferred crossing joins. The same parser accepts either an archived mixed extract or a drive-filtered extract. A node shared by ways is a junction. A geometric crossing without a shared node adds no connection.

- Retain motorway, trunk, primary, secondary and tertiary ways and their links, plus residential, living street, service and unclassified roads. Exclude areas, driveways, parking aisles, emergency-only service roads and private service roads. Reject access, vehicle, motor_vehicle or motorcar tags outside yes, designated, permissive or public when present. Unknown access defaults to included. This is a bounded planning assumption.
- Respect explicit one-way, reverse-only and two-way tags. Motorways and roundabout or circular junctions default to one-way. Unsupported direction codes are excluded. Turn restrictions, time-dependent access, barriers and relation-based features are unsupported. The importer retains isolated components.
- Both endpoints must be inside the bounds. Assign segment IDs from the way, pair index and sorted OSM node IDs within a fixed snapshot. The two permitted directions of a two-way segment share its ID. Parallel ways have different IDs. Each arc key adds its ordered endpoints. Each positive length is a straight distance between consecutive projected vertices in EPSG:32646, rounded to millimetres.
- Nodes keep projected x and y and geographic lon and lat. The [publisher](../backend/floodlens/prepare.py) reloads the keyed GraphML and compares directed endpoints, keys, physical IDs and lengths. Road features expose matching IDs in WGS84. Segments within 100 m of the study edge are flagged for boundary review.
- Anchor 12578944046 is a mapped road node near the city label on the largest weak component (7,146 nodes). Its role is fixed for this version. This phase does not compute isolation.
- Named and unnamed OSM place nodes of type neighbourhood, suburb, hamlet or village are candidate origins. Use hospital nodes tagged amenity or healthcare hospital. Other clinics and hospital polygons are outside this selection. Preserve each point ID independently even if several points link to one road node. Choose the closest eligible in-bounds road node by projected distance with node ID as tie-break. Store nearest node and offset even if excluded.

## Measured results

| Measure | Result |
| --- | ---: |
| Road nodes | 7,187 |
| Physical segments | 7,527 |
| One-way segments | 1,027 |
| Directed edges | 14,027 |
| Weak components | 8 |
| Physical length, counted once | 357.194 km |
| Bridge-tagged segments | 53 across 23 OSM ways |
| Boundary-sensitive segments | 292 |
| Building polygons | 3,441 |
| Candidate places / linked | 11 / 9 |
| Hospital points / linked | 1 / 1 |

Bridge tags alone do not establish a count of distinct physical bridges. The worker checks network structure. Passability remains unknown. The two excluded locations are Uriagaon (113.94 m) and Morikolong (171.40 m). Christianpatty (94.95 m) is close to the limit and warrants local review. Mission Market and Stadium Market use node 3218806031. Khutikatia lies near the study edge. The hospital point is 6.06 m from node 9919169685. Its entrance is unverified. The Phase 0 Daccapatty closure probe also changed reachability on this prepared graph.

## Layer API

GET `/api/v1/studies/nagaon-v1/layers/roads` returns one feature per physical segment. Bridge segments are differentiated by their tags. Other keys are buildings, water, land, neighbourhoods, hospitals, anchor, coverage and flood. All layers support `?bbox=92.68,26.34,92.70,26.35`. The response contains complete intersecting features, preserving IDs. Invalid bounds return 422 and a mismatched layer digest returns 409.

For the Playwright check, run the demo and then `node apps/web/tests/map.mjs` with Chrome installed. The test blocks external requests, verifies switches, inspection, mobile width and recovery from a stale selection, and creates a study-check job. Use an isolated database if you want to keep the job list unchanged.
