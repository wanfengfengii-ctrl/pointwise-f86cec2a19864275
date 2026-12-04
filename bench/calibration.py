import json
from dataclasses import asdict, dataclass

from pattern.measurements import parse_point_mm
from workshop_http import BusinessError, fields, identifier, json_text


@dataclass(frozen=True)
class Calibration:
    calibration_id: str
    fixture_id: str
    offset: list[int]


def record_calibration(db, value):
    fields(value, ('calibration_id', 'fixture_id', 'offset'))
    calibration = Calibration(identifier(value['calibration_id'], 'calibration_id'),
                              identifier(value['fixture_id'], 'fixture_id'),
                              parse_point_mm(value['offset'], 'offset').payload())
    payload = asdict(calibration)
    if not db.execute('SELECT 1 FROM fixtures WHERE fixture_id=?', (calibration.fixture_id,)).fetchone():
        raise BusinessError(404, 'unknown_fixture', fixture_id=calibration.fixture_id)
    row = db.execute('SELECT payload FROM calibrations WHERE calibration_id=?', (calibration.calibration_id,)).fetchone()
    if row is not None:
        if json.loads(row[0]) != payload:
            raise BusinessError(409, 'calibration_conflict', calibration_id=calibration.calibration_id)
        return 200, payload
    db.execute('INSERT INTO calibrations(calibration_id, fixture_id, payload) VALUES (?, ?, ?)',
               (calibration.calibration_id, calibration.fixture_id, json_text(payload)))
    return 201, payload


def get_applicable_calibration(db, fixture_id):
    row = db.execute('SELECT payload FROM calibrations WHERE fixture_id=? ORDER BY seq DESC LIMIT 1',
                     (fixture_id,)).fetchone()
    if row is None:
        raise BusinessError(409, 'fixture_uncalibrated', fixture_id=fixture_id)
    return Calibration(**json.loads(row[0]))
