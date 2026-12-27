"""Use Unicode extended grapheme clusters for local editing and display cuts."""
from bisect import bisect_left

import regex
from w2_shaping import complex_text

CLUSTER = regex.compile(r'\X')


def boundaries(value):
    if value.isascii() and '\r\n' not in value:
        return range(len(value) + 1)
    return [0, *(m.end() for m in CLUSTER.finditer(value))]


def move(value, offset, step=0):
    cuts = boundaries(value)
    return cuts[max(0, min(len(cuts) - 1, bisect_left(cuts, offset) + step))]


def prefix(value, limit):
    """Bound received fields without splitting a grapheme across the limit."""
    if len(value) <= limit:
        return value
    # Look ahead to see if the last cluster continues past the cut.
    return value[:move(value[:limit+1], limit+1, -1)]


def shaped_end(text, start, width, measure):
    # Joining, kerning and mark positions can change when a cluster is appended.
    # Probe increasingly long runs, then refine just the first overflowing run.
    ends = [start]
    goal = 8
    for match in CLUSTER.finditer(text, start):
        if text[match.start()] in '\r\n':
            break
        ends.append(match.end())
        if len(ends) > goal:
            if measure(text[start:ends[-1]]) > width:
                break
            goal *= 2
    hi = len(ends)-1
    if not hi or measure(text[start:ends[-1]]) <= width:
        return ends[-1]
    lo = 1  # Always consume at least one cluster, even on a very narrow screen.
    while lo < hi:
        mid = (hi+lo+1)//2
        if measure(text[start:ends[mid]]) <= width:
            lo = mid
        else:
            hi = mid-1
    if lo == len(ends)-1:
        return ends[lo]
    for i in range(lo, 0, -1):
        if text[ends[i]].isspace():
            return ends[i]
    return ends[lo]


def measured_lines(text, width, measure):
    """Yield source offsets and whole graphemes. Keep oversized words readable."""
    shaped = complex_text(text)
    widths = {}
    start = 0
    while start < len(text):
        end, used, space = start, 0, None
        if shaped:
            end = shaped_end(text, start, width, measure)
        while not shaped and end < len(text) and text[end] not in '\r\n':
            match = CLUSTER.match(text, end)
            ch = match.group()
            if ch not in widths:
                widths[ch] = measure(ch)
            if ch.isspace() and end > start:
                space = end
            used += widths[ch]
            if used > width and end > start:
                if space is not None:
                    end = space
                break
            end = match.end()
        yield start, text[start:end].strip()
        start = end
        while start < len(text) and text[start].isspace():
            start += 1


def shorten(value, width, measure):
    if measure(value) <= width:
        return value
    cuts = boundaries(value)
    lo, hi = 0, len(cuts) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(value[:cuts[mid]] + '…') <= width:
            lo = mid
        else:
            hi = mid - 1
    return value[:cuts[lo]] + '…' if width >= measure('…') else ''
