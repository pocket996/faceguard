"""Ordered review progress. No filter text, media, fields or drafts in checkpoints."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4


def start(rows):
    actions = dict.fromkeys(row['id'] for row in rows if row['status'] == 'pending')
    if not actions:
        return None
    started = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
    return dict(actions=actions, current=next(iter(actions)), started=started, token=uuid4().hex)


def outcome(action, row):
    """Don't count a deleted or subsequently reclassified note as this round's verdict."""
    expected = 'pending' if action in (None, 'skipped') else action
    if not row or row['status'] != expected:
        return 'unavailable'
    return action or 'remaining'


def remaining(actions, cases):
    return [key for key, action in actions.items() if outcome(action, cases.get(key)) == 'remaining']


def advance(state, cases, key, action):
    actions = state['actions'].copy()
    rest = remaining(actions, cases)
    # Continue after the chosen row, wrapping once if the user jumped to the end.
    current = rest[(rest.index(key) + 1) % len(rest)] if len(rest) > 1 else ''
    actions[key] = action
    return dict(state, actions=actions, current=current, token=uuid4().hex)


def summary(state, cases):
    result = dict(active=bool(state), total=0, rows=[], current='', started='',
                  verified=0, insufficient=0, pending=0, skipped=0, unavailable=0)
    if state:
        actions = state['actions']
        result.update(started=state['started'], total=len(actions))
        for key, action in actions.items():
            row = cases.get(key)
            status = outcome(action, row)
            if status == 'remaining':
                result['rows'].append(row)
                if not result['current'] or key == state['current']:
                    result['current'] = key
            else:
                result[status] += 1
    return result
