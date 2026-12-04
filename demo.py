import json
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from assembly.service import build_workshop_server
from cut.service import build_cut_server
from workshop_http import request_json, server_url


SAMPLE_PATH = Path(__file__).parent / 'samples' / 'rehearsal.json'


@contextmanager
def serve(server):
    thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.03}, daemon=True)
    with server:
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


class WorkshopSession:
    def __init__(self, directory, relay_factory=None):
        self.sample = json.loads(SAMPLE_PATH.read_text(encoding='utf-8'))
        self.fit_db = Path(directory) / 'workshop.sqlite'
        self.cut_db = Path(directory) / 'cut.sqlite'
        self.relay_factory = relay_factory
        self.stack = None

    def start(self):
        if self.stack is not None:
            raise RuntimeError('workshop is already serving')
        with ExitStack() as stack:
            workshop = build_workshop_server(self.fit_db)
            self.fit_url = server_url(workshop)
            stack.callback(workshop.server_close)
            cut = stack.enter_context(serve(build_cut_server(self.cut_db, self.fit_url)))
            self.cut_url = server_url(cut)
            self.relay = None
            if self.relay_factory is not None:
                self.relay = stack.enter_context(serve(self.relay_factory(self.cut_url)))
            workshop.peer = self.cut_url if self.relay is None else server_url(self.relay)
            stack.enter_context(serve(workshop))
            self.stack = stack.pop_all()

    def stop(self):
        if self.stack is not None:
            self.stack.close()
            self.stack = None

    def restart(self):
        self.stop()
        self.start()

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    def fit(self, path, body=None, expected=200):
        return self._call(self.fit_url, path, body, expected)

    def cut(self, path, body=None, expected=200):
        return self._call(self.cut_url, path, body, expected)

    @staticmethod
    def _call(base, path, body, expected):
        status, result = request_json(base, 'GET' if body is None else 'POST', path, body)
        if status != expected:
            raise AssertionError((path, expected, status, result))
        return result

    def prepare(self, roots=None):
        self.fit('/patterns/freeze', self.sample['revision'], 201)
        config = dict(self.sample['set'])
        if roots is not None:
            config['roots'] = roots
        self.fit('/sets/init', config, 201)
        self.fit('/bench/fixtures', self.sample['fixture'], 201)
        self.fit('/bench/calibrations', self.sample['calibration'], 201)

    def accept(self, piece, request_id=None, expected=201):
        return self.cut('/cuts/accept', self.accept_message(piece, request_id), expected)

    @staticmethod
    def accept_message(piece, request_id=None):
        return {'request_id': request_id or 'cut-' + piece, 'set_id': 'rehearsal', 'piece_id': piece}

    def finish(self, intake, expected=201):
        duty = intake['duty']
        return self.cut('/cuts/return', {'intake_id': intake['intake_id'], 'set_id': duty['set_id'],
                                         'piece_id': duty['piece_id'], 'production': intake['plan']}, expected)

    def delivered(self, trial, piece):
        notice = next(item for item in trial['delivery'] if item['piece_id'] == piece)
        if notice['state'] != 'accepted':
            raise AssertionError(notice)
        return self.cut('/intakes/' + notice['intake_id'])

    def use(self, piece, trial_id, fixture='frame', expected=201):
        return self.fit('/bench/use', {'trial_id': trial_id, 'fixture_id': fixture,
                                      'set_id': 'rehearsal', 'piece_id': piece}, expected)

    def readings(self, slot, shift=0, offset=None):
        spec = next(piece for piece in self.sample['revision']['pieces'] if piece['name'] == slot)
        dx, dy = self.sample['calibration']['offset'] if offset is None else offset
        points = {row['name']: [row['point'][0] + dx, row['point'][1] + dy]
                  for row in spec['outline'] + spec['holes']}
        points['hinge'][0] += shift
        return points

    def trial_message(self, piece, trial_id, slot=None, shift=0, decision=None):
        message = {'request_id': trial_id, 'set_id': 'rehearsal', 'piece_id': piece, 'revision_id': 'r1',
                   'readings': self.readings(slot or piece, shift)}
        if decision is not None:
            message['decision'] = decision
        return message

    def split_root(self, defer=False):
        self.finish(self.accept('R'))
        self.use('R', 'trial-R')
        decision = {'kind': 'split', 'children': [
            {'piece_id': 'A', 'slot': 'A', 'anchors': {'hinge': 'hinge'}},
            {'piece_id': 'B', 'slot': 'B', 'anchors': {'tail': 'hinge'}},
        ]}
        path = '/trials?delivery=defer' if defer else '/trials'
        return self.fit(path, self.trial_message('R', 'trial-R', shift=2, decision=decision), 201)

    def pass_piece(self, intake, trial_id, shift=0):
        self.finish(intake)
        duty = intake['duty']
        self.use(duty['piece_id'], trial_id)
        return self.fit('/trials', self.trial_message(duty['piece_id'], trial_id, duty['slot'], shift), 201)


