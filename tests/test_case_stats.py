"""Filtered case counts from synthetic notes. No source media or live history."""
import csv
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.cases import CaseLibrary
from faceguard.history import HistoryStore
from faceguard.review import ReviewSession


def note(key, *, scene='', group='', status='pending', task='location', issue='missed_face'):
    return dict(id=key, kind='feedback', detail=-1, frame=-1, title='测试意见', task=task,
                status=status, reason='private-reason', opinion='不确定',
                case=dict(scene=scene, group=group, source='private-source', issue=issue))


def lookup(stats, dimension):
    return {row['key']: row for row in stats[dimension]}


class CaseStatisticsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.history = HistoryStore(self.root / 'cases.sqlite3')
        self.review = ReviewSession(self.history)
        self.addCleanup(self.review.shutdown)
        self.original = self.add('private-file.jpg', [
            note('one', scene='逆光、侧脸、侧脸', group='Ｐrivate 1'),
            note('two', scene='侧脸近景', status='verified', task='generation', issue='false_positive')])
        # The same original links two different group labels across retests.
        self.add('private-file.jpg', [note('bridge', group='Group-B', status='insufficient')],
                 existing=self.original)
        self.add('second.jpg', [note('three', group='private1', scene='侧脸，夜间',
                                     task='generation', issue='false_positive', status='verified')])
        self.third = self.add('third.jpg', [note('four', group='group-b', scene='逆光;遮挡')])
        self.add('movie.mp4', [note('five', scene='C:/secret-folder/scene.png', task='manipulation',
                                    issue='false_negative')])
        self.library = CaseLibrary(self.history, self.review)

    def add(self, filename, notes, existing=None):
        kind = 'video' if filename.endswith('.mp4') else 'image'
        record = existing or self.history.add(self.root / filename, kind, '')
        batch = self.history.set_result(record, dict(media_type=kind, decision='no_face'), new_batch=True)
        self.assertTrue(self.history.set_reviews(record, batch, notes))
        return record

    def test_distinguishes_opinions_batches_paths_and_linked_sources(self):
        stats = self.library.statistics
        self.assertEqual([stats[k] for k in ('notes', 'batches', 'files', 'families')], [6, 5, 4, 2])
        self.assertEqual([row['notes'] for row in stats['status']], [3, 2, 1])
        self.assertEqual([row['notes'] for row in stats['family']], [5, 1])
        self.assertEqual([row['files'] for row in stats['family']], [3, 1])
        self.assertEqual(lookup(stats, 'kind')['video']['notes'], 1)
        self.assertEqual(lookup(stats, 'task')['location']['files'], 2)
        self.assertEqual(lookup(stats, 'issue')['false_positive']['families'], 1)
        # The bridge opinion is excluded by this filter, but still joins the two files.
        self.library.setFilters(dict(status='pending', task='location'))
        subset = self.library.statistics
        self.assertEqual((subset['notes'], subset['files'], subset['families']), (2, 2, 1))
        self.assertEqual(subset['family'][0]['key'], stats['family'][0]['key'])
        self.assertEqual([r['notes'] for r in subset['status']], [2, 0, 0])

    def test_scene_tags_are_deduplicated_and_exact_and_compose_with_filters(self):
        tags = {row['label']: row for row in self.library.statistics['sceneTag']}
        self.assertEqual(tags['侧脸']['notes'], 2)
        self.assertEqual(tags['侧脸近景']['notes'], 1)
        self.assertEqual(tags['未标场景']['notes'], 1)
        self.library.setFilters(dict(sceneTag=tags['侧脸']['key']))
        self.assertEqual({r['noteId'] for r in self.library.rows}, {'one', 'three'})
        self.library.setFilters(dict(sceneTag=tags['侧脸']['key'], status='verified', query='夜间'))
        self.assertEqual([r['noteId'] for r in self.library.rows], ['three'])
        self.assertEqual(self.library.statistics['notes'], 1)
        target = self.root / 'filtered.csv'
        self.assertTrue(self.library.export_csv(target))
        with target.open(encoding='utf-8-sig') as stream:
            records = list(csv.reader(stream))
        self.assertEqual(len(records), 2)
        self.assertEqual(records[1][0], self.library.rows[0]['code'])

    def test_anonymous_groups_do_not_expose_names_paths_or_opinion_text(self):
        with patch.object(self.history, 'get', side_effect=AssertionError('media must not be loaded')):
            stats = self.library.statistics
        text = str(stats).casefold()
        for private in ('private', 'group-b', 'secret-folder', 'movie.mp4', 'scene.png', '测试意见'):
            self.assertNotIn(private, text)
        family = stats['family'][0]['key']
        self.library.setFilters(dict(family=family))
        self.assertEqual(self.library.statistics['notes'], 5)
        self.add('aaa.jpg', [note('unrelated')])
        self.library.refresh()
        self.assertEqual(self.library.statistics['notes'], 5)
        self.history.delete(self.third)
        self.library.refresh()
        self.assertEqual(self.library.statistics['notes'], 4)

    def test_save_refresh_and_view_reset_preserve_narrowing_until_explicit_reset(self):
        self.library.setFilters(dict(task='generation', status='verified'))
        row = self.library.rows[0]
        self.assertTrue(self.library.save(row['id'], dict(status='pending')))
        self.assertEqual(self.library.statistics['notes'], 1)
        self.assertEqual(self.library.rows[0]['status'], 'verified')
        self.assertTrue(self.library.message)
        with patch.object(self.history, 'case_entries', side_effect=AssertionError('unexpected database read')):
            self.library.resetView()
        self.assertFalse(self.library.message or self.library.error or self.library.blindTotal)
        self.assertEqual(self.library.statistics['notes'], 6)
        self.library.history = HistoryStore(self.root / 'other.sqlite3')
        self.library.refresh()
        self.library.resetView()
        empty = self.library.statistics
        self.assertEqual(empty['notes'], 0)
        self.assertFalse(empty['family'] or empty['sceneTag'] or self.library.rows)
        self.assertEqual([r['notes'] for r in empty['status']], [0, 0, 0])

    def test_duplicate_import_path_is_one_file_even_in_distinct_records(self):
        self.add('private-file.jpg', [note('copy')])
        self.library.refresh()
        stats = self.library.statistics
        self.assertEqual((stats['notes'], stats['batches'], stats['files'], stats['families']), (7, 6, 4, 2))
        self.library.setFilters(dict(sceneTag='untagged'))
        self.assertEqual(self.library.statistics['notes'], 2)
        self.assertEqual(self.library.statistics['files'], 1)


if __name__ == '__main__':
    unittest.main()
