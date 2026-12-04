"""Cut bench side of the dual-clamp transfer.

The transport clamp records its own close/open facts in the original cut
library.  Transfer identity (set/trial/handoff binding from the workshop
registration) is learned over JSON HTTP when the first local action arrives.
"""

import json

from clamp_common import (AUTHORIZE, CLOSE, OPEN, TRANSPORT, build_receipt,
                          event_receipts, find_action, insert_action, lifecycle,
                          parse_action_body)
from cut.store import cut_transaction
from workshop_http import (BusinessError, PeerUnavailable, json_text,
                           request_json)


def load_view(db, transfer_id):
    row = db.execute('SELECT payload FROM clamp_transfer_views WHERE transfer_id=?',
                     (transfer_id,)).fetchone()
    return None if row is None else json.loads(row[0])


def learn_view(db, transfer_id, workshop_url):
    """Fetch the workshop registration view and persist the local mirror."""
    if not workshop_url:
        raise BusinessError(503, 'clamp_registry_unavailable')
    try:
        status, view = request_json(workshop_url, 'GET', f'/clamp-transfers/{transfer_id}')
    except PeerUnavailable:
        raise BusinessError(503, 'clamp_registry_unavailable')
    if status == 404:
        raise BusinessError(404, 'unknown_clamp_transfer', transfer_id=transfer_id)
    if status != 200 or not isinstance(view, dict) or view.get('side') != 'delivery':
        raise BusinessError(503, 'clamp_registry_bad_reply')
    record = {
        'transfer_id': view['transfer_id'],
        'set_id': view['set_id'],
        'trial_id': view['trial_id'],
        'handoff_id': view['handoff_id'],
    }
    with cut_transaction(db):
        db.execute('INSERT OR IGNORE INTO clamp_transfer_views '
                   '(transfer_id, set_id, trial_id, handoff_id, payload) VALUES (?, ?, ?, ?, ?)',
                   (record['transfer_id'], record['set_id'], record['trial_id'],
                    record['handoff_id'], json_text(record)))
    return record


def require_view(db, transfer_id, workshop_url):
    view = load_view(db, transfer_id)
    if view is None:
        view = learn_view(db, transfer_id, workshop_url)
    return view


def transport_view(db, transfer_id):
    view = load_view(db, transfer_id)
    if view is None:
        raise BusinessError(404, 'unknown_clamp_transfer', transfer_id=transfer_id)
    return {
        'transfer_id': transfer_id,
        'set_id': view['set_id'],
        'handoff_id': view['handoff_id'],
        'trial_id': view['trial_id'],
        'side': TRANSPORT,
        'events': event_receipts(db, transfer_id),
    }


def transport_close(db, transfer_id, value, workshop_url):
    request_id, handoff_id = parse_action_body(value)
    reg = require_view(db, transfer_id, workshop_url)
    if handoff_id != reg['handoff_id']:
        raise BusinessError(409, 'handoff_mismatch', transfer_id=transfer_id,
                            handoff_id=handoff_id)
    prior = find_action(db, transfer_id, request_id, CLOSE)
    if prior is not None:
        if prior['handoff_id'] != handoff_id:
            raise BusinessError(409, 'clamp_request_conflict', request_id=request_id)
        return 200, prior['receipt']
    if lifecycle(event_receipts(db, transfer_id))['has_open']:
        raise BusinessError(409, 'transport_clamp_already_open', transfer_id=transfer_id)
    with cut_transaction(db):
        prior = find_action(db, transfer_id, request_id, CLOSE)
        if prior is not None:
            return 200, prior['receipt']
        receipt = build_receipt(reg, request_id, TRANSPORT, CLOSE)
        insert_action(db, transfer_id, request_id, CLOSE, TRANSPORT, handoff_id, receipt)
    return 201, receipt


def _workshop_view(workshop_url, transfer_id):
    try:
        status, view = request_json(workshop_url, 'GET', f'/clamp-transfers/{transfer_id}')
    except PeerUnavailable:
        return None
    if status != 200 or not isinstance(view, dict):
        return None
    return view


