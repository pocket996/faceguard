"""Short spatial links for review only. Never read scores, identities or calibrated track IDs."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import hypot, isfinite


_MAX_SECONDS = 1.5
_MAX_FRAMES_WITHOUT_CLOCK = 30
_MAX_MISSES = 2


def _number(value):
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def _box(face):
    """Return center x/y and extent. Only older records lack the detector's xywh."""
    if not isinstance(face, dict):
        return None
    detected = face.get('detected_bbox')
    values = detected if detected is not None else face.get('bbox')
    if not isinstance(values, (list, tuple)) or len(values) != 4 or not all(map(_number, values)):
        return None
    x, y, w, h = values
    if detected is None:
        w, h = w - x, h - y
    if w <= 0 or h <= 0:
        return None
    box = x + w / 2, y + h / 2, w, h
    return box if all(map(_number, box)) else None


@dataclass(slots=True)
class _Track:
    frame: int
    step: int
    seconds: float | None
    box: tuple
    previous: tuple | None = None
    older: tuple | None = None

    def recent(self, frame, step, seconds, fps):
        if step - self.step > _MAX_MISSES + 1:
            return False
        if fps:
            return frame - self.frame <= _MAX_SECONDS * fps
        if self.seconds is not None and seconds is not None:
            return 0 < seconds - self.seconds <= _MAX_SECONDS
        return frame - self.frame <= _MAX_FRAMES_WITHOUT_CLOCK

    def predict(self, frame):
        x, y, w, h = self.box
        if self.previous:
            last, _, u, v = self.previous
            # Respect uneven sample spacing but do not extrapolate a short
            # refinement step arbitrarily far across a coarse sampling gap.
            scale = min(2., (frame - self.frame) / (self.frame - last))
            x += (x - u) * scale
            y += (y - v) * scale
        return x, y, w, h

    def extended_prediction(self, frame, step):
        """Use two consistent steps only where the normal prediction is capped."""
        if not self.older or step != self.step + 1:
            return None
        first, first_step, x0, y0 = self.older
        last, _, x1, y1 = self.previous
        span, ahead = self.frame - first, frame - self.frame
        if first_step != self.step - 2 or not 2 * (self.frame - last) < ahead <= 2 * span:
            return None
        x, y, w, h = self.box
        dx, dy = x1 - x0, y1 - y0
        du, dv = x - x1, y - y1
        a, b = hypot(dx, dy), hypot(du, dv)
        # Exclude detector jitter, turns and abrupt changes in speed.
        if min(a, b) < .15 * min(w, h) or dx * du + dy * dv < .86 * a * b:
            return None
        speed = a / (last - first)
        if not .5 * speed <= b / (self.frame - last) <= 2 * speed:
            return None
        sx, sy = (x - x0) * ahead / span, (y - y0) * ahead / span
        if hypot(sx / w, sy / h) > 2.5:
            return None
        return x + sx, y + sy, w, h


@dataclass(slots=True)
class _Choice:
    key: int = -1
    best: float = float('inf')
    second: float = float('inf')

    def offer(self, key, cost):
        if cost < self.best:
            self.key, self.best, self.second = key, cost, self.best
        elif cost < self.second:
            self.second = cost

    def clear(self):
        # Scores are center residuals in face widths/heights, not probabilities.
        return self.key >= 0 and self.second - self.best > .15 + .10 * self.best


def _recover(active, current, centers, frame, step, forward, reverse):
    """Only fill isolated gaps. Never overrule or disambiguate a normal candidate."""
    offers, claims = {}, {}
    for number, state in active.items():
        prediction = state.extended_prediction(frame, step)
        if not prediction:
            continue
        x, y, w, h = prediction
        # Count nearby competitors even outside the tighter acceptance radius.
        lo, hi = bisect_left(centers, x - 1.25 * w), bisect_right(centers, x + 1.25 * w)
        for index in range(lo, hi):
            (u, v, a, b), _ = current[index]
            if not (w / 1.5 <= a <= w * 1.5 and h / 1.5 <= b <= h * 1.5):
                continue
            distance = hypot(2 * (x - u) / (w + a), 2 * (y - v) / (h + b))
            if distance <= 1:
                offers[number] = index if number not in offers and distance <= .6 else -1
                claims[index] = number if index not in claims else -1
    return {index: number for index, number in claims.items()
            if number >= 0 and offers[number] == index
            and forward[number].key < 0 and reverse[index].key < 0}