def clamp_demo():
    """Drive the real HTTP dual-clamp scenarios and show the signed evidence."""
    import clamp_lab

    cases = []
    for case_id, case in (('transport_first', clamp_lab.transport_first),
                          ('delivery_first', clamp_lab.delivery_first)):
        with TemporaryDirectory(prefix='shadow-clamp-demo-') as directory:
            with clamp_lab.Lab(directory) as lab:
                case(lab)
                signed = lab.fit('/releases/Q')
                cases.append({
                    'case_id': case_id,
                    'set_id': signed['set_id'],
                    'first_receipt': signed['first_receipt'],
                    'joint_actual': signed['joints'][0]['actual'],
                    'clamp_transfer': signed['clamp_transfer'],
                })
    print('POINTWISE_CLAMP_SCENARIO ' + json.dumps({
        'cases': cases,
        'rule': '两夹实闭齐备后争办只准一侧获准；已获准原请求断联仍可实松一次；'
                '交样夹验口后须原夹复闭并核到，运输夹实松即完成交接；'
                '签件保存 transport_open 与承托 delivery_close 两端原执。',
        'verification_entry': 'python3.11 -B clamp_lab.py exercise',
    }, ensure_ascii=False))


def main():
    with TemporaryDirectory(prefix='shadow-workshop-') as directory, WorkshopSession(directory) as shop:
        shop.prepare()
        split = shop.split_root()
        shop.pass_piece(shop.delivered(split, 'B'), 'trial-B')
        shop.finish(shop.delivered(split, 'A'))
        shop.use('A', 'trial-A')
        recut = {'kind': 'recut', 'children': [
            {'piece_id': 'A-prime', 'slot': 'A2', 'anchors': {'hinge': 'hinge'}},
        ]}
        trial_input = shop.trial_message('A', 'trial-A', shift=2, decision=recut)
        trial = shop.fit('/trials', trial_input, 201)
        request = {'request_id': 'Q', 'set_id': 'rehearsal'}
        pending = shop.fit('/releases', request, 202)
        if pending['first_receipt'] is not None or pending['blockers'] != [
                {'piece_id': 'A-prime', 'reason': 'awaiting_trial'}]:
            raise AssertionError(pending)
        shop.pass_piece(shop.delivered(trial, 'A-prime'), 'trial-A-prime')
        signed = shop.fit('/releases', request, 201)
        shop.restart()
        if shop.fit('/releases/Q') != signed:
            raise AssertionError('signed receipt changed after restart')
        expected_trial = {'outcome': 'recut', 'hinge_error': 2, 'parent': 'A'}
        observed_hinge = next(point for point in trial['deviations']['points'] if point['name'] == 'hinge')
        actual_trial = {'outcome': trial['outcome'], 'hinge_error': observed_hinge['max_error'],
                        'parent': trial['children'][0]['parent_piece_id']}
        expected_release = {'pieces': ['A-prime', 'B'], 'lineages': [['R', 'A', 'A-prime'], ['R', 'B']],
                            'joint_displacement': [10, 0], 'first_receipt': 'release-Q'}
        actual_release = {'pieces': [piece['piece_id'] for piece in signed['pieces']],
                          'lineages': [piece['lineage'] for piece in signed['pieces']],
                          'joint_displacement': signed['joints'][0]['actual'], 'first_receipt': signed['first_receipt']}
        if actual_trial != expected_trial or actual_release != expected_release:
            raise AssertionError((actual_trial, actual_release))
        print('POINTWISE_SCENARIO ' + json.dumps({
            'case_id': 'v5', 'input': trial_input, 'expected': expected_trial, 'actual': actual_trial,
            'downstream_expected': expected_release, 'downstream_actual': actual_release,
            'code_paths': ['fit/tolerances.py', 'fit/decisions.py', 'fit/followup.py',
                           'assembly/readiness.py', 'assembly/joints.py', 'assembly/release.py'],
            'oracle': 'A 架上铆孔读数为 (7,6)，扣除 (2,-1) 后为 (5,7)，较 (3,7) 超差 2。'
                      '返切合格孔的共同坐标为 (3,7)，B 为 (13,7)，右减左等于 (10,0)。'
                      '逐边手列 R→A→A-prime 和 R→B。',
        }, ensure_ascii=False))
    clamp_demo()


if __name__ == '__main__':
    main()
