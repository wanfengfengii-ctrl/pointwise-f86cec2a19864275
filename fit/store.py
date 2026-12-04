import json
import sqlite3
from contextlib import contextmanager

from workshop_http import json_text


_SCHEMA = '''
CREATE TABLE IF NOT EXISTS revisions (revision_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workshop_sets (
    set_id TEXT PRIMARY KEY,
    revision_id TEXT NOT NULL REFERENCES revisions(revision_id),
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS duties (
    set_id TEXT NOT NULL REFERENCES workshop_sets(set_id),
    piece_id TEXT NOT NULL,
    decision_id TEXT REFERENCES trials(request_id),
    ordinal INTEGER NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY(set_id, piece_id),
    UNIQUE(decision_id, ordinal)
);
CREATE TABLE IF NOT EXISTS trials (
    request_id TEXT PRIMARY KEY,
    set_id TEXT NOT NULL,
    piece_id TEXT NOT NULL,
    signature TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE(set_id, piece_id),
    FOREIGN KEY(set_id, piece_id) REFERENCES duties(set_id, piece_id)
);
CREATE TABLE IF NOT EXISTS intake_confirmations (
    set_id TEXT NOT NULL,
    piece_id TEXT NOT NULL,
    intake_id TEXT NOT NULL UNIQUE,
    PRIMARY KEY(set_id, piece_id),
    FOREIGN KEY(set_id, piece_id) REFERENCES duties(set_id, piece_id)
);
CREATE TABLE IF NOT EXISTS fixtures (fixture_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS calibrations (
    seq INTEGER PRIMARY KEY,
    calibration_id TEXT NOT NULL UNIQUE,
    fixture_id TEXT NOT NULL REFERENCES fixtures(fixture_id),
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS calibrations_by_fixture ON calibrations(fixture_id, seq);
CREATE TABLE IF NOT EXISTS fixture_uses (
    trial_id TEXT PRIMARY KEY,
    fixture_id TEXT NOT NULL REFERENCES fixtures(fixture_id),
    set_id TEXT NOT NULL,
    piece_id TEXT NOT NULL,
    returned INTEGER NOT NULL DEFAULT 0 CHECK(returned IN (0, 1)),
    payload TEXT NOT NULL,
    FOREIGN KEY(set_id, piece_id) REFERENCES duties(set_id, piece_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS active_fixture ON fixture_uses(fixture_id) WHERE returned=0;
CREATE UNIQUE INDEX IF NOT EXISTS active_piece ON fixture_uses(set_id, piece_id) WHERE returned=0;
CREATE TABLE IF NOT EXISTS fixture_returns (
    trial_id TEXT PRIMARY KEY REFERENCES fixture_uses(trial_id),
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS release_requests (
    request_id TEXT PRIMARY KEY,
    set_id TEXT NOT NULL REFERENCES workshop_sets(set_id),
    state TEXT NOT NULL CHECK(state IN ('pending', 'signed')),
    payload TEXT
);
CREATE TABLE IF NOT EXISTS clamp_transfers (
    transfer_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    set_id TEXT NOT NULL REFERENCES workshop_sets(set_id),
    trial_id TEXT NOT NULL,
    handoff_id TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS clamp_transfers_by_set ON clamp_transfers(set_id);
CREATE TABLE IF NOT EXISTS clamp_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transfer_id TEXT NOT NULL REFERENCES clamp_transfers(transfer_id),
    request_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('close', 'authorize', 'open')),
    side TEXT NOT NULL DEFAULT 'delivery' CHECK(side IN ('delivery', 'transport')),
    handoff_id TEXT NOT NULL,
    receipt_id TEXT NOT NULL UNIQUE,
    payload TEXT NOT NULL,
    created_seq INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS clamp_action_request
    ON clamp_actions(transfer_id, request_id, kind);
CREATE TABLE IF NOT EXISTS clamp_grants (
    transfer_id TEXT PRIMARY KEY REFERENCES clamp_transfers(transfer_id),
    winner_side TEXT NOT NULL CHECK(winner_side IN ('delivery', 'transport')),
    winner_request_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('granted', 'superseded'))
);
'''


def open_fit_store(path, initialize=False):
    db = sqlite3.connect(path, isolation_level=None, timeout=5)
    try:
        db.execute('PRAGMA foreign_keys=ON')
        if initialize:
            db.executescript(_SCHEMA)
        return db
    except BaseException:
        db.close()
        raise


@contextmanager
def fit_transaction(db):
    db.execute('BEGIN IMMEDIATE')
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise


def load_trial_by_request(db, request_id):
    row = db.execute('SELECT signature, payload FROM trials WHERE request_id=?', (request_id,)).fetchone()
    return None if row is None else (row[0], json.loads(row[1]))


def save_trial_decision(db, request_id, set_id, piece_id, signature, payload):
    db.execute('INSERT INTO trials VALUES (?, ?, ?, ?, ?)',
               (request_id, set_id, piece_id, signature, json_text(payload)))


def load_piece_decision(db, set_id, piece_id):
    row = db.execute('SELECT payload FROM trials WHERE set_id=? AND piece_id=?', (set_id, piece_id)).fetchone()
    return None if row is None else json.loads(row[0])


def load_followup(db, set_id, piece_id):
    row = db.execute('SELECT payload FROM duties WHERE set_id=? AND piece_id=?', (set_id, piece_id)).fetchone()
    return None if row is None else json.loads(row[0])


def load_children(db, decision_id):
    rows = db.execute('SELECT payload FROM duties WHERE decision_id=? ORDER BY ordinal', (decision_id,))
    return [json.loads(row[0]) for row in rows]


def save_followup(db, payload, ordinal):
    db.execute('INSERT INTO duties VALUES (?, ?, ?, ?, ?)',
               (payload['set_id'], payload['piece_id'], payload['decision_id'], ordinal, json_text(payload)))


def load_confirmation(db, set_id, piece_id):
    row = db.execute('SELECT intake_id FROM intake_confirmations WHERE set_id=? AND piece_id=?',
                     (set_id, piece_id)).fetchone()
    return None if row is None else row[0]


def save_confirmation(db, set_id, piece_id, intake_id):
    db.execute('INSERT INTO intake_confirmations VALUES (?, ?, ?)', (set_id, piece_id, intake_id))