def _links(active, current, frame, step):
    """Keep only two costs per endpoint. No greedy assignments or pair-of-pairs scan."""
    centers = [box[0] for box, _ in current]
    forward = {number: _Choice() for number in active}
    reverse = [_Choice() for _ in current]
    for number, state in active.items():
        x, y, w, h = state.predict(frame)
        missed = step - state.step - 1
        radius = .85 if missed else 1.25
        # With scale ratio bounded by 1.8, horizontal candidates must lie
        # within radius * (1 + 1.8) / 2 widths of the predicted center.
        reach = radius * 1.4 * w
        lo, hi = bisect_left(centers, x - reach), bisect_right(centers, x + reach)
        for index in range(lo, hi):
            (u, v, a, b), _ = current[index]
            if not (w / 1.8 <= a <= w * 1.8 and h / 1.8 <= b <= h * 1.8):
                continue
            distance = hypot(2 * (x - u) / (w + a), 2 * (y - v) / (h + b))
            if distance > radius:
                continue
            cost = distance + .35 * (abs(w - a) / (w + a) + abs(h - b) / (h + b)) + .08 * missed
            forward[number].offer(index, cost)
            reverse[index].offer(number, cost)

    matched, ambiguous = {}, set()
    for index, choice in enumerate(reverse):
        if choice.key < 0:
            continue
        back = forward[choice.key]
        if choice.clear() and back.clear() and back.key == index:
            matched[index] = choice.key
        else:
            ambiguous.add(index)
    # A visible but ambiguous continuation must not be resurrected as an
    # occlusion. Unrelated tracks with no candidate can still return briefly.
    retired = {number for number, choice in forward.items() if choice.key in ambiguous}
    if any(choice.key < 0 for choice in reverse):
        matched.update(_recover(active, current, centers, frame, step, forward, reverse))
    return matched, ambiguous, retired


def associate(observations, fps):
    """Return (track, reason) maps in original detail order, without mutating the input.

    New tracks start at a fresh position (start), a sampling gap (gap), a scene
    boundary (cut), a disputed link (ambiguous), or unusable metadata (invalid).
    Only matched and return continue a prior track, after zero or 1–2 missed samples.
    """
    fps = fps if _number(fps) and fps > 0 else None
    rows, result = [], []
    for observation in observations:
        faces = observation.get('faces') or []
        offset = len(result)
        result.extend([None] * len(faces))
        frame = observation.get('frame_index')
        rows.append((frame if type(frame) is int and frame >= 0 else -1, offset, observation, faces))
    rows.sort(key=lambda row: row[0])
    active, next_id, start = {}, 1, 'start'
    for step, (frame, offset, row, faces) in enumerate(rows):
        duplicate = ((step and rows[step - 1][0] == frame)
                     or (step + 1 < len(rows) and rows[step + 1][0] == frame))
        if row.get('scene_cut') is True:
            active, start = {}, 'cut'
        elif duplicate:
            active = {}
        seconds = row.get('seconds')
        seconds = seconds if _number(seconds) and seconds >= 0 else None
        if active:
            active = {k: state for k, state in active.items() if state.recent(frame, step, seconds, fps)}
            if not active:
                start = 'gap'
        current = []
        for detail, face in enumerate(faces, offset):
            box = _box(face) if frame >= 0 and not duplicate else None
            if not box:
                result[detail] = dict(track=next_id, reason='invalid')
                next_id += 1
            else:
                current.append((box, detail))
        if not current:
            continue
        current.sort()
        matched, ambiguous, retired = _links(active, current, frame, step)
        for number in retired:
            active.pop(number)
        for index, (box, detail) in enumerate(current):
            previous = older = None
            if index in matched:
                number = matched[index]
                old = active[number]
                previous = old.frame, old.step, old.box[0], old.box[1]
                older = old.previous
                reason = 'matched' if step == old.step + 1 else 'return'
            else:
                number, next_id = next_id, next_id + 1
                reason = 'ambiguous' if index in ambiguous else start
            active[number] = _Track(frame, step, seconds, box, previous, older)
            result[detail] = dict(track=number, reason=reason)
        start = 'start'
    return result
