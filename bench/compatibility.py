import json
from dataclasses import asdict, dataclass

from pattern.pieces import PieceSpec
from workshop_http import BusinessError, fields, identifier, json_text, unique_ids


@dataclass(frozen=True)
class FixtureSpec:
    fixture_id: str
    slots: list[str]
    points: list[str]


def get_fixture_spec(db, fixture_id):
    row = db.execute('SELECT payload FROM fixtures WHERE fixture_id=?', (fixture_id,)).fetchone()
    if row is None:
        raise BusinessError(404, 'unknown_fixture', fixture_id=fixture_id)
    return FixtureSpec(**json.loads(row[0]))


def record_fixture(db, value):
    fields(value, ('fixture_id', 'slots', 'points'))
    fixture = FixtureSpec(identifier(value['fixture_id'], 'fixture_id'),
                          sorted(unique_ids(value['slots'], 'slots', 1)),
                          sorted(unique_ids(value['points'], 'points', 1)))
    payload = asdict(fixture)
    row = db.execute('SELECT payload FROM fixtures WHERE fixture_id=?', (fixture.fixture_id,)).fetchone()
    if row is not None:
        if json.loads(row[0]) != payload:
            raise BusinessError(409, 'fixture_conflict', fixture_id=fixture.fixture_id)
        return 200, payload
    db.execute('INSERT INTO fixtures VALUES (?, ?)', (fixture.fixture_id, json_text(payload)))
    return 201, payload


def fixture_covers_piece(fixture: FixtureSpec, piece: PieceSpec):
    return piece.name in fixture.slots and {rule.name for rule in piece.measurements} <= set(fixture.points)
