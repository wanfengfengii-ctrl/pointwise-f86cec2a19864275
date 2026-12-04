from dataclasses import asdict, dataclass

from cut.execution import check_production_record, get_production_record
from cut.intake import get_intake
from cut.store import load_handoff, save_handoff, save_production
from workshop_http import BusinessError, fields, identifier


@dataclass(frozen=True)
class HandoffReceipt:
    handoff_id: str
    intake_id: str
    duty: dict
    production: dict


def return_piece(db, value):
    fields(value, ('intake_id', 'set_id', 'piece_id', 'production'))
    intake = get_intake(db, identifier(value['intake_id'], 'intake_id'))
    set_id = identifier(value['set_id'], 'set_id')
    piece_id = identifier(value['piece_id'], 'piece_id')
    production = check_production_record(intake, set_id, piece_id, value['production'])
    prior = load_handoff(db, set_id, piece_id)
    if prior is not None:
        if prior['intake_id'] != intake.intake_id or get_production_record(db, intake.intake_id) != production:
            raise BusinessError(409, 'handoff_conflict', piece_id=piece_id)
        return HandoffReceipt(**prior), False
    record = asdict(production)
    receipt = HandoffReceipt(f'handoff-{intake.intake_id}', intake.intake_id, intake.duty, record)
    save_production(db, intake.intake_id, record)
    save_handoff(db, asdict(receipt))
    return receipt, True


def get_handoff(db, set_id, piece_id):
    value = load_handoff(db, set_id, piece_id)
    if value is None:
        raise BusinessError(404, 'piece_not_returned', set_id=set_id, piece_id=piece_id)
    return HandoffReceipt(**value)
