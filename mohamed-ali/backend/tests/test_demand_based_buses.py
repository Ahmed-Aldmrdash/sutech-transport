"""Bookings decide buses (Ahmed, 2 Jan 2027): the planner's bus mix and the line form rules."""

import pytest
from pydantic import ValidationError

from app.modules.operations.planning import mix_seats, suggest_mix
from app.modules.operations.schemas import FleetUnitIn, LineCreate


def test_mix_seats_everyone_with_the_fewest_empty_seats():
    for riders in range(1, 260):
        mix = suggest_mix(riders)
        seats = mix_seats(mix)
        assert seats >= riders
        # No mix of the four sizes wastes less.
        assert seats - riders < 14


def test_mix_examples():
    assert suggest_mix(0) == []
    assert suggest_mix(50) == [{"bus_type": "large_bus", "count": 1}]
    assert mix_seats(suggest_mix(100)) == 100
    assert suggest_mix(14) == [{"bus_type": "minibus", "count": 1}]


def _stops():
    return [{"name_ar": "أ", "name_en": "A", "pickup_time": "07:00"}, {"name_ar": "ب", "name_en": "B", "pickup_time": "07:10"}]


def test_a_line_needs_its_seats_but_no_bus():
    line = LineCreate.model_validate({"code": "30", "name_ar": "خط", "name_en": "Line", "total_seats": 200, "stops": _stops()})
    assert line.total_seats == 200 and line.plate is None
    with pytest.raises(ValidationError):
        LineCreate.model_validate({"code": "30", "name_ar": "خط", "name_en": "Line", "stops": _stops()})


def test_return_time_range():
    with pytest.raises(ValidationError):
        LineCreate.model_validate({"code": "30", "name_ar": "خط", "name_en": "Line", "total_seats": 50,
                                   "return_departure_time": "21:00", "stops": _stops()})


def test_driver_national_id_is_14_digits():
    f = {"file_name": "a.png", "content_type": "image/png", "data_base64": "AA=="}
    base = {"bus_type": "minibus", "plate": "ق ت 1", "inspection_expires_on": "2027-06-01", "bus_license_photo": f,
            "bus_photo": f, "driver_name_ar": "سائق", "driver_phone": "01012345678", "driver_national_id": "29001010101010",
            "driver_license_expires_on": "2028-01-01", "driver_photo": f, "driver_license_photo": f}
    assert FleetUnitIn.model_validate(base).driver_national_id == "29001010101010"
    with pytest.raises(ValidationError):
        FleetUnitIn.model_validate({**base, "driver_national_id": "123"})
