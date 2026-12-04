import json
from dataclasses import asdict, dataclass

from assembly.clamp import (ClampEvidencePending, gather_clamp_evidence,
                            get_clamp_registration_by_set)
from assembly.joints import check_joints
from assembly.readiness import evaluate_readiness
from fit.store import fit_transaction
from pattern.revisions import get_frozen_revision
from pattern.sets import get_set_configuration
from workshop_http import BusinessError, fields, identifier, json_text


@dataclass(frozen=True)
class ReleaseReceipt:
    request_id: str
    set_id: str
    revision_id: str
    state: str
    first_receipt: str | None
    pieces: list[dict]
    joints: list[dict]
    ready: bool
    blockers: list[dict]


def get_saved_release_request(db, request_id):
    return db.execute('SELECT set_id, state, payload FROM release_requests WHERE request_id=?', (request_id,)).fetchone()


def pending_release(db, request_id, set_id):
    config = get_set_configuration(db, set_id)
    readiness = evaluate_readiness(db, config)
    return pending_payload(request_id, config, readiness)


def pending_payload(request_id, config, readiness):
    return asdict(ReleaseReceipt(request_id, config.set_id, config.revision_id, 'pending', None,
                                 [], [], readiness.ready, readiness.blockers))


def _save_pending(db, request_id, set_id):
    with fit_transaction(db):
        db.execute('INSERT INTO release_requests VALUES (?, ?, ?, NULL)',
                   (request_id, set_id, 'pending'))


def _save_signed(db, request_id, set_id, payload):
    with fit_transaction(db):
        db.execute('''INSERT INTO release_requests VALUES (?, ?, ?, ?)
                      ON CONFLICT(request_id) DO UPDATE SET state=excluded.state, payload=excluded.payload''',
                   (request_id, set_id, 'signed', json_text(payload)))


def sign_release(db, value, peer=None):
    fields(value, ('request_id', 'set_id'))
    request_id = identifier(value['request_id'], 'request_id')
    set_id = identifier(value['set_id'], 'set_id')
    prior = get_saved_release_request(db, request_id)
    if prior is not None:
        if prior[0] != set_id:
            raise BusinessError(409, 'release_request_conflict', request_id=request_id)
        if prior[1] == 'signed':
            return 200, json.loads(prior[2])
    config = get_set_configuration(db, set_id)
    readiness = evaluate_readiness(db, config)
    pending = pending_payload(request_id, config, readiness)
    if not readiness.ready:
        if prior is None:
            _save_pending(db, request_id, set_id)
        return 202, pending
    revision = get_frozen_revision(db, config.revision_id)
    joints = check_joints(readiness.passed, revision.joints)
    if not joints.passed:
        raise BusinessError(409, 'joint_mismatch', joints=joints.joints)
    receipt = ReleaseReceipt(request_id, set_id, config.revision_id, 'signed', f'release-{request_id}',
                             readiness.passed, joints.joints, True, [])
    payload = asdict(receipt)
    registration = get_clamp_registration_by_set(db, set_id)
    if registration is not None:
        try:
            transport_open, delivery_close = gather_clamp_evidence(db, registration, peer)
        except ClampEvidencePending:
            if prior is None:
                _save_pending(db, request_id, set_id)
            return 202, pending
        payload['clamp_transfer'] = {
            'transfer_id': registration['transfer_id'],
            'transport_open': transport_open,
            'delivery_close': delivery_close,
        }
    _save_signed(db, request_id, set_id, payload)
    return 201, payload
