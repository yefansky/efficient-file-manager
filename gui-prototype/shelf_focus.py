"""Focus depth, scale and in-row spacing for the floating shelf."""
from types import SimpleNamespace

from shelf_layout import CARD_H, SLOPE, clamp, lerp


BACK = 0.95
FRONT = 1.40
COME_X = 0.08
COME_Y = 0.09
AWAY_X = 0.03
AWAY_Y = 0.03
EDGE = 3.0
MIN_FOCUS_GAP = 8.0
MAX_IDLE_OVERLAP = 3.5


def card_half(layout_a, focus):
    t = clamp(focus, 0.0, 1.0)
    return layout_a * (BACK + (FRONT - BACK) * t)


def depth_shift(layout, focus):
    t = clamp(focus, 0.0, 1.0)
    dx = ((1.0 - t) * AWAY_X - t * COME_X) * layout.a
    dy = (-(1.0 - t) * AWAY_Y + t * COME_Y) * layout.a
    return dx, dy


def _group_limits(layout, group):
    width = float(layout.width)
    if layout.groups <= 1:
        return EDGE, width - EDGE
    span = layout.group_w + layout.gap_g
    inner = max(4.0, layout.gap_g * 0.40)
    origin = layout.x0 - layout.a + group * span
    left = EDGE if group <= 0 else origin - inner
    right = width - EDGE if group >= layout.groups - 1 else origin + layout.group_w + inner
    return left, right


def _clamp_xy(x, y, half_w, half_h, layout, left, right):
    if x - half_w < left:
        x = left + half_w
    if x + half_w > right:
        x = right - half_w
    top = y - half_h - SLOPE * half_w
    bottom = y + half_h + SLOPE * half_w
    floor = layout.header + 1.0
    ceil = layout.height - layout.footer - 1.0
    if top < floor:
        y += floor - top
    elif bottom > ceil:
        y -= bottom - ceil
    return x, y


def _card(index, pose, x, y, half_w, focus):
    return SimpleNamespace(
        i=index, pose=pose, x=x, y=y, a=half_w, half=half_w * CARD_H,
        f=focus, row=pose.row, group=pose.group, col=pose.col)


def _rest_gap(items, layout):
    idle = card_half(layout.a, 0.0)
    if len(items) < 2:
        return max(0.0, layout.dx - 2.0 * idle)
    gaps = [items[j + 1][1].x - items[j][1].x - 2.0 * idle
            for j in range(len(items) - 1)]
    return sum(gaps) / len(gaps)


def _pair_gap(focus_gap, idle_gap, left_f, right_f):
    return idle_gap + (focus_gap - idle_gap) * max(left_f, right_f)


def _overlap_limit(layout):
    name_pad = max(0.0, layout.a - layout.name_w / 2.0)
    return min(MAX_IDLE_OVERLAP, max(0.0, name_pad - 2.0))


def _clamp_y(y, half_w, half_h, layout):
    top = y - half_h - SLOPE * half_w
    bottom = y + half_h + SLOPE * half_w
    floor = layout.header + 1.0
    ceil = layout.height - layout.footer - 1.0
    if top < floor:
        y += floor - top
    elif bottom > ceil:
        y -= bottom - ceil
    return y


def _shift_span(xs, halves, left, right):
    if not xs:
        return xs
    if xs[0] - halves[0] < left:
        delta = left - (xs[0] - halves[0])
        xs = [x + delta for x in xs]
    if xs[-1] + halves[-1] > right:
        delta = (xs[-1] + halves[-1]) - right
        xs = [x - delta for x in xs]
    return xs


def _needed_width(halves, focuses, idle_gap, focus_gap):
    width = 2.0 * sum(halves)
    for j in range(len(halves) - 1):
        width += _pair_gap(focus_gap, idle_gap, focuses[j], focuses[j + 1])
    return width


def _left_width(halves, focuses, idle_gap, focus_gap, peak):
    width = 0.0
    for j in range(peak):
        width += 2.0 * halves[j]
        width += _pair_gap(focus_gap, idle_gap, focuses[j], focuses[j + 1])
    return width


