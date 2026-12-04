import json
import sqlite3
from contextlib import contextmanager

from workshop_http import json_text


_SCHEMA = '''
CREATE TABLE IF NOT EXISTS intakes (
    intake_id TEXT PRIMARY KEY,
    set_id TEXT NOT NULL,
    piece_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE(set_id, piece_id)
);
CREATE TABLE IF NOT EXISTS intake_requests (
    request_id TEXT PRIMARY KEY,
    intake_id TEXT NOT NULL REFERENCES intakes(intake_id)
);
CREATE TABLE IF NOT EXISTS production (
    intake_id TEXT PRIMARY KEY REFERENCES intakes(intake_id),
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS handoffs (
    set_id TEXT NOT NULL,
    piece_id TEXT NOT NULL,
    intake_id TEXT NOT NULL UNIQUE REFERENCES production(intake_id),
    payload TEXT NOT NULL,
    PRIMARY KEY(set_id, piece_id)
);
CREATE TABLE IF NOT EXISTS clamp_transfer_views (
    transfer_id TEXT PRIMARY KEY,
    set_id TEXT NOT NULL,
    trial_id TEXT NOT NULL,
    handoff_id TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS clamp_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transfer_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('close', 'authorize', 'open')),
    side TEXT NOT NULL DEFAULT 'transport' CHECK(side IN ('delivery', 'transport')),
    handoff_id TEXT NOT NULL,
    receipt_id TEXT NOT NULL UNIQUE,
    payload TEXT NOT NULL,
    created_seq INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS clamp_action_request
    ON clamp_actions(transfer_id, request_id, kind);
'''


def open_cut_store(path, initialize=False):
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
def cut_transaction(db):
    db.execute('BEGIN IMMEDIATE')
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise


def _read(db, sql, params):
    row = db.execute(sql, params).fetchone()
    return None if row is None else json.loads(row[0])


def find_intake_by_request(db, request_id):
    return _read(db, 'SELECT payload FROM intakes JOIN intake_requests USING(intake_id) WHERE request_id=?',
                 (request_id,))


def find_intake_by_responsibility(db, set_id, piece_id):
    return _read(db, 'SELECT payload FROM intakes WHERE set_id=? AND piece_id=?', (set_id, piece_id))


def save_intake(db, receipt):
    duty = receipt['duty']
    db.execute('INSERT INTO intakes VALUES (?, ?, ?, ?)',
               (receipt['intake_id'], duty['set_id'], duty['piece_id'], json_text(receipt)))


def bind_intake_request(db, request_id, intake_id):
    db.execute('INSERT INTO intake_requests VALUES (?, ?)', (request_id, intake_id))


def save_production(db, intake_id, record):
    db.execute('INSERT INTO production VALUES (?, ?)', (intake_id, json_text(record)))


def load_production(db, intake_id):
    return _read(db, 'SELECT payload FROM production WHERE intake_id=?', (intake_id,))


def save_handoff(db, receipt):
    duty = receipt['duty']
    db.execute('INSERT INTO handoffs VALUES (?, ?, ?, ?)',
               (duty['set_id'], duty['piece_id'], receipt['intake_id'], json_text(receipt)))


def load_handoff(db, set_id, piece_id):
    return _read(db, 'SELECT payload FROM handoffs WHERE set_id=? AND piece_id=?', (set_id, piece_id))
