import json
from dataclasses import dataclass

from pattern.join_rules import JointRule, validate_joint_rules
from pattern.pieces import PieceSpec, validate_piece_specs
from workshop_http import BusinessError, fields, identifier, json_text


@dataclass(frozen=True)
class PatternRevision:
    revision_id: str
    pieces: dict[str, PieceSpec]
    joints: tuple[JointRule, ...]

    def payload(self):
        return {
            'revision_id': self.revision_id,
            'pieces': [piece.payload() for piece in self.pieces.values()],
            'joints': [rule.payload() for rule in self.joints],
        }


def build_revision(value):
    fields(value, ('revision_id', 'pieces', 'joints'))
    revision_id = identifier(value['revision_id'], 'revision_id')
    pieces = validate_piece_specs(value['pieces'])
    return PatternRevision(revision_id, pieces, validate_joint_rules(value['joints'], pieces))


def save_frozen_revision(db, revision):
    payload = json_text(revision.payload())
    prior = db.execute('SELECT payload FROM revisions WHERE revision_id=?', (revision.revision_id,)).fetchone()
    if prior is not None:
        if prior[0] != payload:
            raise BusinessError(409, 'frozen_revision_conflict', revision_id=revision.revision_id)
        return False
    db.execute('INSERT INTO revisions VALUES (?, ?)', (revision.revision_id, payload))
    return True


def get_frozen_revision(db, revision_id):
    row = db.execute('SELECT payload FROM revisions WHERE revision_id=?', (revision_id,)).fetchone()
    if row is None:
        raise BusinessError(404, 'unknown_revision', revision_id=revision_id)
    return build_revision(json.loads(row[0]))