def _right_width(halves, focuses, idle_gap, focus_gap, peak):
    width = 0.0
    for j in range(peak + 1, len(halves)):
        width += _pair_gap(focus_gap, idle_gap, focuses[j - 1], focuses[j])
        width += 2.0 * halves[j]
    return width


def _compress_left(halves, focuses, idle_gap, focus_gap, peak, avail, layout):
    need = _left_width(halves, focuses, idle_gap, focus_gap, peak)
    if need <= avail + 0.05 or peak <= 0:
        return idle_gap, focus_gap
    idle_pairs = sum(1 for j in range(peak) if max(focuses[j], focuses[j + 1]) <= 0.001)
    if idle_pairs:
        idle_gap = clamp(idle_gap - (need - avail) / idle_pairs,
                         -_overlap_limit(layout), idle_gap)
        need = _left_width(halves, focuses, idle_gap, focus_gap, peak)
    if need > avail and focus_gap > 0.0:
        focus_pairs = max(1, peak - idle_pairs)
        focus_gap = max(0.0, focus_gap - (need - avail) / focus_pairs)
    return idle_gap, focus_gap


def _compress_right(halves, focuses, idle_gap, focus_gap, peak, avail, layout):
    n = len(halves)
    need = _right_width(halves, focuses, idle_gap, focus_gap, peak)
    if need <= avail + 0.05 or peak >= n - 1:
        return idle_gap, focus_gap
    idle_pairs = sum(1 for j in range(peak, n - 1) if max(focuses[j], focuses[j + 1]) <= 0.001)
    if idle_pairs:
        idle_gap = clamp(idle_gap - (need - avail) / idle_pairs,
                         -_overlap_limit(layout), idle_gap)
        need = _right_width(halves, focuses, idle_gap, focus_gap, peak)
    if need > avail and focus_gap > 0.0:
        focus_pairs = max(1, (n - 1 - peak) - idle_pairs)
        focus_gap = max(0.0, focus_gap - (need - avail) / focus_pairs)
    return idle_gap, focus_gap


def _rebuild_from_peak(halves, focuses, idle_gap, focus_gap, rest_xs, left, right, layout,
                      peak=None):
    n = len(halves)
    if peak is None:
        peak = max(range(n), key=lambda j: (focuses[j], -j))
    peak_x = clamp(rest_xs[peak], left + halves[peak], right - halves[peak])
    left_idle, left_focus = idle_gap, focus_gap
    right_idle, right_focus = idle_gap, focus_gap
    if peak > 0:
        left_idle, left_focus = _compress_left(
            halves, focuses, idle_gap, focus_gap, peak,
            peak_x - halves[peak] - left, layout)
    if peak < n - 1:
        right_idle, right_focus = _compress_right(
            halves, focuses, idle_gap, focus_gap, peak,
            right - (peak_x + halves[peak]), layout)

    xs = [0.0] * n
    xs[peak] = peak_x
    for j in range(peak - 1, -1, -1):
        gap = _pair_gap(left_focus, left_idle, focuses[j], focuses[j + 1])
        xs[j] = xs[j + 1] - halves[j + 1] - halves[j] - gap
    for j in range(peak + 1, n):
        gap = _pair_gap(right_focus, right_idle, focuses[j - 1], focuses[j])
        xs[j] = xs[j - 1] + halves[j - 1] + halves[j] + gap

    if xs[0] - halves[0] < left:
        peak_x += left - (xs[0] - halves[0])
        peak_x = clamp(peak_x, left + halves[peak], right - halves[peak])
        xs[peak] = peak_x
        for j in range(peak - 1, -1, -1):
            gap = _pair_gap(left_focus, left_idle, focuses[j], focuses[j + 1])
            xs[j] = xs[j + 1] - halves[j + 1] - halves[j] - gap
        for j in range(peak + 1, n):
            gap = _pair_gap(right_focus, right_idle, focuses[j - 1], focuses[j])
            xs[j] = xs[j - 1] + halves[j - 1] + halves[j] + gap
    if xs[-1] + halves[-1] > right:
        peak_x -= (xs[-1] + halves[-1]) - right
        peak_x = clamp(peak_x, left + halves[peak], right - halves[peak])
        xs[peak] = peak_x
        for j in range(peak - 1, -1, -1):
            gap = _pair_gap(left_focus, left_idle, focuses[j], focuses[j + 1])
            xs[j] = xs[j + 1] - halves[j + 1] - halves[j] - gap
        for j in range(peak + 1, n):
            gap = _pair_gap(right_focus, right_idle, focuses[j - 1], focuses[j])
            xs[j] = xs[j - 1] + halves[j - 1] + halves[j] + gap
    return _shift_span(xs, halves, left, right)


