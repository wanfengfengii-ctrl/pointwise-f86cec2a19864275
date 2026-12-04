from dataclasses import dataclass

from pattern.pieces import PieceSpec


@dataclass(frozen=True)
class CutPlan:
    outline: list[dict]
    holes: list[dict]


def _positions(rules):
    return [{'name': rule.name, 'point': rule.point.payload()} for rule in rules]


def build_cut_plan(piece: PieceSpec):
    return CutPlan(outline=_positions(piece.outline), holes=_positions(piece.holes))
