"""Globally snapped 10 m cells. The display reprojection is a separate product."""

from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import numpy as np
from affine import Affine
from pydantic import BaseModel
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_bounds
from rasterio.windows import Window

from .profile import GEO, METRIC, Bounds

STEP = 10


class Grid(BaseModel):
    crs: str = METRIC
    width: int
    height: int
    transform: list[float]
    resolution_m: int = STEP

    @property
    def affine(self) -> Affine:
        return Affine(*self.transform)

    def windows(self) -> Iterator[Window]:
        for y in range(0, self.height, 256):
            for x in range(0, self.width, 256):
                yield Window(x, y, min(256, self.width - x), min(256, self.height - y))

    def options(self) -> dict[str, Any]:
        return dict(crs=self.crs, width=self.width, height=self.height, transform=self.affine)


def grid(bounds: Bounds) -> Grid:
    w, s, e, n = transform_bounds(GEO, METRIC, *bounds)
    x, y = math.floor(w / STEP) * STEP, math.ceil(n / STEP) * STEP
    return Grid(
        width=math.ceil((e - x) / STEP),
        height=math.ceil((y - s) / STEP),
        transform=[STEP, 0, x, 0, -STEP, y],
    )


@contextmanager
def aligned(source: Any, target: Grid, kind: str) -> Iterator[Any]:
    radar = kind == "radar"
    nodata = np.nan if radar else 0 if kind == "reference" else -1
    with WarpedVRT(
        source,
        **target.options(),
        src_nodata=nodata,
        nodata=nodata,
        resampling=Resampling.bilinear if radar else Resampling.nearest,
        warp_mem_limit=32,
        tolerance=0.01,
    ) as vrt:
        yield vrt
