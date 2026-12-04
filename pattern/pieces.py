from dataclasses import dataclass

from pattern.measurements import MeasurementRule, PointMm, parse_point_mm, validate_measurement_rules
from workshop_http import BusinessError, fields, identifier, integer, sequence


@dataclass(frozen=True)
class PieceSpec:
    name: str
    width: int
    height: int
    origin: PointMm
    outline: tuple[MeasurementRule, ...]
    holes: tuple[MeasurementRule, ...]

    @property
    def measurements(self):
        return self.outline + self.holes

    def payload(self):
        return {
            'name': self.name, 'width': self.width, 'height': self.height,
            'origin': self.origin.payload(),
            'outline': [rule.payload() for rule in self.outline],
            'holes': [rule.payload() for rule in self.holes],
        }


def _build_piece(value):
    fields(value, ('name', 'width', 'height', 'origin', 'outline', 'holes'))
    name = identifier(value['name'], 'slot')
    width = integer(value['width'], 'width', 1)
    height = integer(value['height'], 'height', 1)
    origin = parse_point_mm(value['origin'], 'origin')
    outline = validate_measurement_rules(value['outline'], width, height, 'outline', 3)
    holes = validate_measurement_rules(value['holes'], width, height, 'holes')
    if {rule.name for rule in outline} & {rule.name for rule in holes}:
        raise BusinessError(400, 'duplicate_measurement', slot=name)
    vertices = [rule.point for rule in outline]
    if len(vertices) != len(set(vertices)):
        raise BusinessError(400, 'duplicate_outline_vertex', slot=name)
    doubled_area = sum(left.x * right.y - right.x * left.y
                       for left, right in zip(vertices, vertices[1:] + vertices[:1]))
    if not doubled_area:
        raise BusinessError(400, 'degenerate_outline', slot=name)
    return PieceSpec(name, width, height, origin, outline, holes)


def validate_piece_specs(value):
    pieces = {}
    for item in sequence(value, 'pieces', 1):
        piece = _build_piece(item)
        if piece.name in pieces:
            raise BusinessError(400, 'duplicate_piece_name', slot=piece.name)
        pieces[piece.name] = piece
    return pieces


def get_piece_spec(pieces, name):
    if name not in pieces:
        raise BusinessError(404, 'unknown_slot', slot=name)
    return pieces[name]
