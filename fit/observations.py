from dataclasses import dataclass

from bench.assignment import FixtureUse
from pattern.measurements import parse_point_mm
from pattern.pieces import get_piece_spec
from workshop_http import BusinessError, fields


@dataclass(frozen=True)
class TrialObservation:
    handoff: dict
    fixture_id: str
    calibration: dict
    origin: list[int]
    raw: dict[str, list[int]]
    corrected: dict[str, list[int]]


def build_observation(use: FixtureUse, trial, revision):
    duty = use.handoff['duty']
    if (trial['set_id'], trial['piece_id']) != (duty['set_id'], duty['piece_id']):
        raise BusinessError(409, 'trial_piece_mismatch', trial_id=use.trial_id)
    if trial['revision_id'] != duty['revision_id'] or revision.revision_id != duty['revision_id']:
        raise BusinessError(409, 'trial_revision_mismatch', revision_id=duty['revision_id'])
    piece = get_piece_spec(revision.pieces, duty['slot'])
    points = [rule.name for rule in piece.measurements]
    fields(trial['readings'], points)
    offset = parse_point_mm(use.calibration['offset'], 'offset')
    raw = {}
    corrected = {}
    for name in points:
        reading = parse_point_mm(trial['readings'][name], name)
        raw[name] = reading.payload()
        corrected[name] = (reading - offset).payload()
    return TrialObservation(use.handoff, use.fixture_id, use.calibration, piece.origin.payload(), raw, corrected)


def get_observed_anchor(observation, hole):
    if hole not in observation['corrected']:
        raise BusinessError(409, 'missing_observed_anchor', hole=hole)
    local = parse_point_mm(observation['corrected'][hole], hole)
    return parse_point_mm(observation['origin'], 'origin') + local
