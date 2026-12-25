"""Adaptive multi-row shelf geometry for the floating folder view."""
from math import ceil
from types import SimpleNamespace


SPAN = 7
SLOPE = 0.50
RISE = 0.09
CARD_H = 1.03
DX_RATIO = 1.42
DX_TARGET = 2.00
DX_MIN_RATIO = 1.88
SELECT = 1.26
NUDGE = 0.05
DENSITY_MIN = 0.70
DENSITY_MAX = 1.60
MIN_A = 22.0


def clamp(value, low, high):
    return max(low, min(high, value))


def smoothstep(t):
    t = clamp(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def lerp(a, b, t):
    return a + (b - a) * t


def _a_for_ratio(group_w, ratio):
    return group_w / (2.0 + (SPAN - 1) * ratio)


def _dx_for(a, group_w):
    return max(8.0, (group_w - 2.0 * a) / (SPAN - 1))


def _vertical(a):
    dy = max(2.4, RISE * a)
    reach = (CARD_H + SLOPE) * a
    sel_up = SELECT * reach - NUDGE * a
    sel_down = SELECT * reach + NUDGE * a
    gap = max(4.0, 0.08 * a)
    half = a * CARD_H
    card_h = 2.0 * (half + SLOPE * a)
    return dy, half, card_h, sel_up, sel_down, gap


def _row_pack(a, dx):
    dy, half, card_h, sel_up, sel_down, gap = _vertical(a)
    reach = 2.0 * SELECT * a
    shift = 0
    for dcol in range(1, SPAN):
        if dcol * dx < reach - 0.5:
            shift = dcol
        else:
            break
    row_h = sel_up + sel_down + gap + shift * dy
    stagger = (SPAN - 1) * dy
    return dx, dy, half, card_h, stagger, row_h, sel_up, sel_down


def _need_height(a, rows, group_w, header, footer, pad_y):
    packed = _row_pack(a, _dx_for(a, group_w))
    stagger, row_h, sel_up, sel_down = packed[4], packed[5], packed[6], packed[7]
    need = header + footer + 2 * pad_y + stagger + sel_up + sel_down + (rows - 1) * row_h
    return need, packed


def _fit_a(rows, group_w, height, header, footer, pad_y, a_limit):
    lo, hi = 12.0, max(12.0, a_limit)
    best = 12.0
    for _ in range(28):
        mid = (lo + hi) / 2.0
        need, packed = _need_height(mid, rows, group_w, header, footer, pad_y)
        if need <= height + 0.4 and packed[0] >= DX_MIN_RATIO * mid:
            best = mid
            lo = mid
        else:
            hi = mid
    return best


def _side_pad(a):
    return max(12.0, (SELECT - 1.0 + NUDGE) * a + 4.0)


def plan(width, height, count, density=1.0):
    """Fit readable diagonal groups of seven into the floating pane."""
    density = clamp(float(density), DENSITY_MIN, DENSITY_MAX)
    width, height, count = max(1, int(width)), max(1, int(height)), max(0, int(count))
    small = height < 260
    header = 10 if small else 32
    footer = 20 if small else 48
    pad_y = 3.0 if small else 4.0
    groups = 2 if width >= 1400 and count > 28 else 1
    per = groups * SPAN
    gap_g = 28.0 if groups > 1 else 0.0
    rows_all = max(1, ceil(count / per)) if count else 1
    if groups == 1:
        target = 1 if height < 360 else (2 if height < 460 else 3)
    else:
        target = 3 if height < 800 else 5
    want = int(clamp(round(target * density), 1, 16))
    min_a = 16.0 if small else MIN_A

    pad_x = 12.0
    a = 28.0
    rows = 1
    group_w = 80.0
    a_pref = a_limit = 28.0
    for _ in range(3):
        pad_x = _side_pad(a)
        avail_w = max(80.0, width - 2 * pad_x)
        group_w = (avail_w - gap_g * (groups - 1)) / groups
        a_pref = _a_for_ratio(group_w, DX_TARGET)
        a_limit = max(14.0, _a_for_ratio(group_w, DX_MIN_RATIO))

        def fitted(n, gw=group_w, cap=a_limit):
            return _fit_a(n, gw, height, header, footer, pad_y, cap)

        max_rows = 1
        while max_rows < 16 and fitted(max_rows + 1) >= min_a:
            max_rows += 1
        base_rows = min(rows_all, max_rows, max(target, 1))
        if count <= per:
            base_rows = min(rows_all, max_rows)
        base_a = min(fitted(base_rows), a_pref)
        if density <= 1.0:
            rows = base_rows
            if count > per:
                while (rows < min(rows_all, max_rows)
                       and fitted(rows + 1) >= a_pref * 0.92):
                    rows += 1
            a = min(fitted(rows), a_pref)
            if density < 1.0:
                a = min(a_limit, max(a, base_a / density))
                while rows > 1 and _need_height(a, rows, group_w, header, footer, pad_y)[0] > height + 0.4:
                    rows -= 1
                    a = min(a_limit, max(fitted(rows), base_a) / density)
        else:
            rows = min(rows_all, max_rows, max(want, target if count > per else rows_all))
            a = min(fitted(rows), max(min_a, base_a / density))
            while (rows < min(rows_all, max_rows)
                   and fitted(rows + 1) >= a):
                rows += 1
                a = min(fitted(rows), max(min_a, base_a / density))
        a = clamp(a, 14.0, min(a_limit, fitted(rows)))
        if _need_height(a, rows, group_w, header, footer, pad_y)[0] > height + 0.4:
            a = fitted(rows)

    dx, dy, half, card_h, stagger, row_h, sel_up, sel_down = _row_pack(a, _dx_for(a, group_w))
    need, _ = _need_height(a, rows, group_w, header, footer, pad_y)
    extra = max(0.0, height - need)
    if extra > 0:
        row_h += min(18.0, extra / max(1, rows))
    row_w = 2.0 * a + (SPAN - 1) * dx
    inset = max(0.0, (group_w - row_w) / 2.0)
    x0 = pad_x + inset + a
    block = stagger + sel_up + sel_down + (rows - 1) * row_h
    y0 = (header + pad_y
          + max(0.0, (height - header - footer - 2 * pad_y - block) / 2.0)
          + stagger + sel_up)
    name_w = max(18.0, min(1.58 * a, dx - 8.0))
    font_size = int(clamp(round(a * 0.34), 9, 16))
    if not small and density <= 1.05 and width >= 520 and height >= 480:
        font_size = max(11, font_size)
    visible = rows * per
    return SimpleNamespace(
        width=width, height=height, count=count, density=density, small=small,
        header=header, footer=footer, groups=groups, per=per, gap_g=gap_g,
        group_w=group_w, rows=rows, visible=visible, a=a, dx=dx, dy=dy,
        half=half, card_h=card_h, row_h=row_h, x0=x0, y0=y0, name_w=name_w,
        font_size=font_size, pad_x=pad_x)


def rack_end(index, origin, count, visible, span=SPAN):
    """Keep the cursor inside the first seven slots until the rack must slide."""
    if count <= 0:
        return 0.0
    index = int(clamp(index, 0, count - 1))
    if count <= visible:
        return 0.0
    return float(max(0, max(index - (span - 1), min(index, round(origin)))))


def pose_int(index, offset, layout):
    rel = index - offset
    if rel < 0:
        row, col, group = 0, rel, 0
    else:
        row = int(rel // layout.per)
        in_row = rel - row * layout.per
        group = int(in_row // SPAN)
        col = in_row - group * SPAN
    gx = layout.x0 + group * (layout.group_w + layout.gap_g)
    return SimpleNamespace(row=row, col=col, group=group,
                           x=gx + col * layout.dx,
                           y=layout.y0 + row * layout.row_h - col * layout.dy)


def pose_at(index, offset, layout):
    origin = int(offset + 1e-9)
    frac = offset - origin
    if frac < 1e-6:
        pose = pose_int(index, origin, layout)
        pose.op = 1.0
        return pose
    start = pose_int(index, origin, layout)
    end = pose_int(index, origin + 1, layout)
    if start.row == end.row and start.group == end.group:
        return SimpleNamespace(
            row=lerp(start.row, end.row, frac), col=lerp(start.col, end.col, frac),
            group=start.group, x=lerp(start.x, end.x, frac), y=lerp(start.y, end.y, frac),
            op=1.0)
    if frac < 0.5:
        t = frac / 0.5
        start.op = 1.0 - t
        return start
    t = (frac - 0.5) / 0.5
    col = lerp(SPAN, end.col, t)
    gx = layout.x0 + end.group * (layout.group_w + layout.gap_g)
    return SimpleNamespace(
        row=end.row, col=col, group=end.group,
        x=gx + col * layout.dx, y=layout.y0 + end.row * layout.row_h - col * layout.dy,
        op=t)


def visible_span(offset, layout, count):
    if count <= 0:
        return range(0)
    first = max(0, int(offset) - 1)
    last = min(count, int(offset) + layout.visible + 2)
    return range(first, last)


def on_canvas(pose, layout, pad=8):
    if getattr(pose, 'op', 1.0) <= 0.02:
        return False
    # The last visible row is rows-1; anything below it stays off the pane.
    if pose.row < -0.02 or pose.row >= layout.rows:
        return False
    if pose.col < -0.95 or pose.col > SPAN + 0.2:
        return False
    a = layout.a * SELECT
    half = a * CARD_H
    top = pose.y + NUDGE * layout.a - half - SLOPE * a
    bottom = pose.y + NUDGE * layout.a + half + SLOPE * a
    left = pose.x + NUDGE * layout.a - a
    right = pose.x + NUDGE * layout.a + a
    if top < layout.header - pad or bottom > layout.height - layout.footer + pad:
        return False
    return (-pad <= left and right <= layout.width + pad
            and -pad <= top and bottom <= layout.height + pad)
