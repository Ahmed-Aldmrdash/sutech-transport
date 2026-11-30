"""Register or rotate a GPS device and print its signing secret once.

Run from the shared backend folder (the one that contains `app/`), with the migrations applied:

    $env:PYTHONPATH = "."
    python scripts/provision_gps_device.py gps_bus_7 bus_7
    python scripts/provision_gps_device.py gps_bus_7 bus_7 --rotate

Treat the printed secret like a password: flash it into the device and do not store it.
"""

import argparse
import asyncio

from sqlalchemy import select

from app.db.session import SessionFactory, engine
from app.modules.gps.models import GPSDevice
from app.modules.gps.service import derive_device_secret


async def main(device_id: str, bus_id: str, rotate: bool) -> None:
    async with SessionFactory() as session:
        device = await session.scalar(
            select(GPSDevice).where(GPSDevice.device_id == device_id)
        )
        if device is None:
            device = GPSDevice(device_id=device_id, bus_id=bus_id, key_version=1, is_active=True)
            session.add(device)
        else:
            device.bus_id = bus_id
            device.is_active = True
            if rotate:
                device.key_version += 1
        await session.commit()
        secret = derive_device_secret(device.device_id, device.key_version)
        print(f"device_id:   {device.device_id}")
        print(f"bus_id:      {device.bus_id}")
        print(f"key_version: {device.key_version}")
        print(f"secret:      {secret}")
    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("device_id")
    parser.add_argument("bus_id")
    parser.add_argument("--rotate", action="store_true", help="increase key_version")
    args = parser.parse_args()
    asyncio.run(main(args.device_id, args.bus_id, args.rotate))