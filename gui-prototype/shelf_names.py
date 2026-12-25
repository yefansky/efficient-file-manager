"""Cover captions: measured wrapping, head/tail shortening, full selected names."""


def file_suffix(name, is_dir):
    if is_dir or not name:
        return ''
    dot = name.rfind('.')
    if dot <= 0 or dot == len(name) - 1:
        return ''
    return name[dot:]


def shorten(name, measure, width, suffix=''):
    if not name or measure(name) <= width:
        return name
    if measure('…') > width:
        return '…'
    tail_min = len(suffix) if suffix and name.endswith(suffix) else 0
    best = '…'
    max_keep = min(64, len(name))
    for keep in range(max_keep, -1, -1):
        tail = max(keep, tail_min)
        head = keep
        if head + tail >= len(name):
            text = name
        elif tail:
            text = name[:head] + '…' + name[-tail:]
        else:
            text = name[:head] + '…'
        if measure(text) <= width:
            return text
    if tail_min:
        tail = name[-tail_min:]
        if measure('…' + tail) <= width:
            return '…' + tail
        if measure(tail) <= width:
            return tail
    return best


def _split_two(name, measure, width):
    if measure(name) <= width:
        return [name]
    best = None
    mid = len(name) / 2
    for i in range(1, len(name)):
        left, right = name[:i].rstrip(), name[i:].lstrip()
        if not left or not right:
            continue
        if measure(left) <= width and measure(right) <= width:
            punct = 0 if name[i - 1] in ' -_./\\' or name[i] in ' -_./\\' else 1
            score = (punct, abs(i - mid), -len(left))
            if best is None or score < best[0]:
                best = (score, [left, right])
    return best[1] if best else None


def _shorten_two(name, measure, width, suffix=''):
    """Keep head, tail and suffix across two measured lines."""
    if measure(name) <= width * 2:
        split = _split_two(name, measure, width)
        if split:
            return split
    tail_min = len(suffix) if suffix and name.endswith(suffix) else 0
    for keep in range(min(48, len(name) // 2), 0, -1):
        tail = max(keep, tail_min)
        if keep + tail >= len(name):
            candidate = name
        else:
            candidate = name[:keep] + '…' + name[-tail:]
        split = _split_two(candidate, measure, width)
        if split:
            return split
        if measure(candidate) <= width:
            return [candidate]
    one = shorten(name, measure, width, suffix)
    return [one]


def cover_lines(name, measure, width, is_dir=False):
    """One or two horizontal lines that fit the measured cover width."""
    name = name or ''
    width = max(8, width)
    if measure(name) <= width:
        return [name]
    split = _split_two(name, measure, width)
    if split:
        return split
    return _shorten_two(name, measure, width, file_suffix(name, is_dir))


def caption_lines(name, measure, width, max_lines=3):
    """Prefer the complete selected name, wrapping before any shortening."""
    name = name or ''
    width = max(8, width)
    if measure(name) <= width:
        return [name]
    lines, rest = [], name
    while rest and len(lines) < max_lines:
        if measure(rest) <= width:
            lines.append(rest)
            rest = ''
            break
        cut = 1
        for i in range(1, len(rest) + 1):
            if measure(rest[:i]) <= width:
                cut = i
            else:
                break
        if len(lines) == max_lines - 1:
            lines.append(rest if measure(rest) <= width else shorten(rest, measure, width))
            rest = ''
            break
        lines.append(rest[:cut])
        rest = rest[cut:]
    return lines or [name]


def boxes_overlap(a, b, pad=1):
    return not (a[2] + pad <= b[0] or b[2] + pad <= a[0]
                or a[3] + pad <= b[1] or b[3] + pad <= a[1])