def transport_authorize(db, transfer_id, value, workshop_url):
    request_id, handoff_id = parse_action_body(value)
    reg = require_view(db, transfer_id, workshop_url)
    if handoff_id != reg['handoff_id']:
        raise BusinessError(409, 'handoff_mismatch', transfer_id=transfer_id,
                            handoff_id=handoff_id)
    prior = find_action(db, transfer_id, request_id, AUTHORIZE)
    if prior is not None:
        if prior['handoff_id'] != handoff_id:
            raise BusinessError(409, 'clamp_request_conflict', request_id=request_id)
        return 200, prior['receipt']

    own = lifecycle(event_receipts(db, transfer_id))
    if not own['closes']:
        raise BusinessError(409, 'clamp_not_closed', side=TRANSPORT, transfer_id=transfer_id)
    if own['has_open']:
        raise BusinessError(409, 'handoff_completed', transfer_id=transfer_id)

    workshop = _workshop_view(workshop_url, transfer_id)
    if workshop is None:
        return 202, {'state': 'pending', 'reason': 'peer_unavailable',
                     'transfer_id': transfer_id, 'side': TRANSPORT, 'request_id': request_id}
    delivery_life = lifecycle(workshop.get('events', []))
    if not delivery_life['closes']:
        return 202, {'state': 'pending', 'reason': 'delivery_close_unverified',
                     'transfer_id': transfer_id, 'side': TRANSPORT, 'request_id': request_id}
    if not delivery_life['currently_closed']:
        return 202, {'state': 'pending', 'reason': 'delivery_reclose_pending',
                     'transfer_id': transfer_id, 'side': TRANSPORT, 'request_id': request_id}

    # The workshop is the registrar and hosts the single grant arbiter.
    try:
        grant_status, grant_body = request_json(
            workshop_url, 'POST', f'/clamp-transfers/{transfer_id}/grant',
            {'request_id': request_id, 'side': TRANSPORT, 'handoff_id': handoff_id})
    except PeerUnavailable:
        return 202, {'state': 'pending', 'reason': 'grant_arbiter_unavailable',
                     'transfer_id': transfer_id, 'side': TRANSPORT, 'request_id': request_id}
    if grant_status == 409:
        details = {k: v for k, v in grant_body.items() if k != 'error'}
        raise BusinessError(409, grant_body.get('error', 'grant_contested'), **details)
    if grant_status != 200:
        return 202, {'state': 'pending', 'reason': 'grant_coordination_pending',
                     'transfer_id': transfer_id, 'side': TRANSPORT, 'request_id': request_id}

    with cut_transaction(db):
        prior = find_action(db, transfer_id, request_id, AUTHORIZE)
        if prior is not None:
            return 200, prior['receipt']
        receipt = build_receipt(reg, request_id, TRANSPORT, AUTHORIZE)
        insert_action(db, transfer_id, request_id, AUTHORIZE, TRANSPORT, handoff_id, receipt)
    return 201, receipt


def transport_open(db, transfer_id, value):
    request_id, handoff_id = parse_action_body(value)
    reg = load_view(db, transfer_id)
    if reg is None:
        raise BusinessError(404, 'unknown_clamp_transfer', transfer_id=transfer_id)
    if handoff_id != reg['handoff_id']:
        raise BusinessError(409, 'handoff_mismatch', transfer_id=transfer_id,
                            handoff_id=handoff_id)
    prior = find_action(db, transfer_id, request_id, OPEN)
    if prior is not None:
        if prior['handoff_id'] != handoff_id:
            raise BusinessError(409, 'clamp_request_conflict', request_id=request_id)
        return 200, prior['receipt']
    if find_action(db, transfer_id, request_id, AUTHORIZE) is None:
        raise BusinessError(409, 'open_without_authorization', request_id=request_id)
    own = lifecycle(event_receipts(db, transfer_id))
    if own['has_open']:
        raise BusinessError(409, 'transport_clamp_already_open', transfer_id=transfer_id)
    if not own['closes']:
        raise BusinessError(409, 'clamp_not_closed', side=TRANSPORT, transfer_id=transfer_id)
    with cut_transaction(db):
        prior = find_action(db, transfer_id, request_id, OPEN)
        if prior is not None:
            return 200, prior['receipt']
        receipt = build_receipt(reg, request_id, TRANSPORT, OPEN)
        insert_action(db, transfer_id, request_id, OPEN, TRANSPORT, handoff_id, receipt)
    return 201, receipt
