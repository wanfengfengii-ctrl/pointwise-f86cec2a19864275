import sqlite3
from contextlib import closing
from copy import deepcopy

from tests.support import WorkshopTestCase


class ReleaseTests(WorkshopTestCase):
    def _split_with_delayed_b(self):
        self.shop.prepare()
        self.drop_accept('B', 'before')
        split = self.shop.split_root()
        self.assertIn({'piece_id': 'B', 'state': 'unconfirmed', 'error': 'peer_unavailable'}, split['delivery'])
        self.assertEqual(self.shop.cut('/handoffs/rehearsal/B', expected=404)['error'], 'piece_not_returned')
        self.assertEqual(self.shop.pass_piece(self.shop.delivered(split, 'A'), 'trial-A')['outcome'], 'passed')
        return split

    def _finish_delayed_b(self, shift=0):
        dispatch = self.shop.fit('/trials/trial-R/dispatch', {'delivery_id': 'finish-B', 'piece_ids': ['B']})
        return self.shop.pass_piece(self.shop.delivered(dispatch, 'B'), 'trial-B', shift)

    def test_pending_followup(self):
        self._split_with_delayed_b()
        pending = self.shop.fit('/releases', self.release_message(), 202)
        self.assertEqual(pending['state'], 'pending')
        self.assertEqual(pending['blockers'], [{'piece_id': 'B', 'reason': 'awaiting_acceptance'}])
        self.assertEqual(pending['pieces'], [])
        self.assertIsNone(pending['first_receipt'])
        self.assertEqual(self.shop.fit('/releases/Q'), pending)
        self.shop.restart()
        self.assertEqual(self.shop.fit('/releases/Q'), pending)
        self.assertEqual(self._finish_delayed_b()['outcome'], 'passed')
        self.assertTrue(self.shop.fit('/releases/Q')['ready'])
        self.assertIsNone(self.shop.fit('/releases/Q')['first_receipt'])
        signed = self.shop.fit('/releases', self.release_message(), 201)
        self.assertEqual([row['piece_id'] for row in signed['pieces']], ['A', 'B'])
        self.assertEqual([row['lineage'] for row in signed['pieces']], [['R', 'A'], ['R', 'B']])
        self.assertEqual(signed['joints'][0]['actual'], [10, 0])
        self.assertEqual(signed['first_receipt'], 'release-Q')

    def test_measured_joint(self):
        self._split_with_delayed_b()
        self.shop.fit('/releases', self.release_message(), 202)
        result = self._finish_delayed_b(shift=1)
        self.assertEqual(result['outcome'], 'passed')
        hinge = next(row for row in result['deviations']['points'] if row['name'] == 'hinge')
        self.assertEqual(hinge['max_error'], 1)
        error = self.shop.fit('/releases', self.release_message(), 409)
        self.assertEqual(error['error'], 'joint_mismatch')
        joint = error['joints'][0]
        self.assertEqual(joint['left'], {'piece_id': 'A', 'hole': 'hinge', 'point': [3, 7]})
        self.assertEqual(joint['right'], {'piece_id': 'B', 'hole': 'hinge', 'point': [14, 7]})
        self.assertEqual((joint['actual'], joint['target'], joint['max_error']), ([11, 0], [10, 0], 1))
        pending = self.shop.fit('/releases/Q')
        self.assertEqual(pending['state'], 'pending')
        self.assertIsNone(pending['first_receipt'])
        self.assertEqual(pending['pieces'], [])

    def test_sign_storage_failure(self):
        self._split_with_delayed_b()
        self.shop.fit('/releases', self.release_message(), 202)
        self._finish_delayed_b()
        with closing(sqlite3.connect(self.shop.fit_db)) as db:
            db.executescript('''
                CREATE TABLE sign_test_parent (id INTEGER PRIMARY KEY);
                CREATE TABLE sign_test_child (
                    id INTEGER REFERENCES sign_test_parent(id) DEFERRABLE INITIALLY DEFERRED
                );
                CREATE TRIGGER sign_test_guard AFTER UPDATE OF state ON release_requests
                WHEN NEW.state = 'signed'
                BEGIN
                    INSERT INTO sign_test_child VALUES (1);
                END;
            ''')
        self.assertEqual(self.shop.fit('/releases', self.release_message(), 503)['error'], 'storage_error')
        self.shop.restart()
        pending = self.shop.fit('/releases/Q')
        self.assertEqual((pending['state'], pending['first_receipt'], pending['pieces']), ('pending', None, []))
        with closing(sqlite3.connect(self.shop.fit_db, isolation_level=None)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM sign_test_child').fetchone(), (0,))
            db.execute('DROP TRIGGER sign_test_guard')
        signed = self.shop.fit('/releases', self.release_message(), 201)
        self.assertEqual(signed['first_receipt'], 'release-Q')
        self.assertEqual(signed['joints'][0]['actual'], [10, 0])
        self.assertEqual(self.shop.fit('/releases/Q'), signed)

    def test_frozen_retrieval(self):
        self.ready_original()
        signed = self.shop.fit('/releases', self.release_message(), 201)
        draft = deepcopy(self.shop.sample['revision'])
        draft['revision_id'] = 'r2'
        draft['pieces'][0]['holes'][0]['point'] = [4, 7]
        self.shop.fit('/patterns/freeze', draft, 201)
        self.shop.restart()
        self.assertEqual(self.shop.fit('/patterns/r2')['pieces'][0]['holes'][0]['point'], [4, 7])
        self.assertEqual(self.shop.fit('/releases/Q'), signed)
        self.assertEqual(self.shop.fit('/releases', self.release_message()), signed)
        self.assertEqual(signed['revision_id'], 'r1')
        self.assertEqual(signed['pieces'][0]['observation']['corrected']['hinge'], [3, 7])
        self.assertEqual(self.shop.fit('/releases', {'request_id': 'Q', 'set_id': 'different'}, 409)['error'],
                         'release_request_conflict')

    def test_unknown_request(self):
        self.shop.prepare()
        self.assertEqual(self.shop.fit('/releases/unknown', expected=404)['error'], 'unknown_release_request')
