"""Dual-clamp transfer coverage over real loopback HTTP.

The canonical transport-first / delivery-first / race / smoke flows live in
``clamp_lab.py`` and are exercised here as unittest cases so
``check_project.py`` (the runtime verify entry) covers the new接口.  The
remaining cases pin the field / reference / conflict status contract and
persistence across restart.
"""

import tempfile
import unittest

import clamp_lab
from clamp_lab import Lab, RELEASE, TRANSFER, payload, ready
from workshop_http import request_json


def _raw(lab, side, path, body=None):
    base = lab.fit_url if side == 'delivery' else lab.cut_url
    return request_json(base, 'GET' if body is None else 'POST', path, body)


class ClampScenarioTests(unittest.TestCase):
    def _run_case(self, case):
        with tempfile.TemporaryDirectory(prefix='clamp-scenario-') as directory:
            with Lab(directory) as lab:
                case(lab)

    def test_transport_first_with_lost_reply_and_restart(self):
        self._run_case(clamp_lab.transport_first)

    def test_delivery_first_verification_and_reclose(self):
        self._run_case(clamp_lab.delivery_first)

    def test_race_grants_at_most_one_side(self):
        self._run_case(clamp_lab.race)

    def test_smoke_normal_signing_and_link_outage(self):
        self._run_case(clamp_lab.smoke)


class ClampContractTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='clamp-contract-')
        self.addCleanup(self._tmp.cleanup)
        self.lab = Lab(self._tmp.name)
        self.lab.start()
        self.addCleanup(self.lab.stop)
        self.handoff = ready(self.lab)
        self.assertEqual(self.handoff, 'handoff-cut-R')

    def raw(self, side, path, body=None):
        return _raw(self.lab, side, path, body)

    def register(self, transfer_id='C1', **overrides):
        body = {'request_id': transfer_id, 'set_id': 'rehearsal',
                'trial_id': 'trial-R', 'handoff_id': self.handoff}
        body.update(overrides)
        return self.raw('delivery', '/clamp-transfers', body)

    def test_field_and_reference_status_contract(self):
        status, value = self.raw('delivery', '/clamp-transfers', {'request_id': 'C1'})
        self.assertEqual(status, 400)
        self.assertEqual(value['error'], 'invalid_fields')

        status, value = self.register(request_id='bad id')
        self.assertEqual(status, 400)
        self.assertEqual(value['error'], 'invalid_id')

        status, value = self.register(set_id='ghost-set')
        self.assertEqual(status, 404)
        self.assertEqual(value['error'], 'unknown_set')

        status, value = self.register(trial_id='trial-ghost')
        self.assertEqual(status, 404)
        self.assertEqual(value['error'], 'unknown_trial')

        status, value = self.register(handoff_id='handoff-ghost')
        self.assertEqual(status, 404)
        self.assertEqual(value['error'], 'unknown_handoff')

        for side in ('delivery', 'transport'):
            status, value = self.raw(side, '/clamp-transfers/unknown')
            self.assertEqual(status, 404)
            self.assertEqual(value['error'], 'unknown_clamp_transfer')

    def test_registration_idempotency_and_one_per_set(self):
        status, first = self.register()
        self.assertEqual(status, 201, first)
        status, replay = self.register()
        self.assertEqual(status, 200, replay)
        self.assertEqual(replay['transfer_id'], 'C1')

        status, changed = self.register(handoff_id='handoff-other')
        self.assertEqual(status, 409)
        self.assertEqual(changed['error'], 'clamp_transfer_conflict')

        status, other = self.register('C2')
        self.assertEqual(status, 409)
        self.assertEqual(other['error'], 'clamp_registered_for_set')

    def test_close_replay_cross_piece_and_transport_terminal_guard(self):
        status, _ = self.register()
        self.assertEqual(status, 201)

        # Cut learns the registration through the workshop when first closed.
        status, tc = self.raw('transport', TRANSFER + '/close', payload('TC'))
        self.assertEqual(status, 201, tc)
        status, dc = self.raw('delivery', TRANSFER + '/close', payload('DC'))
        self.assertEqual(status, 201, dc)

        status, tc_replay = self.raw('transport', TRANSFER + '/close', payload('TC'))
        self.assertEqual(status, 200)
        self.assertEqual(tc_replay, tc)

        # Reusing a successful number with a different handoff is both a
        # changed-parameter replay and cross-piece (串件); either way 409.
        status, conflict = self.raw('transport', TRANSFER + '/close',
                                   {'request_id': 'TC', 'handoff_id': 'handoff-foreign'})
        self.assertEqual(status, 409)
        self.assertIn(conflict['error'], ('handoff_mismatch', 'clamp_request_conflict'))

        status, cross = self.raw('delivery', TRANSFER + '/close',
                                 {'request_id': 'DCX', 'handoff_id': 'handoff-foreign'})
        self.assertEqual(status, 409)
        self.assertEqual(cross['error'], 'handoff_mismatch')

        status, wview = self.raw('delivery', TRANSFER)
        self.assertEqual(status, 200)
        self.assertEqual((wview['transfer_id'], wview['side']), ('C1', 'delivery'))
        self.assertEqual(wview['events'], [dc])
        status, cview = self.raw('transport', TRANSFER)
        self.assertEqual((status, cview['side']), (200, 'transport'))
        self.assertEqual(cview['events'], [tc])

    def test_authorize_requires_own_close_and_open_requires_grant(self):
        status, _ = self.register()
        self.assertEqual(status, 201)

        # Delivery has not recorded its own close yet -> action disqualified.
        status, value = self.raw('delivery', TRANSFER + '/authorize', payload('D'))
        self.assertEqual(status, 409)
        self.assertEqual(value['error'], 'clamp_not_closed')

        # Cut learns the registration on first contact, but its clamp is
        # not closed either.
        status, value = self.raw('transport', TRANSFER + '/authorize', payload('T'))
        self.assertEqual(status, 409)
        self.assertEqual(value['error'], 'clamp_not_closed')

        self.raw('transport', TRANSFER + '/close', payload('TC'))
        self.raw('delivery', TRANSFER + '/close', payload('DC'))

        status, denied = self.raw('transport', TRANSFER + '/open', payload('T'))
        self.assertEqual(status, 409)
        self.assertEqual(denied['error'], 'open_without_authorization')

        status, auth = self.raw('transport', TRANSFER + '/authorize', payload('T'))
        self.assertEqual(status, 201, auth)
        status, auth_replay = self.raw('transport', TRANSFER + '/authorize', payload('T'))
        self.assertEqual(status, 200)
        self.assertEqual(auth_replay, auth)

        status, opened = self.raw('transport', TRANSFER + '/open', payload('T'))
        self.assertEqual(status, 201, opened)
        status, opened_replay = self.raw('transport', TRANSFER + '/open', payload('T'))
        self.assertEqual(status, 200)
        self.assertEqual(opened_replay, opened)

        status, extra_close = self.raw('transport', TRANSFER + '/close', payload('TC3'))
        self.assertEqual(status, 409)
        self.assertEqual(extra_close['error'], 'transport_clamp_already_open')

    def test_release_pending_then_signed_with_evidence(self):
        self.register()
        self.raw('transport', TRANSFER + '/close', payload('TC'))
        _, dc = self.raw('delivery', TRANSFER + '/close', payload('DC'))

        status, pending = self.raw('delivery', '/releases', RELEASE)
        self.assertEqual(status, 202)
        self.assertIsNone(pending['first_receipt'])
        status, pending_get = self.raw('delivery', '/releases/Q')
        self.assertEqual(status, 200)
        self.assertEqual(pending_get['state'], 'pending')
        self.assertIsNone(pending_get['first_receipt'])

        self.raw('transport', TRANSFER + '/authorize', payload('T'))
        _, opened = self.raw('transport', TRANSFER + '/open', payload('T'))

        status, signed = self.raw('delivery', '/releases', RELEASE)
        self.assertEqual(status, 201, signed)
        proof = signed['clamp_transfer']
        self.assertEqual(proof['transfer_id'], 'C1')
        self.assertEqual(proof['transport_open'], opened)
        self.assertEqual(proof['delivery_close'], dc)
        self.assertEqual(signed['joints'][0]['actual'], [10, 0])

        status, fetched = self.raw('delivery', '/releases/Q')
        self.assertEqual(status, 200)
        self.assertEqual(fetched, signed)

    def test_delivery_verification_cycle_survives_restart(self):
        self.register()
        self.raw('transport', TRANSFER + '/close', payload('TC'))
        _, dc = self.raw('delivery', TRANSFER + '/close', payload('DC'))
        status, d_auth = self.raw('delivery', TRANSFER + '/authorize', payload('D'))
        self.assertEqual(status, 201, d_auth)
        status, d_open = self.raw('delivery', TRANSFER + '/open', payload('D'))
        self.assertEqual(status, 201)
        _, dc2 = self.raw('delivery', TRANSFER + '/close', payload('DC2'))

        self.lab.restart()

        status, view = self.raw('delivery', TRANSFER)
        self.assertEqual(status, 200)
        self.assertEqual(view['events'], [dc, d_open, dc2])
        status, replayed_open = self.raw('delivery', TRANSFER + '/open', payload('D'))
        self.assertEqual(status, 200)
        self.assertEqual(replayed_open, d_open)

        status, t_auth = self.raw('transport', TRANSFER + '/authorize', payload('T'))
        self.assertEqual(status, 201, t_auth)
        status, t_open = self.raw('transport', TRANSFER + '/open', payload('T'))
        self.assertEqual(status, 201, t_open)

        status, signed = self.raw('delivery', '/releases', RELEASE)
        self.assertEqual(status, 201, signed)
        self.assertEqual(signed['clamp_transfer']['delivery_close'], dc2)
        self.assertEqual(signed['clamp_transfer']['transport_open'], t_open)

    def test_unregistered_set_keeps_plain_release(self):
        # Fresh ready original with no clamp registration: old behaviour.
        lab = self.lab
        status, signed = self.raw('delivery', '/releases', RELEASE)
        self.assertEqual(status, 201, signed)
        self.assertNotIn('clamp_transfer', signed)
        self.assertEqual(signed['first_receipt'], 'release-Q')
        lab.restart()
        status, fetched = self.raw('delivery', '/releases/Q')
        self.assertEqual(status, 200)
        self.assertEqual(fetched, signed)


if __name__ == '__main__':
    unittest.main()
