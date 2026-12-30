from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from shapely.geometry import box, shape

from .db import connect
from .models import Problem, Study
from .network import LAYERS


class Collection(BaseModel):
    type: str
    study: str
    source: str | None
    date: str | None
    features: list[dict[str, Any]]


def error(status: int, code: str, message: str, field: str) -> JSONResponse:
    return JSONResponse(Problem(code=code, message=message, field=field).model_dump(), status)


def routes(path: Path) -> APIRouter:
    router = APIRouter()

    @router.get(
        "/api/v1/studies/{study_id}/layers/{layer}",
        response_model=Collection,
        responses={404: {"model": Problem}, 409: {"model": Problem}, 422: {"model": Problem}},
    )
    def read_layer(
        study_id: str,
        layer: str,
        bbox: str | None = Query(None, description="west,south,east,north in WGS84"),
    ) -> Response:
        with connect(path) as conn:
            row = conn.execute(
                "SELECT payload FROM india_studies WHERE id=?", (study_id,)
            ).fetchone()
        if not row:
            return error(404, "unknown_study", "Study version not found.", "study_id")
        geo = Study.model_validate_json(row["payload"]).geography
        if not geo or layer not in LAYERS or layer not in geo.layers:
            return error(404, "unknown_layer", "Layer is not available for this study.", "layer")
        filename = layer + ".geojson"
        target = path.parent / "prepared" / study_id / filename
        try:
            data = target.read_bytes()
        except OSError:
            return error(409, "missing_layer", "The prepared layer is missing.", "layer")
        if hashlib.sha256(data).hexdigest() != geo.files[filename]:
            return error(
                409, "version_mismatch", "Layer does not match this study version.", "layer"
            )
        if bbox is None:
            cache_control = (
                "private, max-age=300" if study_id.startswith("custom-") else "public, max-age=3600"
            )
            return Response(
                data, media_type="application/json", headers={"Cache-Control": cache_control}
            )
        try:
            w, s, e, n = map(float, bbox.split(","))
            if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
                raise ValueError
        except ValueError:
            return error(
                422, "invalid_bbox", "Provide west, south, east, north in degrees.", "bbox"
            )
        window = box(w, s, e, n)
        doc = json.loads(data)
        doc["features"] = [f for f in doc["features"] if window.intersects(shape(f["geometry"]))]
        return JSONResponse(doc)

    return router
