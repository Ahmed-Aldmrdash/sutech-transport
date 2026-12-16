"""GPS devices installed in buses. No secret is stored: keys are derived per device."""

from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.common.models import BaseModel


class GPSDevice(BaseModel):
    """The bus comes from this row; a device request can never choose its own bus."""

    __tablename__ = "gps_devices"

    device_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    bus_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # Increase to rotate the device key; the old signature stops working immediately.
    key_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)