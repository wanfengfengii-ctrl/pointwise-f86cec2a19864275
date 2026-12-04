from dataclasses import dataclass

from fit.observations import get_observed_anchor
from workshop_http import BusinessError


@dataclass(frozen=True)
class JointReport:
    passed: bool
    joints: list[dict]


def _observed_anchors(leaves):
    endpoints = {}
    for leaf in leaves:
        for root_hole, local_hole in leaf['anchors'].items():
            key = leaf['root_slot'], root_hole
            if key in endpoints:
                raise BusinessError(409, 'ambiguous_joint_anchor', slot=key[0], hole=key[1])
            endpoints[key] = (leaf['piece_id'], local_hole, get_observed_anchor(leaf['observation'], local_hole))
    return endpoints


def check_joints(leaves, rules):
    endpoints = _observed_anchors(leaves)
    results = []
    for rule in rules:
        for key in (rule.left, rule.right):
            if key not in endpoints:
                raise BusinessError(409, 'missing_joint_anchor', slot=key[0], hole=key[1])
        left_piece, left_hole, left = endpoints[rule.left]
        right_piece, right_hole, right = endpoints[rule.right]
        actual = right - left
        error = (actual - rule.target).magnitude()
        results.append({
            'name': rule.name,
            'left': {'piece_id': left_piece, 'hole': left_hole, 'point': left.payload()},
            'right': {'piece_id': right_piece, 'hole': right_hole, 'point': right.payload()},
            'actual': actual.payload(), 'target': rule.target.payload(),
            'max_error': error, 'tolerance': rule.tolerance, 'passed': error <= rule.tolerance,
        })
    return JointReport(all(item['passed'] for item in results), results)
