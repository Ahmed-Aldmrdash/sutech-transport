"""Body of a signed GPS device update (`POST /api/v1/gps/ingest`)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class GPSPoint(BaseModel):
    """One position fix. Extra fields (for example `bus_id`) are rejected on purpose."""

    model_config = ConfigDict(extra="forbid")

    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    heading: float | None = Field(default=None, ge=0, lt=360)
    speed_kmh: float | None = Field(default=None, ge=0, le=300)
    recorded_at: datetime