from dataclasses import asdict, dataclass

from bench.assignment import get_fixture_use
from bench.return_log import get_fixture_return, return_fixture
from fit.followup import build_replacement_duties, get_replacement_duties, get_replacement_duty
from fit.observations import build_observation
from fit.store import load_piece_decision, load_trial_by_request, save_followup, save_trial_decision
from fit.tolerances import measure_deviations
from pattern.pieces import get_piece_spec
from pattern.revisions import get_frozen_revision
from workshop_http import BusinessError, fields, fingerprint, identifier


@dataclass(frozen=True)
class TrialDecision:
    request_id: str
    outcome: str
    observation: dict
    deviations: dict
    fixture_return: dict


def get_trial_decision(db, request_id):
    row = load_trial_by_request(db, request_id)
    if row is None:
        raise BusinessError(404, 'unknown_trial', request_id=request_id)
    result = row[1]
    result['children'] = [asdict(duty) for duty in get_replacement_duties(db, request_id)]
    return result


def submit_trial(db, trial):
    fields(trial, ('request_id', 'set_id', 'piece_id', 'revision_id', 'readings'), ('decision',))
    request_id = identifier(trial['request_id'], 'request_id')
    set_id = identifier(trial['set_id'], 'set_id')
    piece_id = identifier(trial['piece_id'], 'piece_id')
    identifier(trial['revision_id'], 'revision_id')
    signature = fingerprint(trial)
    prior = load_trial_by_request(db, request_id)
    if prior is not None:
        if prior[0] != signature:
            raise BusinessError(409, 'trial_request_conflict', request_id=request_id)
        return False
    use = get_fixture_use(db, request_id)
    if use is None or get_fixture_return(db, request_id) is not None:
        raise BusinessError(409, 'no_active_fixture_use', request_id=request_id)
    if load_piece_decision(db, set_id, piece_id) is not None:
        raise BusinessError(409, 'piece_already_decided', piece_id=piece_id)
    handoff_duty = use.handoff['duty']
    revision = get_frozen_revision(db, handoff_duty['revision_id'])
    observation = build_observation(use, trial, revision)
    piece = get_piece_spec(revision.pieces, handoff_duty['slot'])
    deviations = measure_deviations(observation, piece)
    children = []
    if deviations.passed:
        if 'decision' in trial:
            raise BusinessError(400, 'replacement_on_passing_trial')
        outcome = 'passed'
    else:
        proposal = trial.get('decision')
        if proposal is None:
            raise BusinessError(409, 'replacement_required', deviations=asdict(deviations))
        fields(proposal, ('kind', 'children'))
        outcome = proposal['kind']
        if outcome not in ('split', 'recut'):
            raise BusinessError(400, 'invalid_replacement_kind')
        parent = get_replacement_duty(db, set_id, piece_id)
        children = build_replacement_duties(db, parent, request_id, outcome, proposal['children'], revision)
    returned = return_fixture(db, use)
    decision = TrialDecision(request_id, outcome, asdict(observation), asdict(deviations), returned)
    save_trial_decision(db, request_id, set_id, piece_id, signature, asdict(decision))
    for ordinal, child in enumerate(children):
        save_followup(db, asdict(child), ordinal)
    return True
