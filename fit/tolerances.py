from dataclasses import dataclass

from fit.observations import TrialObservation
from pattern.measurements import parse_point_mm
from pattern.pieces import PieceSpec


@dataclass(frozen=True)
class DeviationReport:
    passed: bool
    points: list[dict]


def measure_deviations(observation: TrialObservation, piece: PieceSpec):
    results = []
    for rule in piece.measurements:
        error = parse_point_mm(observation.corrected[rule.name], rule.name) - rule.point
        results.append({
            'name': rule.name, 'absolute_axes': [abs(error.x), abs(error.y)],
            'max_error': error.magnitude(), 'tolerance': rule.tolerance,
            'passed': error.magnitude() <= rule.tolerance,
        })
    return DeviationReport(all(point['passed'] for point in results), results)
