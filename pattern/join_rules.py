from dataclasses import dataclass

from pattern.measurements import PointMm, parse_point_mm
from workshop_http import BusinessError, fields, identifier, integer, sequence


@dataclass(frozen=True)
class JointRule:
    name: str
    left: tuple[str, str]
    right: tuple[str, str]
    target: PointMm
    tolerance: int

    def payload(self):
        return {
            'name': self.name, 'left': {'slot': self.left[0], 'hole': self.left[1]},
            'right': {'slot': self.right[0], 'hole': self.right[1]},
            'target': self.target.payload(), 'tolerance': self.tolerance,
        }


def _anchor(value, pieces):
    fields(value, ('slot', 'hole'))
    slot = identifier(value['slot'], 'slot')
    hole = identifier(value['hole'], 'hole')
    if slot not in pieces or hole not in {rule.name for rule in pieces[slot].holes}:
        raise BusinessError(400, 'unknown_joint_anchor', slot=slot, hole=hole)
    return slot, hole


def validate_joint_rules(value, pieces):
    rules = []
    names = set()
    for item in sequence(value, 'joints'):
        fields(item, ('name', 'left', 'right', 'target', 'tolerance'))
        name = identifier(item['name'], 'joint')
        if name in names:
            raise BusinessError(400, 'duplicate_joint', name=name)
        left = _anchor(item['left'], pieces)
        right = _anchor(item['right'], pieces)
        if left == right:
            raise BusinessError(400, 'same_joint_endpoint', name=name)
        names.add(name)
        rules.append(JointRule(name, left, right, parse_point_mm(item['target'], 'target'),
                               integer(item['tolerance'], 'tolerance', 0)))
    return tuple(rules)


def joint_anchor_keys(rules, slot):
    return sorted({hole for rule in rules for root, hole in (rule.left, rule.right) if root == slot})
