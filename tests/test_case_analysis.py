"""Cross-tabulation and drill-down against a temporary, media-free library."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.cases import CaseLibrary
from faceguard.history import HistoryStore
from faceguard.review import ReviewSession


def note(key, task, issue, scene, group='', status='pending', candidate=False):
    return dict(id=key, kind='feedback', task=task, status=status, title='private-title',
                reason='private-reason', opinion='不确定', frame=-1, detail=-1,
                case=dict(issue=issue, scene=scene, group=group, source='private-source',
                          pool='candidate' if candidate else 'regression', allowEval=candidate))


def by_key(lines):
    return {item['key']: item for item in lines}


def counts(item):
    return tuple(item[k] for k in ('notes', 'files', 'families', 'pending', 'verified',
                                   'insufficient', 'warnings'))


class CaseAnalysisTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = HistoryStore(self.root / 'library.sqlite3')
        review = ReviewSession(self.store)
        self.addCleanup(review.shutdown)
        first = self.store.add(self.root / 'private-file.jpg', 'image', '')
        self.before = self.add(first, [
            note('a', 'location', 'missed_face', '侧脸、逆光、侧脸', 'Ｐrivate 1'),
            note('b', 'generation', 'false_positive', '侧脸近景', status='verified'),
            note('c', 'general', 'uncertain', '', status='insufficient')])
        # Retesting this file connects two family labels even when 'd' is filtered out.
        self.after = self.add(first, [
            note('d', 'manipulation', 'shifted_box', '侧脸，逆光', 'private2', 'verified')])
        self.extra = self.add(self.store.add(self.root / 'b.jpg', 'image', ''), [
            note('e', 'manipulation', 'false_negative', '侧脸，夜间', 'private1', candidate=True)])
        self.add(self.store.add(self.root / 'c.jpg', 'image', ''), [
            note('f', 'location', 'wrong_box', '逆光;侧脸', 'private2', 'insufficient')])
        self.add(self.store.add(self.root / 'd.mp4', 'video', ''), [
            note('g', 'sampling', 'request', 'C:/private-folder/clip.mp4', candidate=True)])
        self.add(self.store.add(self.root / 'e.jpg', 'image', ''), [
            note('h', 'generation', 'false_positive', '夜间', 'private3', candidate=True)])
        self.cases = CaseLibrary(self.store, review)
        self.addCleanup(self.cases.preview.shutdown)

    def add(self, record, notes):
        batch = self.store.set_result(record, {'decision': 'no_face'}, new_batch=True)
        self.assertTrue(self.store.set_reviews(record, batch, notes))
        return batch

    def test_totals_use_distinct_files_and_transitive_families_not_sums(self):
        table = self.cases.analysis
        self.assertEqual([c['key'] for c in table['columns']],
                         ['false_positive', 'false_negative', 'location', 'other'])
        self.assertEqual(counts(table['totals']), (8, 5, 3, 4, 2, 2, 7))
        self.assertEqual([counts(c) for c in table['totals']['cells']],
                         [(2, 2, 2, 1, 1, 0, 1), (1, 1, 1, 1, 0, 0, 1),
                          (3, 2, 1, 1, 1, 1, 3), (2, 2, 2, 1, 0, 1, 2)])
        self.assertEqual(table['multiTagNotes'], 4)
        self.assertEqual(sum(r['notes'] for r in table['sceneTag']), 12)
        self.assertEqual(sum(r['notes'] for r in table['task']), 8)
        self.assertEqual(counts(table['sceneTag'][0]), (4, 3, 1, 2, 1, 1, 4))
        self.assertEqual(table['sceneTag'][0]['label'], '侧脸')
        self.assertEqual(by_key(table['sceneTag'])['untagged']['notes'], 1)
        # The location problem category and the location task are different axes.
        self.assertEqual(by_key(table['task'])['location']['notes'], 2)
        self.assertEqual(by_key(table['task'])['manipulation']['cells'][2]['notes'], 1)

    def test_drilling_every_cell_reproduces_its_counts_and_zero_cells_stay_empty(self):
        table = self.cases.analysis
        for dimension in ('sceneTag', 'task'):
            order = [r['notes'] for r in table[dimension]]
            self.assertEqual(order, sorted(order, reverse=True))
            for line in table[dimension] + [table['totals']]:
                for cell in line['cells']:
                    with self.subTest(dimension=dimension, row=line['key'], column=cell['key']):
                        self.cases.setFilters({dimension: line['key'], 'problem': cell['key']})
                        filtered = self.cases.analysis
                        self.assertEqual(counts(filtered['totals']), counts(cell))
                        self.assertEqual(len(self.cases.rows), cell['notes'])
                        self.assertEqual(self.cases.statistics['notes'], cell['notes'])
                        if line['key']:
                            self.assertEqual([r['key'] for r in filtered[dimension]],
                                             [line['key']] if cell['notes'] else [])

    def test_batch_pair_and_existing_filters_intersect_and_invalid_input_cannot_expand_scope(self):
        both = [self.before, self.after]
        self.cases.setFilters(dict(batchIds=both))
        self.assertEqual(counts(self.cases.analysis['totals']), (4, 1, 1, 1, 2, 1, 4))
        self.cases.setFilters(dict(batchIds=both, problem='location', sceneTag='tag:侧脸',
                                   status='verified', task='manipulation', issue='shifted_box'))
        self.assertEqual([r['noteId'] for r in self.cases.rows], ['d'])
        self.cases.setFilters(dict(batchIds=[self.before], problem='location', query='逆光'))
        self.assertEqual([r['noteId'] for r in self.cases.rows], ['a'])
        for bad in (self.before, 0, None, {}, [None], [''], [[]], both + [self.extra]):
            with self.subTest(value=bad):
                self.cases.setFilters(dict(batchIds=bad))
                self.assertEqual(self.cases.analysis['totals']['notes'], 0)
                self.assertFalse(self.cases.rows)
        self.cases.setFilters(dict(batchIds=[self.after, self.after]))
        self.assertEqual(len(self.cases.rows), 1)
        self.cases.setFilters(dict(batchIds=[], problem=''))
        self.assertEqual(len(self.cases.rows), 8)

    def test_batch_rows_follow_selection_and_show_absent_category_without_inventing_an_opinion(self):
        self.cases.setFilters(dict(batchIds=[self.after, self.before], problem='false_positive'))
        table = self.cases.analysis
        self.assertEqual([(row['key'], row['notes']) for row in table['batch']],
                         [(self.after, 0), (self.before, 1)])
        self.assertEqual(table['batch'][1]['cells'][0]['verified'], 1)
        self.cases.setFilters(dict(batchIds=[self.before, self.after]))
        self.assertEqual([r['files'] for r in self.cases.analysis['batch']], [1, 1])
        self.assertEqual(self.cases.analysis['totals']['files'], 1)
        self.cases.setFilters({})
        self.assertEqual(self.cases.analysis['batch'], [])

    def test_round_uses_filtered_pending_only_and_resumes_independently_of_matrix(self):
        self.assertEqual(self.cases.blindCount, 1)
        self.cases.setFilters(dict(problem='location', task='location'))
        self.assertEqual(counts(self.cases.analysis['totals']), (2, 2, 1, 1, 0, 1, 2))
        self.assertEqual(self.cases.blindCount, 0)
        self.assertTrue(self.cases.startRound())
        row, = self.cases.roundInfo['rows']
        self.assertEqual(row['noteId'], 'a')
        self.assertTrue(self.cases.pauseRound(row['id']))
        self.cases.setFilters(dict(problem='false_positive', permission='eval'))
        self.assertEqual([r['noteId'] for r in self.cases.rows], ['h'])
        self.assertEqual(self.cases.blindCount, 1)
        self.assertTrue(self.cases.resumeRound())
        self.assertEqual(self.cases.roundInfo['current'], row['id'])
        self.assertEqual(self.cases.analysis['totals']['notes'], 1)
        self.assertTrue(self.cases.endRound())
        self.assertEqual([r['noteId'] for r in self.cases.rows], ['h'])

    def test_cached_analysis_needs_no_media_and_resets_after_edit_or_store_switch(self):
        with patch.object(self.store, 'get', side_effect=AssertionError('unexpected media read')), \
             patch.object(self.store, 'case_entries', side_effect=AssertionError('unexpected reload')):
            table = self.cases.analysis
            self.assertIs(self.cases.analysis, table)
            self.cases.setFilters(dict(problem='other', kind='video'))
            self.assertEqual(self.cases.analysis['totals']['notes'], 1)
        for private in ('private', 'clip.mp4', self.before, 'd.mp4', 'e.jpg'):
            self.assertNotIn(private, str(table).casefold())
        self.assertTrue(self.cases.save(self.cases.rows[0]['id'], dict(issue='wrong_box')))
        self.assertEqual(self.cases.analysis['totals']['notes'], 0)
        self.cases.resetView()
        self.assertEqual(self.cases.analysis['totals']['cells'][2]['notes'], 4)
        self.cases.history = HistoryStore(self.root / 'other.sqlite3')
        self.cases.refresh()
        empty = self.cases.analysis
        self.assertFalse(empty['task'] or empty['sceneTag'])
        self.assertEqual(counts(empty['totals']), (0,) * 7)
        self.assertEqual([cell['notes'] for cell in empty['totals']['cells']], [0] * 4)


if __name__ == '__main__':
    unittest.main()
