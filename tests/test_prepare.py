from copy import deepcopy

from tests.support import WorkshopTestCase


class PrepareTests(WorkshopTestCase):
    def test_cut_original(self):
        self.shop.prepare()
        intake = self.shop.accept('R')
        self.assertEqual(intake['duty']['revision_id'], 'r1')
        self.assertIsNone(intake['duty']['parent_piece_id'])
        handoff = self.shop.finish(intake)
        use = self.shop.use('R', 'trial-R')
        self.assertEqual(use['handoff'], handoff)
        self.assertEqual(handoff['production']['piece_id'], 'R')
        self.assertEqual(handoff['intake_id'], intake['intake_id'])
        self.assertEqual(self.shop.cut('/handoffs/rehearsal/R'), handoff)

    def test_duplicate_piece_names(self):
        self.shop.prepare()
        draft = deepcopy(self.shop.sample['revision'])
        draft['revision_id'] = 'bad-duplicate'
        duplicate = deepcopy(draft['pieces'][0])
        duplicate['width'] = 21
        draft['pieces'].append(duplicate)
        result = self.shop.fit('/patterns/freeze', draft, 400)
        self.assertEqual(result['error'], 'duplicate_piece_name')
        self.assertEqual(self.shop.fit('/patterns/bad-duplicate', expected=404)['error'], 'unknown_revision')
        self.assertEqual(self.shop.fit('/patterns/r1'), self.shop.sample['revision'])

    def test_invalid_dimensions(self):
        self.shop.prepare()
        draft = deepcopy(self.shop.sample['revision'])
        draft['revision_id'] = 'bad-dimension'
        for width in (0, -1, True, None):
            with self.subTest(width=width):
                draft['pieces'][0]['width'] = width
                self.assertEqual(self.shop.fit('/patterns/freeze', draft, 400)['error'], 'invalid_integer')
        draft['pieces'][0]['width'] = 20
        draft['joints'][0]['right']['hole'] = 'missing'
        self.assertEqual(self.shop.fit('/patterns/freeze', draft, 400)['error'], 'unknown_joint_anchor')
        self.assertEqual(self.shop.fit('/patterns/bad-dimension', expected=404)['error'], 'unknown_revision')
        self.assertEqual(self.shop.fit('/patterns/r1'), self.shop.sample['revision'])

    def test_init_reuses_config(self):
        self.shop.prepare()
        first = self.shop.accept('R')
        new_revision = deepcopy(self.shop.sample['revision'])
        new_revision['revision_id'] = 'r2'
        new_revision['pieces'][0]['holes'][0]['point'] = [4, 7]
        self.shop.fit('/patterns/freeze', new_revision, 201)
        self.shop.restart()
        changed = {'set_id': 'rehearsal', 'revision_id': 'r2', 'roots': ['A', 'R'],
                   'configuration': {'material': '新稿'}}
        self.assertEqual(self.shop.fit('/sets/init', changed), self.shop.sample['set'])
        self.assertEqual(self.shop.fit('/sets/rehearsal'), self.shop.sample['set'])
        self.assertEqual(self.shop.accept('R', expected=200), first)
        self.assertEqual(self.shop.fit('/duties/rehearsal/A', expected=404)['error'], 'unknown_duty')

    def test_asymmetric_layout(self):
        self.shop.prepare()
        intake = self.shop.accept('R')
        self.assertEqual(intake['plan'], {
            'outline': [{'name': 'p0', 'point': [0, 0]}, {'name': 'p1', 'point': [20, 0]},
                        {'name': 'p2', 'point': [16, 12]}, {'name': 'p3', 'point': [0, 10]}],
            'holes': [{'name': 'hinge', 'point': [3, 7]}, {'name': 'tail', 'point': [13, 7]}],
        })
        changed = deepcopy(intake['plan'])
        changed['holes'][0]['point'] = [7, 3]
        request = {'intake_id': intake['intake_id'], 'set_id': 'rehearsal', 'piece_id': 'R', 'production': changed}
        self.assertEqual(self.shop.cut('/cuts/return', request, 400)['error'], 'production_check_mismatch')
        self.assertEqual(self.shop.cut('/handoffs/rehearsal/R', expected=404)['error'], 'piece_not_returned')
        self.assertEqual(self.shop.finish(intake)['production']['holes'][0]['point'], [3, 7])

    def test_wrong_piece_return(self):
        self.shop.prepare(['R', 'A'])
        root = self.shop.accept('R')
        other = self.shop.accept('A')
        request = {'intake_id': root['intake_id'], 'set_id': 'rehearsal', 'piece_id': 'A', 'production': other['plan']}
        self.assertEqual(self.shop.cut('/cuts/return', request, 409)['error'], 'piece_does_not_belong_to_intake')
        for piece in ('R', 'A'):
            self.assertEqual(self.shop.cut(f'/handoffs/rehearsal/{piece}', expected=404)['error'], 'piece_not_returned')
        self.assertEqual(self.shop.finish(root)['duty']['piece_id'], 'R')
