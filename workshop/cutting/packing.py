"""Linear and guillotine stock planning. Integer ticks preserve schedule precision."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from functools import cache
from itertools import combinations, product
from math import prod

from ..parts.catalog import require

TICKS = 100_000  # A building cut list carries five digits after the mm decimal.


def ticks(value, *, zero=False):
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"Invalid length {value!r}") from exc
    require(amount.is_finite() and 0 <= amount <= 1e7, "Expected a finite length in mm")
    n = amount * TICKS
    require(
        n == int(n) and (n > 0 or zero),
        f"Expected a positive length at 0.00001 mm precision, got {value}",
    )
    return int(n)


def mm(n):
    return n / TICKS


@dataclass(frozen=True)
class Piece:
    id: str
    group: str
    w: int
    h: int = 1  # Unit height turns board area into length.
    grain: str = "width"

    def options(self, rotate):
        if self.grain != "height":
            yield self.w, self.h, False
        if self.grain == "height" or (
            self.grain == "none" and rotate and self.w != self.h
        ):
            yield self.h, self.w, True


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def area(self):
        return self.w * self.h

    def apart(self, other, kerf):
        return (
            self.x + self.w + kerf <= other.x
            or other.x + other.w + kerf <= self.x
            or self.y + self.h + kerf <= other.y
            or other.y + other.h + kerf <= self.y
        )


@dataclass
class Stock:
    group: str
    w: int
    h: int
    inner: Rect
    layouts: list = field(default_factory=list)  # (ID, finished rectangle, rotated)
    offcuts: list = field(default_factory=list)
    cuts: list = field(default_factory=list)  # swept kerf rectangles
    # Aligned with cuts. A placement can consume zero, one or two strips.
    cut_owners: list = field(default_factory=list, compare=False, repr=False)

    @property
    def used(self):
        return sum(box.area for _, box, _ in self.layouts)


def _board(row, size, trim, kerf):
    stock = Stock(row[0].group, size, 1, Rect(trim, 0, size - 2 * trim, 1))
    x = trim
    for p in row:
        stock.layouts.append((p.id, Rect(x, 0, p.w, 1), False))
        x += p.w
        loss = min(kerf, size - trim - x)
        if loss:
            stock.cuts.append(Rect(x, 0, loss, 1))
            stock.cut_owners.append((p.id, "Y"))
            x += loss
    if x < size - trim:
        stock.offcuts.append(Rect(x, 0, size - trim - x, 1))
    return stock


def _patterns(pieces, lengths, trim, kerf):
    """Try all cut patterns for small jobs. Collapse identical lengths into counts."""
    by_length = defaultdict(list)
    for piece in sorted(pieces, key=lambda p: p.id, reverse=True):
        by_length[piece.w].append(piece)
    widths = sorted(by_length, reverse=True)
    start = tuple(len(by_length[w]) for w in widths)
    # Bound enumeration of count vectors, then the work to match them. Large
    # schedules retain the full-size-cap search used by building plans.
    if len(pieces) > 100 or prod(n + 1 for n in start) > 20_000:
        return None
    # Any solution can start with the board containing its longest remaining piece.
    # Group only the feasible patterns by that piece before solving subproblems.
    patterns = [[] for _ in widths]
    for counts in product(*(range(n + 1) for n in start)):
        if not any(counts):
            continue
        needed = 2 * trim - kerf + sum(n * (w + kerf) for n, w in zip(counts, widths))
        index = bisect_left(lengths, needed)
        if index < len(lengths):
            first = next(i for i, n in enumerate(counts) if n)
            size = lengths[index]
            patterns[first].append((counts, size, max(0, size - needed - kerf)))
    work = sum(
        len(choices) * prod(n + 1 for n in start[i:])
        for i, choices in enumerate(patterns)
    )
    if work > 800_000:
        return None

    @cache
    def best(state):
        if not any(state):
            return (0, 0, 0), ()
        first = next(i for i, n in enumerate(state) if n)
        winner = None
        for counts, size, offcut in patterns[first]:
            after = tuple(n - k for n, k in zip(state, counts))
            if min(after) < 0:
                continue
            (total, qty, neg_scrap), _ = best(after)
            score = (total + size, qty + 1, min(neg_scrap, -offcut))
            if winner is None or score < winner[0]:
                winner = score, (counts, size, after)
        return winner

    state = start
    plan = []
    while any(state):
        _, (counts, size, state) = best(state)
        row = [by_length[w].pop() for w, n in zip(widths, counts) for _ in range(n)]
        plan.append(_board(row, size, trim, kerf))
    best.cache_clear()
    return plan


def _balance_board_slack(plan, lengths, trim, kerf, min_gain=None):
    """Redistribute pieces across same-group boards to lift the tightest spare margin.

    Never increases any board's purchased length or total board count.
    """
    if len(plan) < 2:
        return plan
    if min_gain is None:
        min_gain = ticks(3.175)  # 1/8 in
    require(min_gain > 0, "min_gain must be positive")
    by_id = {}
    for stock in plan:
        for pid, rect, _ in stock.layouts:
            by_id[pid] = Piece(pid, stock.group, rect.w)

    def spare(rows, size):
        needed = 2 * trim - kerf + sum(p.w + kerf for p in rows)
        return size - needed - kerf if rows else size - 2 * trim

    rows = [[by_id[pid] for pid, _, _ in stock.layouts] for stock in plan]
    sizes = [stock.w for stock in plan]

    while True:
        best = None
        for src in range(len(rows)):
            if len(rows[src]) < 2:
                continue
            src_spare = spare(rows[src], sizes[src])
            for dst in range(len(rows)):
                if dst == src or rows[dst][0].group != rows[src][0].group:
                    continue
                dst_spare = spare(rows[dst], sizes[dst])
                cur_min = min(src_spare, dst_spare)
                for idx, piece in enumerate(rows[src]):
                    new_src_rows = rows[src][:idx] + rows[src][idx + 1 :]
                    new_dst_rows = rows[dst] + [piece]
                    dst_needed = 2 * trim - kerf + sum(p.w + kerf for p in new_dst_rows)
                    if dst_needed > sizes[dst]:
                        continue
                    new_src_spare = spare(new_src_rows, sizes[src])
                    new_dst_spare = spare(new_dst_rows, sizes[dst])
                    new_min = min(new_src_spare, new_dst_spare)
                    gain = new_min - cur_min
                    if gain < min_gain:
                        continue
                    score = (gain, new_min, -idx)
                    if best is None or score > best[0]:
                        best = (score, src, dst, idx, new_src_rows, new_dst_rows)
        if best is None:
            break
        _, src, dst, _, new_src_rows, new_dst_rows = best
        rows[src] = new_src_rows
        rows[dst] = new_dst_rows

    return [_board(row, size, trim, kerf) for row, size in zip(rows, sizes, strict=True)]


def boards(pieces, lengths, trim, kerf, *, search=False):
    """Try best-fit decreasing at each stock-size cap. Shorten every finished bin."""
    longest = max(p.w for p in pieces) + 2 * trim
    require(
        longest <= max(lengths),
        f"{max(pieces, key=lambda p: p.w).id} needs {mm(longest)} mm including trims. Increase board_lengths_mm or revise the design.",
    )
    if search and (plan := _patterns(pieces, lengths, trim, kerf)):
        return _balance_board_slack(plan, lengths, trim, kerf)
    ordered = sorted(pieces, key=lambda p: (-p.w, p.id))
    best = None
    for cap in lengths:
        if cap < longest:
            continue
        bins = []
        remaining = []
        for piece in ordered:
            fit = min(
                ((v, i) for i, v in enumerate(remaining) if v >= piece.w + kerf),
                default=None,
            )
            if fit is None:
                bins.append([piece])
                remaining.append(cap - 2 * trim - piece.w)
            else:
                i = fit[1]
                bins[i].append(piece)
                remaining[i] -= piece.w + kerf
        plan = []
        for row, left in zip(bins, remaining, strict=True):
            size = next(n for n in lengths if n >= cap - left)
            plan.append(_board(row, size, trim, kerf))
        score = (sum(s.w for s in plan), len(plan))
        if best is None or score < best[0]:
            best = (score, plan)
    return _balance_board_slack(best[1], lengths, trim, kerf)


def split(box, w, h, kerf, vertical):
    """Separate one corner piece with at most two straight cuts across the free region."""
    x, y = box.x, box.y
    dx, dy = box.w - w, box.h - h
    kx, ky = min(kerf, dx), min(kerf, dy)
    rise = box.h if vertical else h
    run = w if vertical else box.w
    scraps = []
    cuts = []
    if dx > kx:
        scraps.append(Rect(x + w + kx, y, dx - kx, rise))
    if dy > ky:
        scraps.append(Rect(x, y + h + ky, run, dy - ky))
    if kx:
        cuts.append(Rect(x + w, y, kx, rise))
    if ky:
        cuts.append(Rect(x, y + h, run, ky))
    return scraps, cuts if vertical else list(reversed(cuts))


def _sheets_single(pieces, size, trim, kerf, rotate, *, search=False):
    """Try several input orders and split directions. Tie-break by largest remnant."""
    width, height = size
    usable = Rect(trim, trim, width - 2 * trim, height - 2 * trim)
    require(min(usable.w, usable.h) > 0, "Sheet trim consumes the stock")
    for p in pieces:
        require(
            any(w <= usable.w and h <= usable.h for w, h, _ in p.options(rotate)),
            f"Panel {p.id} exceeds usable stock in the allowed grain orientation",
        )

    def pack(order, first, turn_first):
        plan = []
        for p in sorted(pieces, key=lambda p: (-order(p), p.id)):
            candidates = []
            for i, s in enumerate(plan):
                for j, box in enumerate(s.offcuts):
                    for w, h, r in p.options(rotate):
                        if w <= box.w and h <= box.h:
                            candidates.append(
                                (box.area, min(box.w - w, box.h - h), i, j, w, h, r)
                            )
            if candidates:
                _, _, i, j, w, h, r = min(candidates)
                s = plan[i]
                box = s.offcuts.pop(j)
            else:
                s = Stock(p.group, width, height, usable)
                plan.append(s)
                box = usable
                options = [
                    opt
                    for opt in p.options(rotate)
                    if opt[0] <= box.w and opt[1] <= box.h
                ]
                w, h, r = options[-1 if turn_first else 0]
            vertical = (box.w - w > box.h - h) if first is None else first
            free, cuts = split(box, w, h, kerf, vertical)
            s.offcuts.extend(free)
            s.cuts.extend(cuts)
            s.cut_owners.extend((p.id, "Y" if c.x == box.x + w else "X") for c in cuts)
            s.layouts.append((p.id, Rect(box.x, box.y, w, h), r))
        return plan

    orders = (lambda p: p.w * p.h, lambda p: max(p.w, p.h), lambda p: min(p.w, p.h))
    if search:
        orders += (lambda p: p.w, lambda p: p.h)
    turns = (
        (False, True)
        if search and rotate and any(p.grain == "none" for p in pieces)
        else (False,)
    )
    return min(
        (
            pack(order, first, turn)
            for first in (True, False, None)
            for order in orders
            for turn in turns
        ),
        key=lambda plan: (
            len(plan),
            -max((r.area for s in plan for r in s.offcuts), default=0),
        ),
    )


def sheets(pieces, size, trim, kerf, rotate, *, search=False, sizes=None):
    """Pack panels onto one sheet size or select the minimum-area mix from candidate sizes."""
    if not sizes:
        return _sheets_single(pieces, size, trim, kerf, rotate, search=search)
    candidates = sorted(set(sizes), key=lambda s: (s[0] * s[1], s[0], s[1]))
    if len(candidates) == 1:
        return _sheets_single(pieces, candidates[0], trim, kerf, rotate, search=search)
    for w, h in candidates:
        require(min(w - 2 * trim, h - 2 * trim) > 0, "Sheet trim consumes the stock")
    for p in pieces:
        require(
            any(
                w <= cw - 2 * trim and h <= ch - 2 * trim
                for cw, ch in candidates
                for w, h, _ in p.options(rotate)
            ),
            f"Panel {p.id} exceeds usable stock in the allowed grain orientation",
        )
    by_id = {p.id: p for p in pieces}

    def fits_all(sub, cw, ch):
        uw, uh = cw - 2 * trim, ch - 2 * trim
        return all(
            any(w <= uw and h <= uh for w, h, _ in p.options(rotate)) for p in sub
        )

    def shrink(plan):
        out = []
        for s in plan:
            sub = [by_id[uid] for uid, _, _ in s.layouts]
            picked = s
            for cw, ch in candidates:
                if cw * ch >= s.w * s.h:
                    break
                if fits_all(sub, cw, ch):
                    attempt = _sheets_single(
                        sub, (cw, ch), trim, kerf, rotate, search=search
                    )
                    if len(attempt) == 1:
                        picked = attempt[0]
                        break
            out.append(picked)
        return out

    caps = [c for c in candidates if fits_all(pieces, *c)]
    if caps:
        plans = [
            shrink(_sheets_single(pieces, cap, trim, kerf, rotate, search=search))
            for cap in caps
        ]
    else:
        # Fallback: assign each piece to the smallest sheet that fits it, then pack per size.
        by_cap = defaultdict(list)
        for p in pieces:
            cap = next(c for c in candidates if fits_all([p], *c))
            by_cap[cap].append(p)
        plans = [
            shrink(
                [
                    s
                    for cap, group in by_cap.items()
                    for s in _sheets_single(group, cap, trim, kerf, rotate, search=search)
                ]
            )
        ]
    return min(
        plans,
        key=lambda plan: (
            sum(s.w * s.h for s in plan),
            len(plan),
            -max((r.area for s in plan for r in s.offcuts), default=0),
        ),
    )


def verify(stocks, pieces, kerf, rotate):
    """Independently reconcile all material, clearances and scheduled identities."""
    pending = {p.id: p for p in pieces}
    require(len(pending) == len(pieces), "Duplicate cut IDs")
    for stock in stocks:
        valid = stock.inner
        blocks = []
        for label, rect, rotated in stock.layouts:
            p = pending.pop(label, None)
            require(
                p
                and p.group == stock.group
                and (rect.w, rect.h, rotated) in p.options(rotate),
                f"Invalid stock, orientation or piece {label}",
            )
            blocks.append(rect)
        for a, b in combinations(blocks, 2):
            require(a.apart(b, kerf), "Insufficient kerf between cuts")
        blocks += stock.offcuts + stock.cuts
        for b in blocks:
            require(
                b.w > 0
                and b.h > 0
                and valid.x <= b.x
                and valid.y <= b.y
                and b.x + b.w <= valid.x + valid.w
                and b.y + b.h <= valid.y + valid.h,
                "Cut outside usable stock",
            )
        require(sum(b.area for b in blocks) == valid.area, "Cut balance discrepancy")
        require(
            all(a.apart(b, 0) for a, b in combinations(blocks, 2)),
            "Overlapping layouts",
        )
    require(not pending, "Missing scheduled pieces")
