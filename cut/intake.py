from dataclasses import asdict, dataclass

from cut.layout import build_cut_plan
from cut.store import bind_intake_request, find_intake_by_request, find_intake_by_responsibility, save_intake
from pattern.pieces import get_piece_spec, validate_piece_specs
from workshop_http import BusinessError


@dataclass(frozen=True)
class IntakeReceipt:
    intake_id: str
    duty: dict
    plan: dict


def get_intake(db, request_id):
    payload = find_intake_by_request(db, request_id)
    if payload is None:
        raise BusinessError(404, 'unknown_intake', request_id=request_id)
    return IntakeReceipt(**payload)


def accept_cut(db, request_id, set_id, piece_id, descriptor):
    prior = find_intake_by_request(db, request_id)
    if prior is not None:
        duty = prior['duty']
        if (duty['set_id'], duty['piece_id']) != (set_id, piece_id):
            raise BusinessError(409, 'intake_request_conflict', request_id=request_id)
        return IntakeReceipt(**prior), False
    existing = find_intake_by_responsibility(db, set_id, piece_id)
    if existing is not None:
        bind_intake_request(db, request_id, existing['intake_id'])
        return IntakeReceipt(**existing), False
    if descriptor is None:
        raise BusinessError(404, 'unknown_duty', set_id=set_id, piece_id=piece_id)
    duty = descriptor['duty']
    if (duty['set_id'], duty['piece_id']) != (set_id, piece_id):
        raise BusinessError(502, 'peer_duty_mismatch')
    piece = get_piece_spec(validate_piece_specs([descriptor['spec']]), duty['slot'])
    receipt = IntakeReceipt(request_id, duty, asdict(build_cut_plan(piece)))
    save_intake(db, asdict(receipt))
    bind_intake_request(db, request_id, receipt.intake_id)
    return receipt, True
