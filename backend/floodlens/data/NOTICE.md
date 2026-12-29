# Nagaon extract

© [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). The derived database in nagaon.osm.gz and the prepared OSM layers are available under [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/).

Source snapshot downloaded on 21 December 2026 from the [OSM map API](https://api.openstreetmap.org/api/0.6/map?bbox=92.6650000,26.2624270,92.7693787,26.3600000). Relations, editor metadata and unused tags were removed. The [manifest](../../../manifests/nagaon.json) pins the compressed XML. Road processing further filters ways and adds projected measurements and IDs. No map tiles or satellite images are bundled.

# Canning extract

© [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). The Canning extract and derived map layers are available under [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). The [Overpass API](https://overpass-api.de/) returned the following XML snapshot at 2026-12-28 11:16:43 UTC. The [manifest](../../../manifests/canning.json) pins its compressed bytes.

```overpass
[out:xml][timeout:50];
(way(22.28,88.625,22.35,88.70);node(22.28,88.625,22.35,88.70););
(._;>;);out body;
```

The network includes drivable ways inside the study. The study uses the center of the hospital grounds and three descriptive junction labels. See [Canning study notes](../../../docs/canning.md).
