"""Cross-tabulate the selected review opinions without reading media or predictions."""
from collections import Counter, defaultdict


_COLUMNS = dict(false_positive='疑似误报', false_negative='疑似漏报',
                location='定位问题', other='其他')


def problem_key(issue):
    """Assign one column per opinion, independently of the selected detection task."""
    if issue in ('false_positive', 'false_negative'):
        return issue
    if issue in ('missed_face', 'shifted_box', 'wrong_box'):
        return 'location'
    return 'other'


def batch_scope(value):
    if (not isinstance(value, (list, tuple)) or len(value) > 2
            or any(not isinstance(key, str) or not key.strip() for key in value)):
        return None
    return list(dict.fromkeys(value))


def build_analysis(rows, origins, families, tags, selected_tag='', batch_ids=()):
    """Reuse the library-wide path and family indices even when a filter hides links."""
    def counts(items):
        statuses = Counter(item['status'] for item in items)
        return dict(notes=len(items), files=len({origins[item['id']] for item in items}),
                    families=len({families[item['id']] for item in items}),
                    verified=statuses['verified'], pending=statuses['pending'],
                    insufficient=statuses['insufficient'],
                    warnings=sum(bool(item['warning']) for item in items))

    def line(key, label, items):
        groups = defaultdict(list)
        for item in items:
            groups[problem_key(item['issue'])].append(item)
        cells = [dict(key=k, label=v, **counts(groups[k])) for k, v in _COLUMNS.items()]
        return dict(key=key, label=label, cells=cells, **counts(items))

    def ordered(groups, labels):
        lines = [line(k, labels[k], items) for k, items in groups.items()]
        return sorted(lines, key=lambda item: (-item['notes'], -item['files'], item['label']))

    scenes, tasks = defaultdict(list), defaultdict(list)
    scene_labels, task_labels = {}, {}
    multiple = 0
    for row in rows:
        task_labels[row['task']] = row['taskLabel']
        tasks[row['task']].append(row)
        row_tags = tags[row['id']]
        multiple += len(row_tags) > 1
        for tag, label in row_tags.items():
            # A second scene selection would replace the existing filter and
            # make the drill-down show more opinions than the clicked cell.
            if not selected_tag or tag == selected_tag:
                scene_labels.setdefault(tag, label)
                scenes[tag].append(row)
    # Preserve the actual selection order and keep a zero row for a batch with
    # no matching opinions. Its label (甲 or 乙) is assigned by the view.
    batches = []
    for key in batch_ids:
        entries = [row for row in rows if row['batchId'] == key]
        label = f"第 {entries[0]['batchNo']} 批" if entries else '无匹配意见'
        batches.append(line(key, label, entries))
    # Derive totals directly from the selection. Adding tag rows counts multi-tag
    # opinions repeatedly, and adding distinct file or family counts does too.
    return dict(columns=[dict(key=k, label=v) for k, v in _COLUMNS.items()],
                sceneTag=ordered(scenes, scene_labels), task=ordered(tasks, task_labels), batch=batches,
                totals=line('', '合计', rows), multiTagNotes=multiple,
                hint='按筛选后的复核意见计数。多标签意见分列各场景，合计只计一次。文件按路径去重，同源组按路径和组名合并。')