def _fit_idle_gap(halves, focuses, idle_gap, focus_gap, left, right, layout):
    avail = max(8.0, right - left)
    idle_pairs = sum(1 for j in range(len(halves) - 1) if max(focuses[j], focuses[j + 1]) <= 0.001)
    need = _needed_width(halves, focuses, idle_gap, focus_gap)
    if need <= avail + 0.05:
        return idle_gap, focus_gap
    if idle_pairs:
        idle_gap = clamp(idle_gap - (need - avail) / idle_pairs,
                         -_overlap_limit(layout), idle_gap)
        need = _needed_width(halves, focuses, idle_gap, focus_gap)
    if need > avail and focus_gap > 0.0:
        focus_pairs = max(1, len(halves) - 1 - idle_pairs)
        focus_gap = max(0.0, focus_gap - (need - avail) / focus_pairs)
    return idle_gap, focus_gap


def _rest_card(index, pose, layout, focus):
    half_w = card_half(layout.a, focus)
    dx, dy = depth_shift(layout, focus)
    left, right = _group_limits(layout, int(round(pose.group)))
    x, y = _clamp_xy(pose.x + dx, pose.y + dy, half_w, half_w * CARD_H, layout, left, right)
    return _card(index, pose, x, y, half_w, focus)


def _pack_group(items, layout, weights):
    items = sorted(items, key=lambda item: (item[1].col, item[0]))
    focuses = [clamp(float(weights.get(index, 0.0)), 0.0, 1.0) for index, _ in items]
    if max(focuses) <= 0.001 or len(items) == 1:
        return [_rest_card(index, pose, layout, focuses[j])
                for j, (index, pose) in enumerate(items)]

    halves = [card_half(layout.a, focus) for focus in focuses]
    n = len(items)
    left, right = _group_limits(layout, int(round(items[0][1].group)))
    idle_gap = _rest_gap(items, layout)
    focus_gap = max(MIN_FOCUS_GAP, idle_gap + 5.5)
    idle_gap, focus_gap = _fit_idle_gap(
        halves, focuses, idle_gap, focus_gap, left, right, layout)
    rest_xs = []
    for j, (_index, pose) in enumerate(items):
        dx, _dy = depth_shift(layout, focuses[j])
        rest_xs.append(pose.x + dx)
    ranked = sorted(range(n), key=lambda j: (focuses[j], -j), reverse=True)
    peak = ranked[0]
    xs = _rebuild_from_peak(
        halves, focuses, idle_gap, focus_gap, rest_xs, left, right, layout, peak)
    if n > 1 and focuses[ranked[1]] > 0.001:
        other = ranked[1]
        alt = _rebuild_from_peak(
            halves, focuses, idle_gap, focus_gap, rest_xs, left, right, layout, other)
        total = focuses[peak] + focuses[other]
        mix = focuses[other] / total if total else 0.0
        xs = [lerp(xs[j], alt[j], mix) for j in range(n)]
        xs = _shift_span(xs, halves, left, right)

    placed = []
    for j, (index, pose) in enumerate(items):
        _dx, dy = depth_shift(layout, focuses[j])
        y = _clamp_y(pose.y + dy, halves[j], halves[j] * CARD_H, layout)
        placed.append(_card(index, pose, xs[j], y, halves[j], focuses[j]))
    return placed


def place_visible(visible, layout, weights):
    """Adjust draw/hit geometry from existing poses without dropping rows."""
    groups = {}
    for index, pose in visible:
        key = (int(round(pose.row)), int(round(pose.group)))
        groups.setdefault(key, []).append((index, pose))

    placed = {}
    for items in groups.values():
        for card in _pack_group(items, layout, weights or {}):
            placed[card.i] = card
    return [placed[index] for index, _ in visible]
