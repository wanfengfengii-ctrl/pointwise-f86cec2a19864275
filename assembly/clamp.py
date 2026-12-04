"""Workshop bench side of the dual-clamp transfer.

The workshop owns the transfer registration (binding set / trial / cut
handoff) and the delivery clamp events.  It also hosts the single arbiter
that grants the exclusive open qualification between the two opposing
original requests.
"""

import json

from clamp_common import (AUTHORIZE, CLOSE, DELIVERY, OPEN, ClampEvidencePending,
                          build_receipt, event_receipts, find_action, insert_action,
                          lifecycle, parse_action_body)
from fit.store import fit_transaction
from pattern.sets import get_set_configuration
from workshop_http import (BusinessError, PeerUnavailable, fields, identifier,
                           json_text, request_json)


def _load_registration_row(db, transfer_id):
    row = db.execute('SELECT payload FROM clamp_transfers WHERE transfer_id=?',
                     (transfer_id,)).fetchone()
    return None if row is None else json.loads(row[0])


def get_registration(db, transfer_id):
    reg = _load_registration_row(db, transfer_id)
    if reg is None:
        raise BusinessError(404, 'unknown_clamp_transfer', transfer_id=transfer_id)
    return reg


def get_clamp_registration_by_set(db, set_id):
    row = db.execute('SELECT payload FROM clamp_transfers WHERE set_id=?', (set_id,)).fetchone()
    return None if row is None else json.loads(row[0])


def fetch_peer_view(peer_url, transfer_id):
    """Read the other bench's public transfer view.

    Returns None when the peer is unreachable or answers anything but 200;
    callers turn that into a 202 待核 continuation.
    """
    if not peer_url:
        return None
    try:
        status, value = request_json(peer_url, 'GET', f'/clamp-transfers/{transfer_id}')
    except PeerUnavailable:
        return None
    if status != 200 or not isinstance(value, dict):
        return None
    return value


def _verify_single_original(db, set_id, body):
    config = get_set_configuration(db, set_id)
    if len(config.roots) != 1:
        raise BusinessError(409, 'clamp_requires_single_original', set_id=set_id,
                            roots=config.roots)
    rows = db.execute('SELECT piece_id, decision_id FROM duties WHERE set_id=?',
                      (set_id,)).fetchall()
    root = config.roots[0]
    if (len(rows) != 1 or rows[0][1] is not None or rows[0][0] != root):
        raise BusinessError(409, 'clamp_requires_single_original', set_id=set_id,
                            pieces=[row[0] for row in rows])
    return root


def register_transfer(db, value, cut_url):
    fields(value, ('request_id', 'set_id', 'trial_id', 'handoff_id'))
    transfer_id = identifier(value['request_id'], 'request_id')
    set_id = identifier(value['set_id'], 'set_id')
    trial_id = identifier(value['trial_id'], 'trial_id')
    handoff_id = identifier(value['handoff_id'], 'handoff_id')

    prior = _load_registration_row(db, transfer_id)
    if prior is not None:
        if (prior['set_id'], prior['trial_id'], prior['handoff_id']) != (set_id, trial_id, handoff_id):
            raise BusinessError(409, 'clamp_transfer_conflict', transfer_id=transfer_id)
        return 200, prior

    same_set = db.execute('SELECT transfer_id FROM clamp_transfers WHERE set_id=?',
                          (set_id,)).fetchone()
    if same_set is not None:
        raise BusinessError(409, 'clamp_registered_for_set', set_id=set_id,
                            transfer_id=same_set[0])

    # The sample must be an unsigned set containing exactly one original piece.
    _verify_single_original(db, set_id, value)
    signed = db.execute("SELECT 1 FROM release_requests WHERE set_id=? AND state='signed'",
                         (set_id,)).fetchone()
    if signed is not None:
        raise BusinessError(409, 'set_already_signed', set_id=set_id)

    trial_row = db.execute('SELECT set_id, piece_id, payload FROM trials WHERE request_id=?',
                           (trial_id,)).fetchone()
    if trial_row is None:
        raise BusinessError(404, 'unknown_trial', trial_id=trial_id)
    trial_set, trial_piece, trial_payload = trial_row
    trial = json.loads(trial_payload)
    if trial_set != set_id or trial.get('outcome') != 'passed' \
            or not trial.get('deviations', {}).get('passed'):
        raise BusinessError(409, 'clamp_trial_not_passed', trial_id=trial_id)
    bound_handoff = trial.get('observation', {}).get('handoff', {})
    if bound_handoff.get('handoff_id') != handoff_id:
        # The trial did not pass on this production handoff.  Confirm against
        # the cut library when reachable so unknown references stay 404.
        peer_ok = False
        if cut_url:
            try:
                status, peer_handoff = request_json(
                    cut_url, 'GET', f'/handoffs/{set_id}/{trial_piece}')
            except Exception:
                peer_handoff = None
                status = None
            if status == 200:
                peer_ok = peer_handoff.get('handoff_id') == handoff_id
                if not peer_ok:
                    raise BusinessError(404, 'unknown_handoff', handoff_id=handoff_id)
            elif status == 404:
                raise BusinessError(404, 'unknown_handoff', handoff_id=handoff_id)
        if not peer_ok:
            raise BusinessError(404, 'unknown_handoff', handoff_id=handoff_id)
    else:
        # The trial snapshot already binds the handoff; still cross-check the
        # original cut library when the link is up.
        if cut_url:
            try:
                status, peer_handoff = request_json(
                    cut_url, 'GET', f'/handoffs/{set_id}/{trial_piece}')
            except Exception:
                status = None
            if status == 404:
                raise BusinessError(404, 'unknown_handoff', handoff_id=handoff_id)
            if status == 200 and peer_handoff.get('handoff_id') != handoff_id:
                raise BusinessError(409, 'handoff_mismatch', handoff_id=handoff_id)

    record = {
        'transfer_id': transfer_id,
        'request_id': transfer_id,
        'set_id': set_id,
        'trial_id': trial_id,
        'handoff_id': handoff_id,
        'side': DELIVERY,
        'state': 'registered',
        'receipt_id': f'clamp-register-{transfer_id}',
    }
    with fit_transaction(db):
        if _load_registration_row(db, transfer_id) is not None:
            raise BusinessError(409, 'clamp_transfer_conflict', transfer_id=transfer_id)
        if db.execute('SELECT 1 FROM clamp_transfers WHERE set_id=?', (set_id,)).fetchone():
            raise BusinessError(409, 'clamp_registered_for_set', set_id=set_id)
        db.execute('INSERT INTO clamp_transfers VALUES (?, ?, ?, ?, ?, ?)',
                   (transfer_id, transfer_id, set_id, trial_id, handoff_id, json_text(record)))
    return 201, record


