# Custom studies

Start the demo and open the [study selector](http://localhost:8000/#studies). Choose the files under **Create a custom study** and select **Validate & create study**. Validation errors appear in the same panel.

| Field | Example | Required format |
| --- | --- | --- |
| Radar imagery | Tudela_20180417_VV_VH.tif | North-up Sentinel-1 RTC gamma0 in dB. Two float32 bands named VV and VH, in that order. Use WGS84 UTM or EPSG 4326, with 8–12 m pixel spacing. |
| Pre-flood water reference | Tudela_PreFlood_Water.tif | One uint8 band with 0 for land, 1 for water and 255 for unknown. |
| Comparison mask (optional) | Tudela_20180417_WaterProxy.tif | Same format as the pre-flood reference, describing water on the acquisition date. |

The radar metadata must identify Sentinel-1, RTC or terrain correction, gamma0 and dB. The acquisition date comes from ACQUISITION_DATE, ACQUISITION_DATETIME or YYYYMMDD in the file name. Supplied dates must agree. Both water rasters must match the radar dimensions, pixel grid and CRS exactly. Each GeoTIFF is limited to 64 MiB and 16 million pixels. Use a smaller crop if the mapped area exceeds the local processing limits.

Imports need internet access unless the map data is already available locally. FloodLens sends the radar centre to OpenStreetMap Nominatim and its bounding box to Overpass. GeoTIFFs stay local. Coordinates determine the municipality and country. The network is a recent OpenStreetMap snapshot, so historical road conditions, entrances and travel safety remain unverified.

## Temporary sessions

You can refresh the page while working. Select **Switch Study** to leave. FloodLens removes the temporary copies of your files and results after a short grace period (about 30 seconds after the last tab leaves, or up to 10 minutes if the browser disconnects without notice). Your original files stay where you put them. There is no saved upload list. Upload the files again to repeat an analysis.

## Reading the results

- **Study Map** uses mapped roads, settlements and junctions. Hospital points come from hospital tags on the map and must link to a road node within 300 m. If no hospital qualifies, hospital metrics are unavailable. Ordinary routes still work when at least two places are linked.
- **Radar** starts with the threshold detector and runs the installed Assam models in the background. Use the whole area or run a quadrant. The map planner uses whole-area scans. Prior water is excluded from possible new water and missing cells stay unknown.
- **Impact** measures how much of each road overlaps possible new water. Compare the 20% and 40% exposure settings. Manual closures are simulations. Where several hospitals exist, access changes use the nearest reachable hospital by road.
- **Stress Tests** compare the clean image, masking, lower resolution and a one-pixel shift. The first comparison starts automatically when all models are available. It runs on CPU and can take several minutes. Scores use the supplied comparison mask, or the clean threshold mask when no comparison was supplied. The Tudela water proxy is a secondary estimate. Agreement with it does not establish local accuracy.

Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
