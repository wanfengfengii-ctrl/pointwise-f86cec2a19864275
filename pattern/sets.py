import json
from dataclasses import asdict, dataclass

from pattern.pieces import get_piece_spec
from pattern.revisions import get_frozen_revision
from workshop_http import BusinessError, fields, identifier, json_text, unique_ids


@dataclass(frozen=True)
class SetConfiguration:
    set_id: str
    revision_id: str
    roots: list[str]
    configuration: dict


def get_set_configuration(db, set_id):
    row = db.execute('SELECT payload FROM workshop_sets WHERE set_id=?', (set_id,)).fetchone()
    if row is None:
        raise BusinessError(404, 'unknown_set', set_id=set_id)
    return SetConfiguration(**json.loads(row[0]))


def initialize_set(db, value):
    fields(value, ('set_id', 'revision_id', 'roots', 'configuration'))
    set_id = identifier(value['set_id'], 'set_id')
    if db.execute('SELECT 1 FROM workshop_sets WHERE set_id=?', (set_id,)).fetchone():
        return get_set_configuration(db, set_id), False
    revision_id = identifier(value['revision_id'], 'revision_id')
    roots = unique_ids(value['roots'], 'roots', 1)
    if not isinstance(value['configuration'], dict):
        raise BusinessError(400, 'invalid_configuration')
    revision = get_frozen_revision(db, revision_id)
    for root in roots:
        get_piece_spec(revision.pieces, root)
    endpoints = {slot for joint in revision.joints for slot, _ in (joint.left, joint.right)}
    if endpoints - set(roots):
        raise BusinessError(400, 'joint_root_missing', slots=sorted(endpoints - set(roots)))
    config = SetConfiguration(set_id, revision_id, roots, value['configuration'])
    db.execute('INSERT INTO workshop_sets VALUES (?, ?, ?)', (set_id, revision_id, json_text(asdict(config))))
    return config, True
