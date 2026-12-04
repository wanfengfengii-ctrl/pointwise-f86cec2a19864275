from copy import deepcopy

from tests.support import WorkshopTestCase
from workshop_http import PeerUnavailable, request_json, server_url


class FitTests(WorkshopTestCase):
    def _root_on_bench(self):
        self.shop.prepare()
        self.shop.finish(self.shop.accept('R'))
        return self.shop.use('R', 'trial-R')

    def _register_fixture(self, fixture, slots, points=None, calibrate=True):
        points = self.shop.sample['fixture']['points'] if points is None else points
        self.shop.fit('/bench/fixtures', {'fixture_id': fixture, 'slots': slots, 'points': points}, 201)
        if calibrate:
            self.shop.fit('/bench/calibrations', {'calibration_id': f'cal-{fixture}', 'fixture_id': fixture,
                                                 'offset': [2, -1]}, 201)

    def test_inclusive_tolerance(self):
        use = self._root_on_bench()
        result = self.shop.fit('/trials', self.shop.trial_message('R', 'trial-R', shift=1), 201)
        hinge = next(point for point in result['deviations']['points'] if point['name'] == 'hinge')
        self.assertEqual(hinge, {'name': 'hinge', 'absolute_axes': [1, 0], 'max_error': 1,
                                 'tolerance': 1, 'passed': True})
        self.assertEqual(result['observation']['raw']['hinge'], [6, 6])
        self.assertEqual(result['observation']['corrected']['hinge'], [4, 7])
        self.assertEqual(result['outcome'], 'passed')
        self.assertEqual(result['observation']['calibration'], use['calibration'])
        self.assertEqual(result['fixture_return'], self.shop.fit('/bench/uses/trial-R')['return'])

    def test_required_measurement(self):
        use = self._root_on_bench()
        good = self.shop.trial_message('R', 'trial-R')
        incomplete = deepcopy(good)
        del incomplete['readings']['p0']
        self.assertEqual(self.shop.fit('/trials', incomplete, 400)['missing'], ['p0'])
        incomplete['readings']['p0'] = None
        self.assertEqual(self.shop.fit('/trials', incomplete, 400)['error'], 'invalid_point')
        self.assertEqual(self.shop.fit('/bench/uses/trial-R'), {'use': use, 'return': None})
        self.assertEqual(self.shop.fit('/trials/trial-R', expected=404)['error'], 'unknown_trial')
        self.assertEqual(self.shop.fit('/trials', good, 201)['outcome'], 'passed')

    def test_return_allows_next_use(self):
        self.shop.prepare(['R', 'A'])
        self.shop.finish(self.shop.accept('R'))
        self.shop.finish(self.shop.accept('A'))
        self.shop.use('R', 'first')
        self.shop.fit('/bench/calibrations', {'calibration_id': 'cal-2', 'fixture_id': 'frame',
                                             'offset': [3, 1]}, 201)
        first = self.shop.fit('/trials', self.shop.trial_message('R', 'first', shift=1), 201)
        self.assertEqual(first['outcome'], 'passed')
        self.assertEqual(first['fixture_return']['calibration_id'], 'cal-1')
        second = self.shop.use('A', 'second')
        self.assertEqual(second['calibration']['calibration_id'], 'cal-2')
        self.assertEqual(self.shop.fit('/bench/uses/first')['return'], first['fixture_return'])
        self.assertIsNone(self.shop.fit('/bench/uses/second')['return'])

    def test_wrong_fixture(self):
        self.shop.prepare()
        self.shop.finish(self.shop.accept('R'))
        self._register_fixture('small', ['A'])
        self.assertEqual(self.shop.use('R', 'small-trial', 'small', 409)['error'], 'fixture_incompatible')
        points = [point for point in self.shop.sample['fixture']['points'] if point != 'tail']
        self._register_fixture('short-range', ['R'], points)
        self.assertEqual(self.shop.use('R', 'short-trial', 'short-range', 409)['error'], 'fixture_incompatible')
        self.assertEqual(self.shop.fit('/bench/uses/small-trial', expected=404)['error'], 'unknown_fixture_use')
        self.assertEqual(self.shop.fit('/trials/small-trial', expected=404)['error'], 'unknown_trial')

    def test_uncalibrated(self):
        self.shop.prepare()
        self.shop.finish(self.shop.accept('R'))
        self._register_fixture('uncalibrated', ['R'], calibrate=False)
        self.assertEqual(self.shop.use('R', 'not-calibrated', 'uncalibrated', 409)['error'], 'fixture_uncalibrated')
        self.assertEqual(self.shop.fit('/bench/uses/not-calibrated', expected=404)['error'], 'unknown_fixture_use')

    def test_busy(self):
        self.shop.prepare(['R', 'A'])
        self.shop.finish(self.shop.accept('R'))
        self.shop.finish(self.shop.accept('A'))
        original = self.shop.use('R', 'first')
        self.assertEqual(self.shop.use('A', 'second', expected=409)['error'], 'fixture_busy')
        self.assertEqual(self.shop.fit('/bench/uses/first'), {'use': original, 'return': None})
        self.assertEqual(self.shop.fit('/bench/uses/second', expected=404)['error'], 'unknown_fixture_use')

    def _replace_twice(self):
        self.shop.prepare()
        split = self.shop.split_root()
        self.assertEqual(split['outcome'], 'split')
        self.assertEqual([duty['piece_id'] for duty in split['children']], ['A', 'B'])
        self.shop.pass_piece(self.shop.delivered(split, 'B'), 'trial-B')
        self.shop.finish(self.shop.delivered(split, 'A'))
        self.shop.use('A', 'trial-A')
        decision = {'kind': 'recut', 'children': [
            {'piece_id': 'A-prime', 'slot': 'A2', 'anchors': {'hinge': 'hinge'}},
        ]}
        message = self.shop.trial_message('A', 'trial-A', shift=2, decision=decision)
        recut = self.shop.fit('/trials', message, 201)
        self.assertEqual(recut['outcome'], 'recut')
        return recut, self.shop.delivered(recut, 'A-prime')

    def test_split_and_recut(self):
        recut, intake = self._replace_twice()
        self.shop.pass_piece(intake, 'trial-A-prime')
        signed = self.shop.fit('/releases', self.release_message(), 201)
        self.assertEqual([piece['piece_id'] for piece in signed['pieces']], ['A-prime', 'B'])
        self.assertEqual([piece['lineage'] for piece in signed['pieces']], [['R', 'A', 'A-prime'], ['R', 'B']])
        self.assertEqual(signed['pieces'][0]['replacement_decisions'], ['trial-R', recut['request_id']])

    def test_direct_parent(self):
        recut, intake = self._replace_twice()
        parent = self.shop.fit('/duties/rehearsal/A')['duty']
        child = self.shop.fit('/duties/rehearsal/A-prime')['duty']
        self.assertEqual((parent['parent_piece_id'], child['parent_piece_id']), ('R', 'A'))
        self.assertEqual(child['decision_id'], 'trial-A')
        self.assertEqual(child, recut['children'][0])
        self.assertEqual(self.shop.finish(intake)['duty'], child)

    def test_recut_needs_new_pass(self):
        _, intake = self._replace_twice()
        self.shop.finish(intake)
        self.assertEqual(self.shop.fit('/trials/trial-B')['outcome'], 'passed')
        self.assertEqual(self.shop.fit('/trials/trial-A-prime', expected=404)['error'], 'unknown_trial')
        pending = self.shop.fit('/releases', self.release_message(), 202)
        self.assertEqual(pending['blockers'], [{'piece_id': 'A-prime', 'reason': 'awaiting_trial'}])
        self.assertEqual(pending['pieces'], [])
        self.assertIsNone(pending['first_receipt'])
        self.shop.use('A-prime', 'trial-A-prime')
        self.shop.fit('/trials', self.shop.trial_message('A-prime', 'trial-A-prime', 'A2'), 201)
        signed = self.shop.fit('/releases', self.release_message(), 201)
        self.assertEqual([piece['trial_id'] for piece in signed['pieces']], ['trial-A-prime', 'trial-B'])

    def test_wrong_revision(self):
        use = self._root_on_bench()
        new_revision = deepcopy(self.shop.sample['revision'])
        new_revision['revision_id'] = 'r2'
        self.shop.fit('/patterns/freeze', new_revision, 201)
        message = self.shop.trial_message('R', 'trial-R')
        wrong = {**message, 'revision_id': 'r2'}
        self.assertEqual(self.shop.fit('/trials', wrong, 409)['error'], 'trial_revision_mismatch')
        self.assertEqual(self.shop.fit('/bench/uses/trial-R'), {'use': use, 'return': None})
        self.assertEqual(self.shop.fit('/trials/trial-R', expected=404)['error'], 'unknown_trial')
        self.assertEqual(self.shop.fit('/trials', message, 201)['outcome'], 'passed')
        wrong = {**message, 'readings': self.shop.readings('R', shift=1)}
        self.assertEqual(self.shop.fit('/trials', wrong, 409)['error'], 'trial_request_conflict')
        self.assertEqual(self.shop.fit('/trials', message)['outcome'], 'passed')

    def _accepted_before_restart(self):
        self.shop.prepare()
        self.shop.split_root(defer=True)
        self.drop_accept('A', 'after')
        body = self.shop.accept_message('A', 'original-A')
        with self.assertRaises(PeerUnavailable):
            request_json(server_url(self.shop.relay), 'POST', '/cuts/accept', body)
        receipt = self.shop.cut('/intakes/original-A')
        self.assertEqual(receipt['duty']['piece_id'], 'A')
        self.shop.restart()
        return receipt

    def test_restart_conflicting_request(self):
        receipt = self._accepted_before_restart()
        conflict = self.shop.accept('B', 'original-A', 409)
        self.assertEqual(conflict['error'], 'intake_request_conflict')
        self.assertEqual(self.shop.accept('A', 'original-A', 200), receipt)
        self.assertEqual(self.shop.cut('/intakes/original-A'), receipt)
        self.assertEqual(self.shop.accept('B')['duty']['piece_id'], 'B')

    def test_responsibility_once(self):
        receipt = self._accepted_before_restart()
        self.assertEqual(self.shop.accept('A', 'second-A', 200), receipt)
        self.assertEqual(self.shop.cut('/intakes/second-A'), receipt)
        request = {'delivery_id': 'resend-A', 'piece_ids': ['A']}
        delivered = self.shop.fit('/trials/trial-R/dispatch', request)
        self.assertEqual(delivered['delivery'], [{'intake_id': 'original-A', 'piece_id': 'A', 'state': 'accepted'}])
        self.assertEqual(self.shop.accept('A', 'original-A', 200), receipt)
        self.assertEqual(self.shop.accept('B', 'second-A', 409)['error'], 'intake_request_conflict')

    def test_return_to_original_intake(self):
        receipt = self._accepted_before_restart()
        self.assertEqual(self.shop.accept('A', 'another-A', 200), receipt)
        handoff = self.shop.finish(receipt)
        alias_return = {'intake_id': 'another-A', 'set_id': 'rehearsal', 'piece_id': 'A', 'production': receipt['plan']}
        self.assertEqual(self.shop.cut('/cuts/return', alias_return), handoff)
        self.assertEqual(self.shop.use('A', 'trial-A')['handoff'], handoff)
        decision = self.shop.fit('/trials', self.shop.trial_message('A', 'trial-A'), 201)
        self.assertEqual(decision['observation']['handoff']['intake_id'], 'original-A')
        self.assertEqual(decision['observation']['handoff']['duty']['parent_piece_id'], 'R')
