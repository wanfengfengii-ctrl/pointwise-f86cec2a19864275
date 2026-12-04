from dataclasses import dataclass

from cut.intake import IntakeReceipt
from cut.store import load_production
from workshop_http import BusinessError, fields, json_text


@dataclass(frozen=True)
class ProductionRecord:
    intake_id: str
    set_id: str
    piece_id: str
    outline: list[dict]
    holes: list[dict]


def check_production_record(intake: IntakeReceipt, set_id, piece_id, value):
    if (set_id, piece_id) != (intake.duty['set_id'], intake.duty['piece_id']):
        raise BusinessError(409, 'piece_does_not_belong_to_intake', intake_id=intake.intake_id)
    fields(value, ('outline', 'holes'))
    for operation in ('outline', 'holes'):
        if json_text(value[operation]) != json_text(intake.plan[operation]):
            raise BusinessError(400, 'production_check_mismatch', operation=operation)
    return ProductionRecord(intake.intake_id, set_id, piece_id, value['outline'], value['holes'])


def get_production_record(db, intake_id):
    value = load_production(db, intake_id)
    if value is None:
        raise BusinessError(404, 'unknown_production', intake_id=intake_id)
    return ProductionRecord(**value)
