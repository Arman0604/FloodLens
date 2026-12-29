from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Road(BaseModel):
    unit: str
    start: str
    end: str
    length_m: float
    oneway: bool = False


class Geography(BaseModel):
    country: str
    bounds: tuple[float, float, float, float]
    snapshot: str
    radar_date: str
    crs: str
    graph_sha256: str
    plan_sha256: str
    snap_m: float
    boundary_m: float
    directed_edges: int
    nodes: int
    components: int
    snaps: dict[str, str]
    layers: dict[str, int]
    files: dict[str, str]


class Study(BaseModel):
    id: str
    name: str
    synthetic: bool
    anchor: str
    origins: list[str]
    hospitals: list[str]
    roads: list[Road]
    geography: Geography | None = None


class Health(BaseModel):
    status: Literal["ok"]


class CheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    study_id: str = Field(min_length=1, max_length=100)
    request_id: UUID | None = None


class Job(BaseModel):
    id: str
    study_id: str
    kind: str
    state: Literal["queued", "running", "succeeded", "failed"]
    progress: int
    attempt: int
    created_at: datetime
    output_id: str | None
    error_code: str | None
    message: str | None


class Problem(BaseModel):
    code: str
    message: str
    field: str
