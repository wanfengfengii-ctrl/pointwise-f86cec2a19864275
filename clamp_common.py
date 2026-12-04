"""Shared helpers for the dual-clamp transfer protocol.

The workshop (delivery clamp) and the cut bench (transport clamp) keep their
own libraries and only exchange JSON over HTTP.  This module holds the wire
receipt shape and small state helpers used by both sides.
"""

import json

from workshop_http import fields, identifier, json_text

DELIVERY = 'delivery'
TRANSPORT = 'transport'
SIDES = (DELIVERY, TRANSPORT)

CLOSE = 'close'
AUTHORIZE = 'authorize'
OPEN = 'open'
ACTION_KINDS = (CLOSE, AUTHORIZE, OPEN)


class ClampEvidencePending(Exception):
    """The peer fact needed for signing has not been verified yet."""


def parse_action_body(value):
    """Validate the body shared by close/authorize/open on either bench."""
    fields(value, ('request_id', 'handoff_id'))
    request_id = identifier(value['request_id'], 'request_id')
    handoff_id = identifier(value['handoff_id'], 'handoff_id')
    return request_id, handoff_id


def receipt_id(side, transfer_id, kind, request_id):
    return f'clamp-rcpt-{side}-{transfer_id}-{kind}-{request_id}'


def build_receipt(transfer, request_id, side, kind):
    """The canonical success/event receipt.

    ``transfer`` is a mapping with transfer_id/set_id/handoff_id/trial_id.
    The same dict is stored as the event original and returned on replay.
    """
    return {
        'receipt_id': receipt_id(side, transfer['transfer_id'], kind, request_id),
        'transfer_id': transfer['transfer_id'],
        'request_id': request_id,
        'set_id': transfer['set_id'],
        'handoff_id': transfer['handoff_id'],
        'trial_id': transfer['trial_id'],
        'side': side,
        'action': kind,
    }


def action_rows(db, transfer_id):
    """All persisted action rows for a transfer in real occurrence order."""
    return db.execute(
        'SELECT request_id, kind, handoff_id, receipt_id, payload '
        'FROM clamp_actions WHERE transfer_id=? ORDER BY id',
        (transfer_id,),
    ).fetchall()


def event_receipts(db, transfer_id):
    """Only real close/open original receipts, in this bench's order."""
    return [json.loads(row[4]) for row in action_rows(db, transfer_id)
            if row[1] in (CLOSE, OPEN)]


def find_action(db, transfer_id, request_id, kind):
    row = db.execute(
        'SELECT handoff_id, payload FROM clamp_actions '
        'WHERE transfer_id=? AND request_id=? AND kind=?',
        (transfer_id, request_id, kind),
    ).fetchone()
    return None if row is None else {'handoff_id': row[0], 'receipt': json.loads(row[1])}


def next_seq(db, transfer_id):
    row = db.execute('SELECT COALESCE(MAX(created_seq), 0) + 1 FROM clamp_actions '
                     'WHERE transfer_id=?', (transfer_id,)).fetchone()
    return row[0]


def insert_action(db, transfer_id, request_id, kind, side, handoff_id, receipt):
    db.execute(
        'INSERT INTO clamp_actions(transfer_id, request_id, kind, side, handoff_id, '
        'receipt_id, payload, created_seq) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (transfer_id, request_id, kind, side, handoff_id, receipt['receipt_id'],
         json_text(receipt), next_seq(db, transfer_id)),
    )


def lifecycle(events):
    """Summarise the real close/open event sequence of one clamp."""
    closes = [event for event in events if event.get('action') == CLOSE]
    opens = [event for event in events if event.get('action') == OPEN]
    last_open_index = max((i for i, event in enumerate(events) if event.get('action') == OPEN),
                          default=-1)
    supporting_closes = [event for i, event in enumerate(events)
                         if event.get('action') == CLOSE and i > last_open_index]
    return {
        'closes': closes,
        'opens': opens,
        'last_event': events[-1] if events else None,
        'last_open': opens[-1] if opens else None,
        'supporting_close': supporting_closes[-1] if supporting_closes else None,
        'has_open': bool(opens),
        'currently_closed': bool(events) and events[-1].get('action') == CLOSE,
    }
