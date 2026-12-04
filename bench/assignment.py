import json
from dataclasses import asdict, dataclass

from bench.calibration import get_applicable_calibration
from bench.compatibility import fixture_covers_piece, get_fixture_spec
from workshop_http import BusinessError, json_text


@dataclass(frozen=True)
class FixtureUse:
    trial_id: str
    fixture_id: str
    handoff: dict
    calibration: dict


def get_fixture_use(db, trial_id):
    row = db.execute('SELECT payload FROM fixture_uses WHERE trial_id=?', (trial_id,)).fetchone()
    return None if row is None else FixtureUse(**json.loads(row[0]))


def assign_fixture(db, trial_id, fixture_id, handoff, piece):
    prior = get_fixture_use(db, trial_id)
    if prior is not None:
        if prior.fixture_id != fixture_id or prior.handoff != handoff:
            raise BusinessError(409, 'fixture_use_conflict', trial_id=trial_id)
        return prior, False
    fixture = get_fixture_spec(db, fixture_id)
    if not fixture_covers_piece(fixture, piece):
        raise BusinessError(409, 'fixture_incompatible', fixture_id=fixture_id, slot=piece.name)
    calibration = get_applicable_calibration(db, fixture_id)
    if db.execute('SELECT 1 FROM fixture_uses WHERE fixture_id=? AND returned=0', (fixture_id,)).fetchone():
        raise BusinessError(409, 'fixture_busy', fixture_id=fixture_id)
    duty = handoff['duty']
    if db.execute('SELECT 1 FROM fixture_uses WHERE set_id=? AND piece_id=? AND returned=0',
                  (duty['set_id'], duty['piece_id'])).fetchone():
        raise BusinessError(409, 'piece_in_use', piece_id=duty['piece_id'])
    use = FixtureUse(trial_id, fixture_id, handoff, asdict(calibration))
    db.execute('INSERT INTO fixture_uses(trial_id, fixture_id, set_id, piece_id, payload) VALUES (?, ?, ?, ?, ?)',
               (trial_id, fixture_id, duty['set_id'], duty['piece_id'], json_text(asdict(use))))
    return use, True
