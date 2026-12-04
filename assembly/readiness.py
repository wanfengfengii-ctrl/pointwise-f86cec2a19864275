from dataclasses import asdict, dataclass

from fit.followup import get_replacement_duties
from fit.store import load_confirmation, load_followup, load_piece_decision


@dataclass(frozen=True)
class ReadinessReport:
    ready: bool
    blockers: list[dict]
    passed: list[dict]


def evaluate_readiness(db, config):
    blockers = []
    passed = []
    stack = [(root, [], []) for root in reversed(config.roots)]
    while stack:
        piece_id, ancestors, decisions = stack.pop()
        lineage = ancestors + [piece_id]
        duty = load_followup(db, config.set_id, piece_id)
        if duty is None:
            blockers.append({'piece_id': piece_id, 'reason': 'missing_duty'})
            continue
        trial = load_piece_decision(db, config.set_id, piece_id)
        intake_id = load_confirmation(db, config.set_id, piece_id)
        if trial is None:
            reason = 'awaiting_acceptance' if intake_id is None else 'awaiting_trial'
            blockers.append({'piece_id': piece_id, 'reason': reason})
            continue
        if trial['outcome'] != 'passed':
            children = get_replacement_duties(db, trial['request_id'])
            count = 2 if trial['outcome'] == 'split' else 1
            if len(children) != count:
                blockers.append({'piece_id': piece_id, 'reason': 'unresolved_replacement'})
            for child in reversed(children):
                if (child.parent_piece_id, child.set_id, child.root_slot) != (piece_id, config.set_id, duty['root_slot']):
                    blockers.append({'piece_id': child.piece_id, 'reason': 'wrong_replacement_origin'})
                    continue
                stack.append((child.piece_id, lineage, decisions + [trial['request_id']]))
            continue
        observation = trial['observation']
        handoff = observation['handoff']
        if (intake_id is None or handoff['intake_id'] != intake_id or handoff['duty'] != duty
                or not trial['deviations']['passed']):
            blockers.append({'piece_id': piece_id, 'reason': 'unverified_pass'})
            continue
        passed.append({
            'piece_id': piece_id, 'slot': duty['slot'], 'root_slot': duty['root_slot'],
            'anchors': duty['anchors'], 'lineage': lineage, 'replacement_decisions': decisions,
            'trial_id': trial['request_id'], 'observation': observation, 'deviations': trial['deviations'],
        })
    return ReadinessReport(not blockers, blockers, passed)