def delivery_view(db, transfer_id):
    reg = get_registration(db, transfer_id)
    return {
        'transfer_id': transfer_id,
        'set_id': reg['set_id'],
        'handoff_id': reg['handoff_id'],
        'trial_id': reg['trial_id'],
        'side': DELIVERY,
        'events': event_receipts(db, transfer_id),
    }


def delivery_close(db, transfer_id, value):
    request_id, handoff_id = parse_action_body(value)
    reg = get_registration(db, transfer_id)
    if handoff_id != reg['handoff_id']:
        raise BusinessError(409, 'handoff_mismatch', transfer_id=transfer_id,
                            handoff_id=handoff_id)
    prior = find_action(db, transfer_id, request_id, CLOSE)
    if prior is not None:
        if prior['handoff_id'] != handoff_id:
            raise BusinessError(409, 'clamp_request_conflict', request_id=request_id)
        return 200, prior['receipt']
    with fit_transaction(db):
        prior = find_action(db, transfer_id, request_id, CLOSE)
        if prior is not None:
            return 200, prior['receipt']
        receipt = build_receipt(reg, request_id, DELIVERY, CLOSE)
        insert_action(db, transfer_id, request_id, CLOSE, DELIVERY, handoff_id, receipt)
    return 201, receipt


def claim_grant(db, transfer_id, side, request_id, handoff_id):
    """Atomically decide the single exclusive open qualification.

    Must run inside a write transaction.  Returns 'granted', 'already' or
    'superseded'; raises 409 grant_contested when another active original
    request still holds the qualification.
    """
    reg = _load_registration_row(db, transfer_id)
    if reg is None:
        raise BusinessError(404, 'unknown_clamp_transfer', transfer_id=transfer_id)
    if reg['handoff_id'] != handoff_id:
        raise BusinessError(409, 'handoff_mismatch', transfer_id=transfer_id,
                            handoff_id=handoff_id)
    row = db.execute('SELECT winner_side, winner_request_id FROM clamp_grants '
                     'WHERE transfer_id=?', (transfer_id,)).fetchone()
    if row is None:
        db.execute('INSERT INTO clamp_grants(transfer_id, winner_side, winner_request_id, state) '
                   'VALUES (?, ?, ?, ?)', (transfer_id, side, request_id, 'granted'))
        return 'granted'
    winner_side, winner_request = row
    if (winner_side, winner_request) == (side, request_id):
        return 'already'
    # A delivery verification grant may be superseded only after its one
    # verification open has been followed by the original clamp re-close.
    if winner_side == DELIVERY:
        open_row = db.execute(
            "SELECT id FROM clamp_actions WHERE transfer_id=? AND request_id=? "
            "AND kind=? AND side=?", (transfer_id, winner_request, OPEN, DELIVERY)).fetchone()
        if open_row is not None:
            reclosed = db.execute(
                'SELECT 1 FROM clamp_actions WHERE transfer_id=? AND kind=? AND id>? LIMIT 1',
                (transfer_id, CLOSE, open_row[0])).fetchone()
            if reclosed is not None:
                db.execute('UPDATE clamp_grants SET winner_side=?, winner_request_id=?, '
                           "state='granted' WHERE transfer_id=?",
                           (side, request_id, transfer_id))
                return 'superseded'
    raise BusinessError(409, 'grant_contested', transfer_id=transfer_id,
                        winner_side=winner_side, winner_request_id=winner_request,
                        requested_side=side, request_id=request_id)


