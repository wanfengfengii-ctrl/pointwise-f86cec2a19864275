import json
from dataclasses import asdict, dataclass

from assembly.joints import check_joints
from assembly.readiness import evaluate_readiness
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


def sign_release(db, value):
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
    if not readiness.ready:
        if prior is None:
            db.execute('INSERT INTO release_requests VALUES (?, ?, ?, NULL)', (request_id, set_id, 'pending'))
        return 202, pending_payload(request_id, config, readiness)
    revision = get_frozen_revision(db, config.revision_id)
    joints = check_joints(readiness.passed, revision.joints)
    if not joints.passed:
        raise BusinessError(409, 'joint_mismatch', joints=joints.joints)
    receipt = ReleaseReceipt(request_id, set_id, config.revision_id, 'signed', f'release-{request_id}',
                             readiness.passed, joints.joints, True, [])
    payload = asdict(receipt)
    db.execute('''INSERT INTO release_requests VALUES (?, ?, ?, ?)
                  ON CONFLICT(request_id) DO UPDATE SET state=excluded.state, payload=excluded.payload''',
               (request_id, set_id, 'signed', json_text(payload)))
    return 201, payload
