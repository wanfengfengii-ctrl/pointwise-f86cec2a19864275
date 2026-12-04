import json

from bench.assignment import FixtureUse
from workshop_http import BusinessError, json_text


def return_fixture(db, use: FixtureUse):
    changed = db.execute('UPDATE fixture_uses SET returned=1 WHERE trial_id=? AND returned=0',
                         (use.trial_id,)).rowcount
    if changed != 1:
        raise BusinessError(409, 'fixture_use_not_active', trial_id=use.trial_id)
    duty = use.handoff['duty']
    record = {
        'trial_id': use.trial_id, 'fixture_id': use.fixture_id,
        'calibration_id': use.calibration['calibration_id'],
        'set_id': duty['set_id'], 'piece_id': duty['piece_id'],
    }
    db.execute('INSERT INTO fixture_returns VALUES (?, ?)', (use.trial_id, json_text(record)))
    return record


def get_fixture_return(db, trial_id):
    row = db.execute('SELECT payload FROM fixture_returns WHERE trial_id=?', (trial_id,)).fetchone()
    return None if row is None else json.loads(row[0])