def delivery_authorize(db, transfer_id, value, cut_url):
    request_id, handoff_id = parse_action_body(value)
    reg = get_registration(db, transfer_id)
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
        raise BusinessError(409, 'clamp_not_closed', side=DELIVERY, transfer_id=transfer_id)
    if own['has_open']:
        raise BusinessError(409, 'delivery_open_already_used', transfer_id=transfer_id)

    peer = fetch_peer_view(cut_url, transfer_id)
    if peer is None:
        return 202, {'state': 'pending', 'reason': 'peer_unavailable',
                     'transfer_id': transfer_id, 'side': DELIVERY, 'request_id': request_id}
    peer_life = lifecycle(peer.get('events', []))
    if not peer_life['closes']:
        return 202, {'state': 'pending', 'reason': 'transport_close_unverified',
                     'transfer_id': transfer_id, 'side': DELIVERY, 'request_id': request_id}
    if peer_life['has_open']:
        raise BusinessError(409, 'handoff_completed', transfer_id=transfer_id)

    with fit_transaction(db):
        prior = find_action(db, transfer_id, request_id, AUTHORIZE)
        if prior is not None:
            return 200, prior['receipt']
        claim_grant(db, transfer_id, DELIVERY, request_id, handoff_id)
        receipt = build_receipt(reg, request_id, DELIVERY, AUTHORIZE)
        insert_action(db, transfer_id, request_id, AUTHORIZE, DELIVERY, handoff_id, receipt)
    return 201, receipt


def delivery_open(db, transfer_id, value, cut_url):
    request_id, handoff_id = parse_action_body(value)
    reg = get_registration(db, transfer_id)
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
        raise BusinessError(409, 'delivery_open_already_used', transfer_id=transfer_id)
    if not own['closes']:
        raise BusinessError(409, 'clamp_not_closed', side=DELIVERY, transfer_id=transfer_id)
    # An already granted original request may open once even while the peer
    # link is down; only reject if the transport bench already completed.
    peer = fetch_peer_view(cut_url, transfer_id)
    if peer is not None and lifecycle(peer.get('events', []))['has_open']:
        raise BusinessError(409, 'handoff_completed', transfer_id=transfer_id)

    with fit_transaction(db):
        prior = find_action(db, transfer_id, request_id, OPEN)
        if prior is not None:
            return 200, prior['receipt']
        receipt = build_receipt(reg, request_id, DELIVERY, OPEN)
        insert_action(db, transfer_id, request_id, OPEN, DELIVERY, handoff_id, receipt)
    return 201, receipt


def grant_endpoint(db, transfer_id, value):
    fields(value, ('request_id', 'side', 'handoff_id'))
    request_id = identifier(value['request_id'], 'request_id')
    side = identifier(value['side'], 'side')
    handoff_id = identifier(value['handoff_id'], 'handoff_id')
    if side not in ('delivery', 'transport'):
        raise BusinessError(400, 'invalid_side', side=side)
    with fit_transaction(db):
        decision = claim_grant(db, transfer_id, side, request_id, handoff_id)
    return 200, {'decision': decision, 'transfer_id': transfer_id,
                 'side': side, 'request_id': request_id}


def gather_clamp_evidence(db, registration, cut_url):
    """Return (transport_open_receipt, delivery_supporting_close_receipt).

    Raises ClampEvidencePending while either side's required original fact is
    missing or the cut bench cannot be queried.
    """
    transfer_id = registration['transfer_id']
    peer = fetch_peer_view(cut_url, transfer_id)
    if peer is None:
        raise ClampEvidencePending('transport_view_unavailable')
    transport_life = lifecycle(peer.get('events', []))
    if transport_life['last_open'] is None:
        raise ClampEvidencePending('transport_not_opened')
    delivery_life = lifecycle(event_receipts(db, transfer_id))
    if delivery_life['supporting_close'] is None:
        raise ClampEvidencePending('delivery_not_supporting')
    return transport_life['last_open'], delivery_life['supporting_close']
