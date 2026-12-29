# FloodLens data decisions

## Assam water reference

For the 12 August 2016 India event, use JRC yearly classification for 2015. Only class 3 is permanent water. Keep 2 seasonal for review and 0 unknown. The coarser reference can miss small channels. The aligned JRC masks remain comparison inputs only.

The 22 December 2026 audit found that sampling the original raster with only an output no-data value could turn class 0 into class 1. The local crop preserves the source pixels and declares 0 as no-data. The validator specifies 0 on both sides of nearest-neighbour sampling. Direct pixel-centre sampling confirmed the [corrected counts](data-readiness.md).

## Nagaon map

Use mapped places and the B.P. Civil Hospital point. The road area extends beyond the radar imagery to include the city. Record intersecting radar footprints and keep gaps unknown. Use a 100 m maximum node displacement. Road node 12578944046 anchors the main component. Flag nodes and segments near the extract boundary. The hospital point is a proxy for an entrance.

## Scope and testing

The project uses the Indian event in Sen1Floods11. Reserve the published Indian test subset for spatial testing. It cannot establish performance on another flood. Preserve the untouched shared downloads separately from India-only working inputs. Existing demo records stay outside active queries.
