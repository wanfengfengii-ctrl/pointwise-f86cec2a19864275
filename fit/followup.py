from dataclasses import asdict, dataclass

from fit.store import (fit_transaction, load_children, load_confirmation, load_followup,
                       load_trial_by_request, save_confirmation)
from pattern.pieces import get_piece_spec
from workshop_http import BusinessError, PeerUnavailable, fields, fingerprint, identifier, request_json, sequence


@dataclass(frozen=True)
class ReplacementDuty:
    set_id: str
    piece_id: str
    revision_id: str
    slot: str
    root_slot: str
    parent_piece_id: str | None
    decision_id: str | None
    anchors: dict[str, str]


def get_replacement_duties(db, trial_id):
    if load_trial_by_request(db, trial_id) is None:
        raise BusinessError(404, 'unknown_trial', request_id=trial_id)
    return [ReplacementDuty(**row) for row in load_children(db, trial_id)]


def get_replacement_duty(db, set_id, piece_id):
    row = load_followup(db, set_id, piece_id)
    if row is None:
        raise BusinessError(404, 'unknown_duty', set_id=set_id, piece_id=piece_id)
    return ReplacementDuty(**row)


def build_replacement_duties(db, parent, trial_id, outcome, children, revision):
    expected_count = {'split': 2, 'recut': 1}[outcome]
    if len(sequence(children, 'children')) != expected_count:
        raise BusinessError(400, 'incorrect_replacement_count', expected=expected_count)
    assigned_anchors = set()
    assigned_pieces = set()
    result = []
    for child in children:
        fields(child, ('piece_id', 'slot', 'anchors'))
        piece_id = identifier(child['piece_id'], 'piece_id')
        if piece_id in assigned_pieces or load_followup(db, parent.set_id, piece_id) is not None:
            raise BusinessError(409, 'replacement_piece_exists', piece_id=piece_id)
        slot = identifier(child['slot'], 'slot')
        piece = get_piece_spec(revision.pieces, slot)
        holes = {rule.name for rule in piece.holes}
        anchors = child['anchors']
        if not isinstance(anchors, dict):
            raise BusinessError(400, 'invalid_anchor_assignment', piece_id=piece_id)
        local_holes = set()
        for origin, local in anchors.items():
            local = identifier(local, 'hole')
            if (origin not in parent.anchors or origin in assigned_anchors
                    or local not in holes or local in local_holes):
                raise BusinessError(400, 'invalid_anchor_assignment', anchor=origin, piece_id=piece_id)
            assigned_anchors.add(origin)
            local_holes.add(local)
        assigned_pieces.add(piece_id)
        result.append(ReplacementDuty(parent.set_id, piece_id, parent.revision_id, slot,
                                      parent.root_slot, parent.piece_id, trial_id, anchors))
    if assigned_anchors != set(parent.anchors):
        raise BusinessError(400, 'unassigned_joint_anchor', anchors=sorted(set(parent.anchors) - assigned_anchors))
    return result


def confirm_intake(db, duty, receipt):
    if receipt.get('duty') != asdict(duty) or not isinstance(receipt.get('intake_id'), str):
        raise BusinessError(502, 'intake_evidence_mismatch', piece_id=duty.piece_id)
    intake_id = receipt['intake_id']
    confirmed = load_confirmation(db, duty.set_id, duty.piece_id)
    if confirmed is not None and confirmed != intake_id:
        raise BusinessError(409, 'different_intake_for_duty', piece_id=duty.piece_id)
    if confirmed is None:
        save_confirmation(db, duty.set_id, duty.piece_id, intake_id)
    return intake_id


def dispatch_followup(db, cut_url, trial_id, delivery_id, piece_ids=None):
    duties = get_replacement_duties(db, trial_id)
    by_piece = {duty.piece_id: duty for duty in duties}
    if piece_ids is not None:
        if set(piece_ids) - by_piece.keys():
            raise BusinessError(400, 'not_a_child_of_trial', request_id=trial_id)
        duties = [by_piece[piece_id] for piece_id in piece_ids]
    results = []
    for duty in duties:
        request_id = 'd-' + fingerprint([trial_id, delivery_id, duty.set_id, duty.piece_id])
        message = {'request_id': request_id, 'set_id': duty.set_id, 'piece_id': duty.piece_id}
        try:
            status, reply = request_json(cut_url, 'POST', '/cuts/accept', message)
        except PeerUnavailable:
            results.append({'piece_id': duty.piece_id, 'state': 'unconfirmed', 'error': 'peer_unavailable'})
            continue
        if status not in (200, 201):
            results.append({'piece_id': duty.piece_id, 'state': 'unconfirmed', 'error': reply.get('error', 'peer_rejected')})
            continue
        with fit_transaction(db):
            intake_id = confirm_intake(db, duty, reply)
        results.append({'piece_id': duty.piece_id, 'state': 'accepted', 'intake_id': intake_id})
    return results
