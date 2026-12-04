from dataclasses import dataclass

from workshop_http import BusinessError, fields, identifier, integer, sequence


@dataclass(frozen=True)
class PointMm:
    x: int
    y: int

    def payload(self):
        return [self.x, self.y]

    def __add__(self, other):
        return PointMm(self.x + other.x, self.y + other.y)

    def __sub__(self, other):
        return PointMm(self.x - other.x, self.y - other.y)

    def magnitude(self):
        return max(abs(self.x), abs(self.y))


@dataclass(frozen=True)
class MeasurementRule:
    name: str
    point: PointMm
    tolerance: int

    def payload(self):
        return {'name': self.name, 'point': self.point.payload(), 'tolerance': self.tolerance}


def parse_point_mm(value, field):
    if not isinstance(value, list) or len(value) != 2:
        raise BusinessError(400, 'invalid_point', field=field)
    return PointMm(integer(value[0], field), integer(value[1], field))


def validate_measurement_rules(rows, width, height, field, minimum=0):
    rules = []
    names = set()
    for item in sequence(rows, field, minimum):
        fields(item, ('name', 'point', 'tolerance'))
        name = identifier(item['name'], field)
        point = parse_point_mm(item['point'], name)
        tolerance = integer(item['tolerance'], 'tolerance', 0)
        if name in names:
            raise BusinessError(400, 'duplicate_measurement', name=name)
        if not (0 <= point.x <= width and 0 <= point.y <= height):
            raise BusinessError(400, 'point_outside_piece', name=name)
        names.add(name)
        rules.append(MeasurementRule(name, point, tolerance))
    return tuple(rules)
