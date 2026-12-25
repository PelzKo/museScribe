"""The conductor's full score of a born-digital show (Ghost) as a second reading of the notes of every book.

The full score prints every staff of every bar with its label, shared barlines and bar numbers, so a bar's place
is certain and notes that sound together stand above each other. `read_song` reads it straight from the drawing
(glyphs, stems, beams, curves; no Audiveris, no homr) and shares only the glyph helpers with the part books.
Times and keys come from the workbook. Which staff is which book: show.yaml `full_score`.

A staff bar is read when its values fill it, in one voice or stems up / down. If they do not (two voices with rests
left out), its onsets come from the columns of the other staves of the system. Else it is None (not read).
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from fractions import Fraction as F
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from . import bars as B
from . import vector as SL
from . import vector_notes as VN
from . import vector_place as VP

TITLE = re.compile(r"^#? ?(\d+[aA-Z]?)\.? ")
SLASHES, REPEATS = "’Û|", SL.REPEAT_GLYPHS["EngraverFontSet"]
MUTED = "¿"             # x heads of a muted guitar chord: not read
OTHER_HEADS = MUTED + "·"       # and diamonds


class Chord(NamedTuple):
    onset: F                # quarters from the bar start
    value: F
    voice: int              # 1, 2, ...: no two chords of a voice overlap
    notes: tuple            # written pitch: (step, octave, alter, accidental printed); drums: (step, octave, None, None);
                            # () a printed rest


def _head(g) -> str | None:
    """black | half | whole for a note head, None for another glyph."""
    if g[4] <= 10:
        return None
    if g[5].startswith("MaestroPercussion"):
        return {"X": "half", "Y": "whole", "w": "whole", "˙": "half", "œ": "black", "x": "black"}.get(g[3])
    if g[3] in VN.HEADS and g[5].startswith("Engraver"):
        return "whole" if g[3] in VN.WHOLE else "half" if g[3] in VN.HALF else "black"
    return None


@lru_cache(maxsize=4)
def titles(pdf: Path) -> dict[str, tuple[int, int]]:
    """Song id (lower case) -> first and last page (from 0) in one volume of the score."""
    import pymupdf
    out = []
    with pymupdf.open(pdf) as doc:
        for i, p in enumerate(doc):
            for b in p.get_text("dict")["blocks"]:
                for s in (s for ln in b.get("lines", []) for s in ln["spans"]):
                    m = TITLE.match(s["text"].strip() + " ")
                    if m and s["size"] >= 13.5 and s["font"].split("+")[-1].startswith("Times"):
                        out.append((m.group(1).lower(), i))
        n = len(doc)
    return {sid: (a, out[k + 1][1] - 1 if k + 1 < len(out) else n - 1) for k, (sid, a) in enumerate(out)}


def _glyphs(p) -> tuple[list, list]:
    """Music glyphs (x, baseline, width, char, size, font) and words (x, baseline, text, font, size, right)."""
    glyphs, words = [], []
    for s in SL.text_spans(p):
        font = s["font"].split("+")[-1]
        if font.startswith(("EngraverFontSet", "Maestro")) and "Times" not in font:
            glyphs += [(c["bbox"][0], c["origin"][1], c["bbox"][2] - c["bbox"][0], c["c"], s["size"], font)
                       for c in s["chars"] if c["c"].strip()]
        elif t := "".join(c["c"] for c in s["chars"]).strip():
            words.append((s["bbox"][0], s["origin"][1], t, font, s["size"], s["bbox"][2]))
    return glyphs, words


def _off(st, y: float) -> float:
    """How far y lies outside a staff."""
    return max(st[0] - y, y - st[4], 0)


def _owner(g, staves, ids, ledgers) -> int:
    """The staff a glyph belongs to: the nearest; a head between two staves goes to the one its ledger lines lead to."""
    near = sorted(ids, key=lambda k: _off(staves[k], g[1]))[:2]
    if _head(g) and _off(staves[near[0]], g[1]):
        for k in near:
            st = staves[k]
            sp, up = (st[4] - st[0]) / 4, g[1] < st[0]
            n = int(_off(st, g[1]) / sp + .3)
            want = [st[0] - q * sp if up else st[4] + q * sp for q in range(1, n + 1)]
            if n and all(any(abs(y - w) < .25 * sp and a - 2 <= g[0] + g[2] / 2 <= b + 2 for a, b, y in ledgers)
                         for w in want):
                return k
    return near[0]


def _page(p) -> dict:
    """The drawing of a page: staves, glyphs, words, stems, beams, curves."""
    hl, vl, stems, _, curves = SL._drawings(p)
    glyphs, words = _glyphs(p)
    ledgers = [(min(it[1].x, it[2].x), max(it[1].x, it[2].x), it[1].y) for d in p.get_drawings() for it in d["items"]
               if it[0] == "l" and abs(it[1].y - it[2].y) < .2 and 3 < abs(it[1].x - it[2].x) < 40]
    return {"hl": hl, "vl": vl, "staves": SL._staves(hl), "glyphs": glyphs, "words": words, "ledgers": ledgers,
            "stems": stems + [v for v in vl if v[2] - v[1] < 60],     # a piano staff printed smaller has thinner stems
            "shapes": VN._beam_shapes(p), "curves": curves}


def _near(page: dict, ids) -> dict[int, list]:
    """The glyphs of each of these staves."""
    near = defaultdict(list)
    for g in page["glyphs"]:
        if _off(page["staves"][i := _owner(g, page["staves"], ids, page["ledgers"])], g[1]) < 75:
            near[i].append(g)
    return near


def _edges(page: dict, ids) -> list[float]:
    """x of the barlines most staves of a system share, with its left and right end."""
    hl, vl, staves = page["hl"], page["vl"], [page["staves"][i] for i in ids]
    left = [min(a for a, _, y in hl if abs(y - s[0]) < .2) for s in staves]
    right = max(b for _, b, _ in hl)
    xs: list[list] = []         # [x, staves with a barline there]
    for x in sorted(x for s, a in zip(staves, left) for x in SL._barlines(vl, s[0], s[4], a, right)):
        if xs and x - xs[-1][0] <= 6:
            xs[-1][1] += 1
        else:
            xs.append([x, 1])
    return [left[0]] + [x for x, n in xs if n >= .5 * len(staves)] + [right]


def _clefs(glyphs, st) -> list:
    return sorted(g for g in glyphs if g[3] in VP.TOP_LINE and st[0] - 2 < g[1] < st[4] + 2 and g[4] > 10)


def _systems(p, labels, last: dict) -> list[dict]:
    """The systems of a page of the score: printed number, bars [(left, right)], staves [(book, staff in book, lines,
    semitones, glyphs, clefs)] and the drawing. last: {(staves of the system, staff): (book, semitones)} so far in the
    song, for a staff without a label (Ghost 18 prints none beside the Utility from bar 82 on)."""
    page = _page(p)
    hl, vl, staves, words = (page[k] for k in ("hl", "vl", "staves", "words"))
    if not staves:
        return []
    left = [min(a for a, _, y in hl if abs(y - s[0]) < .2) for s in staves]
    joins = sorted((a, b) for x, a, b in vl if abs(x - min(left)) < 1.5 and b - a > 60)    # the line at the left end
    out = []
    for ids in [[i for i, s in enumerate(staves) if a - 2 <= s[0] and s[4] <= b + 2] for a, b in joins] or [range(len(staves))]:
        if not ids:
            continue
        start, top, edges = left[ids[0]], staves[ids[0]][0], _edges(page, ids)
        near = _near(page, ids)
        number = next((int(w[2]) for w in words if "Italic" in w[3] and w[2].isdigit() and w[0] < start + 25
                       and 0 < top - w[1] < 30), None)
        mid = {i: (staves[i][0] + staves[i][4]) / 2 for i in ids}
        books, count = {}, Counter()
        for w in (w for w in words if w[5] < start + 3 and w[4] < 13 and "Italic" not in w[3]):
            for pattern, (book, semitones, *two) in labels.items():
                if re.match(pattern, w[2]):         # a label stands beside its staff, or between the two of a piano
                    for i in sorted(ids, key=lambda i: abs(mid[i] - w[1]))[:2 if two else 1]:
                        books.setdefault(i, (book, semitones))
                    break
        named = {book for book, _ in books.values()}
        for i in ids:
            if i not in books and (old := last.get((len(ids), i - ids[0]))) and old[0] not in named:
                books[i] = old
        last.update({(len(ids), i - ids[0]): book for i, book in books.items()})
        found = []
        for i in ids:
            if i in books:
                st, (book, semitones) = staves[i], books[i]
                count[book] += 1
                found.append((book, count[book], st, semitones, near[i], _clefs(near[i], st)))
        # a bar has a note, rest, slash or repeat sign on some staff: else it is the key or time before a start repeat
        # or the reminder at the end of the system
        filled = [g[0] for i in ids for g in near[i] if g[3] in VN.RESTS or g[3] in SLASHES or g[3] in REPEATS or _head(g)]
        bars, begin = [], start
        for a, b in zip(edges, edges[1:]):
            if any(a - 1 <= x < b for x in filled):
                bars.append((begin, b))
                begin = b
        letters = [(w[0], w[2]) for w in words if re.fullmatch(r"[A-Z]{1,2}", w[2]) and "Bold" in w[3] and 6 < top - w[1] < 45]
        out.append({**page, "number": number, "bars": bars, "staves": found, "letters": letters})
    return out


def _events(here, st, sy, length) -> list[tuple] | None:
    """[(x, value, voice, heads, width)] of the full-size chords and rests of a staff bar, by x."""
    sp = (st[4] - st[0]) / 4
    heads = [g for g in here if _head(g)]
    size = .9 * max(h[4] for h in heads)

    dots = [d for d in here if d[3] == "." and not any(     # staccato dots stand centred over or under a head
        abs(d[0] + d[2] / 2 - h[0] - h[2] / 2) < .3 * h[2] for h in heads)]
    dots = [d for d in dots if not any(abs(d[0] - o[0]) < .5 and abs(abs(d[1] - o[1]) - sp) < .2 * sp and
                                       abs(d[1] + o[1] - st[0] - st[4]) < .4 * sp for o in dots)]     # ":" of a repeat barline

    def dotted(g, reach: float, rise: float) -> bool:
        end = g[0] + g[2]
        return any(end - .5 <= d[0] <= end + reach * sp and abs(d[1] - g[1]) <= rise * sp for d in dots)

    groups: dict = {}
    for h in (h for h in heads if h[4] >= size):
        stem = next((s for s in groups if s[0] == "whole" and abs(s[1] - h[0]) < 1.4 * h[2]), ("whole", h[0]))
        if _head(h) != "whole":
            near = [s for s in sy["stems"] if h[0] - 1 <= s[0] <= h[0] + h[2] + 1 and s[1] - .6 * sp <= h[1] <= s[2] + .6 * sp]
            if not near:
                return None
            stem = min(near, key=lambda s: min(abs(s[0] - h[0]), abs(s[0] - h[0] - h[2])))
        groups.setdefault(stem, []).append(h)
    out = []
    for stem, hs in groups.items():
        dur, voice = F(4), 0
        if stem[0] != "whole":
            up = min(h[1] for h in hs) - stem[1] > stem[2] - max(h[1] for h in hs)
            voice, end = (1, stem[1]) if up else (2, stem[2])
            flags = max((VN.FLAGS[g[3]] for g in here if g[3] in VN.FLAGS and abs(g[0] - stem[0]) < hs[0][2]
                         and abs(g[1] - end) < 3.5 * sp), default=0)
            dur = F(2) if any(_head(h) == "half" for h in hs) else \
                F(1, 2 ** max(VN._beams_at(sy["shapes"], stem[0], end, up, sp), flags))
        if any(dotted(h, 1.8, .7) for h in hs):
            dur *= F(3, 2)
        out.append((min(h[0] for h in hs), dur, voice, hs, hs[0][2]))
    for g in (g for g in here if g[3] in VN.RESTS and g[4] >= size):
        dur = (VN.RESTS[g[3]] or length) * (F(3, 2) if dotted(g, 1.5, 1.5) else 1)
        out.append((g[0], dur, 1 if g[1] <= st[0] + 2 * sp else 2, [], g[2]))
    return sorted(out, key=lambda e: e[0])


def _triplets(evs, threes) -> list[tuple]:
    """The run of values around each printed 3 at two thirds."""
    evs = list(evs)
    for x in threes:
        best = None
        for i in range(len(evs)):
            total = F(0)
            for j in range(i, min(i + 6, len(evs))):
                total += evs[j][1]
                if j > i and total in (F(3), F(3, 2), F(3, 4)) and evs[i][0] - 4 <= x <= evs[j][0] + 8:
                    cost = abs((evs[i][0] + evs[j][0]) / 2 - x) + 3 * (j - i != 2)
                    if best is None or cost < best[0]:
                        best = cost, i, j
        for k in range(best[1], best[2] + 1) if best else ():
            evs[k] = (evs[k][0], evs[k][1] * F(2, 3), *evs[k][2:])
    return evs


def _by_values(evs, length) -> list[tuple] | None:
    """[(onset, event)] when the values fill the bar: one voice, or stems up and stems down each. A note held for the
    whole bar stands beside them; a voice without its rests takes its onsets from the other, full one."""
    held = [e for e in evs if e[1] == length]
    evs = [e for e in evs if e[1] != length]

    def run(some):
        out, at = [], F(0)
        for e in some:
            out.append((at, e))
            at += e[1]
        return out
    if all(b[0] - a[0] >= .8 * a[4] for a, b in zip(evs, evs[1:])) and sum(e[1] for e in evs) in (0, length):
        got = run(evs)
    else:
        voices = [[e for e in evs if e[2] == v] for v in (1, 2)]
        full = [v for v in voices if sum(e[1] for e in v) == length]
        if not full or sum(map(len, voices)) < len(evs):
            return None
        got = [t for v in full for t in run(v)]
        if len(full) == 1 and len(full[0]) < len(evs):
            other = next(v for v in voices if v is not full[0])
            more = _by_columns(other, {on: e[0] for on, e in got}, length)
            if more is None:
                return None
            got += more
    return sorted(got + [(F(0), e) for e in held], key=lambda t: t[1][0])


def _by_columns(evs, columns: dict, length) -> list[tuple] | None:
    """Onsets from the columns of the other staves, between them from the values in the same voice; None when they
    contradict the order on the page or overlap."""
    on = [min(((abs(x - e[0]), o) for o, x in columns.items() if abs(x - e[0]) < .75 * e[4]), default=(0, None))[1]
          for e in evs]
    for _ in range(2):
        for i, e in enumerate(evs):
            if on[i] is not None:
                continue
            before = next((k for k in range(i - 1, -1, -1) if evs[k][2] == e[2] or not evs[k][2] or not e[2]), None)
            after = next((k for k in range(i + 1, len(evs)) if evs[k][2] == e[2]), None)
            if before is not None and on[before] is not None:
                on[i] = on[before] + evs[before][1]
            elif after is not None and on[after] is not None:
                on[i] = on[after] - e[1]
    if None in on or any(o < 0 or o + e[1] > length for o, e in zip(on, evs)):
        return None
    for (a, e), (b, f) in zip(zip(on, evs), zip(on[1:], evs[1:])):
        if b < a or b == a and f[0] - e[0] > 1.6 * e[4]:
            return None
    for v in (1, 2):
        mine = [(o, e[1]) for o, e in zip(on, evs) if e[2] == v]
        if any(a + d > b for (a, d), (b, _) in zip(mine, mine[1:])):
            return None
    return list(zip(on, evs))


def _chords(placed, staff, here, key: int, curves, tail: dict | None) -> tuple[list[Chord] | None, dict | None]:
    """The chords and rests of a staff bar, and the alterations of its last chord. `tail`: those of the bar before, for a
    tied note; None: not read, then a bar that starts with a tied note is not read either."""
    _, _, st, _, _, clefs = staff
    sp, carried, alters, out, last = (st[4] - st[0]) / 4, {}, VP._key_alters(key), [], {}
    sung = sorted((t for t in placed if t[1][3]), key=lambda t: t[1][0])
    for h in sung[0][1][3] if sung and tail != {} and clefs else ():
        clef = [c for c in clefs if c[0] < h[0]]
        d = VP.TOP_LINE[clef[-1][3]] - round((h[1] - st[0]) / (sp / 2)) if clef else None
        if VN.tied(h, curves, sp):
            if tail is None:
                return None, None
            if d in tail:
                carried[d] = tail[d]
    two = any(a[0] + a[1][1] > b[0] for a, b in zip(sung, sung[1:]))
    ends: dict[int, list] = defaultdict(list)
    for on, e in sorted(placed, key=lambda t: (not t[1][3], t[0], t[1][0])):        # the notes first, then the rests
        voice = next(v for v in ((e[2] or 1) if two else 1, *range(1, 99))
                     if not any(on < b and a < on + e[1] for a, b in ends[v]))
        ends[voice].append((on, on + e[1]))
        notes = []
        for h in e[3]:
            if h[5].startswith("MaestroPercussion"):
                d = VP.TOP_LINE["&"] - round((h[1] - st[0]) / (sp / 2))
                notes.append((VN.STEPS[d % 7], d // 7, None, None))
                continue
            s = VP._spell(h, clefs, here, st[0], sp, carried, alters)
            if s is None:
                return None, None
            last[7 * s[1] + VN.STEPS.index(s[0])] = s[2]
            notes.append(s)
        out.append(Chord(on, e[1], voice, tuple(sorted(notes, key=lambda n: (n[1], VN.STEPS.index(n[0]))))))
    return sorted(out, key=lambda c: (c.onset, c.voice)), last


def _read_bar(sy: dict, l: float, r: float, length: F, key, small, tails: dict) -> dict:
    """{(book, staff): chords | [] | "slash" | None} of one bar of a system, and an int for a repeat sign over so many
    bars. key(staff, x): its key signature there; small(staff): the size a note needs to be no cue."""
    out, got, left, last, columns = {}, {}, {}, {}, defaultdict(list)
    threes = [w for w in sy["words"] if w[2] == "3" and l <= w[0] < r]
    for staff in sy["staves"]:
        book, no, st, _, glyphs, _ = staff
        here = [g for g in glyphs if l - 1 <= g[0] < r and not (_head(g) and g[4] < small(staff))]
        chars = {g[3] for g in here}
        if chars & set(SLASHES):
            out[book, no] = "slash"
        elif sign := next((REPEATS[c] for c in chars if c in REPEATS), 0):
            out[book, no] = sign
        elif not any(map(_head, here)):
            out[book, no] = [] if chars & set(VN.RESTS) and not chars & set(OTHER_HEADS) else None
        else:
            out[book, no] = None
            if chars & set(OTHER_HEADS) or (evs := _events(here, st, sy, length)) is None:
                continue
            own = [w[0] for w in threes if st[0] - 30 < w[1] < st[4] + 35]
            evs, plain = _triplets(evs, own), evs
            placed = _by_values(evs, length)
            if not placed and len(threes) > len(own):       # the 3 is printed on another staff only
                placed = _by_values(_triplets(plain, sorted({round(w[0] / 9) * 9 for w in threes})), length)
            if placed:
                got[book, no] = staff, here, placed
            else:
                left[book, no] = staff, here, evs
    for book, no in [q for q in left if q[1] == 1 and (q[0], 2) in left]:       # beams across the two staves of a piano
        both = sorted([(*e, k) for k in (1, 2) for e in left[book, k][2]], key=lambda e: e[0])
        if placed := _by_values(both, length):
            for k in (1, 2):
                staff, here, _ = left.pop((book, k))
                got[book, k] = staff, here, [(on, e[:5]) for on, e in placed if e[5] == k]
    for _, _, placed in got.values():
        for on, e in placed:
            if e[3] or e[1] < length:       # a whole-bar rest stands in the middle
                columns[on].append(e[0])
    middle = {on: sorted(v)[len(v) // 2] for on, v in columns.items()}
    for q, (staff, here, evs) in left.items():
        if middle and (placed := _by_columns(evs, middle, length)):
            got[q] = staff, here, placed
    for q, (staff, here, placed) in got.items():
        fifths = key(staff, (l + r) / 2)
        tail = tails.get(q) if tails.get((q, "key"), fifths) == fifths else {}      # no tie into a new key (1 Violin 58)
        tails[q, "key"] = fifths
        out[q], last[q] = _chords(placed, staff, here, fifths, sy["curves"], tail)
    tails.update({q: last.get(q, {} if chords == [] else None) for q, chords in out.items()})
    return out


def read_song(cfg: dict, pdfs: Path, sid: str, times: list[str], keys: list[int], pickup: bool = False) -> dict:
    """{book: {(bar, staff): chords}} of a song, and {"letters": {bar: rehearsal letter}}. bar: the output bar from 1 (a pickup bar is bar 1); times / keys: the
    workbook's time ("4/4") and concert key per output bar; chords: [Chord], [] a bar without notes, "slash" slashes,
    None not read. {} when the score lacks the song."""
    import pymupdf

    from .assemble import written_key
    pdf, pages = next(((Path(pdfs) / f"{n}.pdf", t[sid.lower()]) for n in cfg["pdfs"]
                       if sid.lower() in (t := titles(Path(pdfs) / f"{n}.pdf"))), (None, None))
    if pdf is None:
        return {}
    with pymupdf.open(pdf) as doc:
        last: dict = {}
        systems = [sy for i in range(pages[0], pages[1] + 1) for sy in _systems(doc[i], cfg["staves"], last)]
    out, tails = defaultdict(dict), {}

    def small(staff) -> float:
        return 0 if staff[0] in cfg.get("small_notes", ()) else .9 * (staff[2][4] - staff[2][0])

    def key(staff, bar) -> int:
        fifths = written_key(keys[bar - 1], staff[3])
        other = fifths - (12 if fifths > 0 else -12)        # printed in D flat, not C sharp (Ghost 2 Trumpet)
        signs = VN.key_signatures(staff[4], staff[5], (staff[2][4] - staff[2][0]) / 4, staff[2][0]) if abs(fifths) > 4 else ()
        return other if any(f == other for _, f in signs) else fifths
    at = 1 - pickup
    for k, sy in enumerate(systems):
        sy["number"] = at = sy["number"] if k and sy["number"] else at
        after = systems[k + 1]["number"] if k + 1 < len(systems) else None
        n = after - at if after else len(systems[k]["bars"])
        while len(sy["bars"]) > n > 0:      # a line that is no barline: the narrowest bar joins the next one
            q = min(range(len(sy["bars"])), key=lambda i: sy["bars"][i][1] - sy["bars"][i][0])
            a, b = sy["bars"].pop(q)
            if q < len(sy["bars"]):
                sy["bars"][q] = (a, sy["bars"][q][1])
            else:
                sy["bars"][-1] = (sy["bars"][-1][0], b)
        first, at = at + pickup, at + len(sy["bars"])
        if sy["bars"] and len(sy["bars"]) >= n:
            for x, letter in sy["letters"]:         # over the start of its bar
                out["letters"][first + min(range(len(sy["bars"])), key=lambda i: abs(sy["bars"][i][0] - x))] = letter
        for bar, (l, r) in enumerate(sy["bars"], first):
            if bar > len(times) or len(sy["bars"]) < n:         # a missed barline: nothing here is certain
                continue
            read = _read_bar(sy, l, r, F(times[bar - 1]) * 4, lambda staff, _: key(staff, bar), small, tails)
            # a tied note after an unread bar: as the key has it (the book's page checks it)
            tails.update({q: {} for q, last in tails.items() if last is None})
            for (book, no), chords in read.items():
                out[book][bar, no] = (out[book].get((bar - 1, no)) if chords == 1 else None) if isinstance(chords, int) else chords
    return dict(out)


def read_pages(plans: list, pages: list, pdf, D: int) -> dict:
    """{(plan index, group, bar, staff): chords} as `read_song`, from the pages of the part book itself."""
    import pymupdf

    from ..rasterize import FITZ_LOCK
    out, tails = {}, {}
    with FITZ_LOCK, pymupdf.open(pdf) as doc:
        for p, page in zip(doc, pages):
            mine = [(k, plan) for k, plan in enumerate(plans) if plan.system.page == page.number and plan.n]
            drawn = _page(p) if mine else {"staves": []}
            if not drawn["staves"]:
                continue
            sx, near = page.width / p.rect.width, _near(drawn, range(len(drawn["staves"])))
            sizes = {i: max((g[4] for g in near[i] if _head(g)), default=0) for i in near}
            for k, plan in mine:
                staves, ids = [], []
                for gi in plan.chosen:
                    for no, line in enumerate(plan.system.groups()[gi], 1):
                        i = next((i for i, st in enumerate(drawn["staves"]) if abs(st[0] * sx - line.top) < line.interline), None)
                        if i is not None:
                            st = drawn["staves"][i]
                            ids.append(i)
                            staves.append((gi, no, st, .8 * sizes.get(i, 0), near[i], _clefs(near[i], st)))

                def key(staff, x):
                    signs = VN.key_signatures(staff[4], staff[5], (staff[2][4] - staff[2][0]) / 4, staff[2][0])
                    return next((f for at, f in reversed(signs) if at < x), 0)
                edges = _edges(drawn, ids) if ids else []
                for i, xs in enumerate(plan.xs):
                    a, b = xs[0] / sx, xs[1] / sx       # the drawn bar that is mostly the same
                    l, r = max(zip(edges, edges[1:]), key=lambda e: min(e[1], b) - max(e[0], a), default=(0, 0))
                    if min(r, b) - max(l, a) > .6 * max(r - l, b - a, 1) and (length := B.bar_length(plan.times[i], D)):
                        read = _read_bar({**drawn, "staves": staves}, l, r, F(length, D), key, lambda staff: staff[3], tails)
                        out.update({(k, gi, i, no): None if isinstance(c, int) else c for (gi, no), c in read.items()})
    return out


@lru_cache(maxsize=2)
def _cached(cfg: str, pdfs: Path, sid: str, times: tuple, keys: tuple, pickup: bool) -> dict:
    return read_song(json.loads(cfg), pdfs, sid, list(times), list(keys), pickup)


def read_score(cfg: dict, pdfs: Path, sid: str, times: list, keys: list, pickup: bool) -> dict:
    """read_song; a song is read once for all its books."""
    return _cached(json.dumps(cfg), Path(pdfs), sid, tuple(times), tuple(int(k) for k in keys), pickup)


def _sequence(chords: list[Chord], length: F) -> list[tuple] | None:
    """(value, voice, notes) for vector_notes.rebuild: every voice from the bar start without a gap."""
    out = []
    for v in sorted({c.voice for c in chords if c.notes}):
        at = F(0)
        for c in [c for c in chords if c.voice == v] + [Chord(length, F(0), v, ())]:
            gap = c.onset - at
            while gap > 0:          # rests the score leaves out
                rest = max((q for q in VN.TYPES if q <= gap), default=None)
                if rest is None:
                    return None
                out.append((rest, v, []))
                gap -= rest
            if gap < 0 or c.onset + c.value > length:
                return None
            if c.value:
                out.append((c.value, v, list(c.notes)))
            at = c.onset + c.value
    return out


def _count(chords: list[Chord]) -> Counter:
    return Counter((c.onset, s, o, a, c.value) for c in chords for s, o, a, _ in c.notes)


def offsets(plans: list, score: dict, page: dict) -> dict[int, tuple[int, int, int]]:
    """Plan index -> (bars to move it by, its first and last bar that says so): how many bars after its place in the output
    a system stands in the score, 0 confirmed. Only up to 2 bars: a repeated pattern fits further away too."""
    out, bar0 = {}, 1
    for k, plan in enumerate(plans):
        rows, hit = [], Counter()
        groups = [gi for gi in plan.chosen if plan.system.piano_group in (None, gi)]
        for i in range(plan.n if len(groups) == 1 else 0):
            for staff in range(1, len(plan.system.groups()[groups[0]]) + 1):
                own = page.get((k, groups[0], i, staff))
                if isinstance(own, list) and any(len(x) == 4 and None not in x for c in own for x in c.notes):
                    rows.append((i, _count(own)))
                    for d in range(-2, 3):
                        theirs = score.get((bar0 + i + d, staff))
                        hit[d] += isinstance(theirs, list) and _count(theirs) == rows[-1][1]
        bar0 += plan.n
        if not rows:
            continue
        best = max(hit, key=lambda d: (hit[d], -abs(d)))
        kinds = len({frozenset(c.items()) for _, c in rows})
        if hit[best] and (best == 0 or hit[best] >= max(2, .7 * len(rows)) and hit[best] > 2 * hit[0] and kinds > 1):
            out[k] = best, rows[0][0], rows[-1][0]
        elif hit[best] and not hit[0] and len(rows) == 1 and out and out[max(out)][0] == best:
            out[k] = best, rows[0][0], rows[-1][0]      # one bar more of a moved passage
    return out


def place_notes(plans: list, score: dict, page: dict, D: int, drums: bool = False) -> tuple[set, set]:
    """Where the notes of a staff bar differ from the full score's (after align_bars: output bar j is bar j + 1), the
    book's own page decides (`read_pages`): it confirms one of the two, or its reading is taken if it fills the bar. The
    score's notes are taken where the page is not read, or says something else in most bars there (then the bars stand in
    the wrong place). Both empty: our notes are another staff's. Drum bars are only compared, by onsets; pitched notes
    where the score's drummer rests are a cue of the singers (18 Drums 50-56) and go. Returns the changed bars as
    (plan index, group, bar) and the output bars (from 1) to check by eye: nothing confirms them."""
    def clear(bar, staff, length):
        VN.rebuild(bar, staff, [(F(length, D), 1, [])], D)
        for n in (n for n in bar.notes() if int(n.findtext("staff", "1") or 1) == staff):
            n.find("rest").set("measure", "yes")
            for el in n.findall("type") + n.findall("dot"):
                n.remove(el)

    track: list[tuple] = []
    for k, plan in enumerate(plans):
        groups = [gi for gi in plan.chosen if plan.system.piano_group in (None, gi)]
        if len(groups) != 1:
            return set(), set()     # several staves beside each other: which one is the score's is open
        track += [(bar, len(plan.system.groups()[groups[0]]), t, (k, groups[0], i))
                  for i, (bar, t) in enumerate(zip(plan.chosen[groups[0]], plan.times))]
    agree: Counter = Counter()      # plan index -> bars the page and the score read alike, less the others
    for j, (_, staves, _, where) in enumerate(track):
        for staff in range(1, staves + 1):
            a, b = score.get((j + 1, staff)), page.get((*where, staff))
            if a and b and "slash" not in (a, b) and a[0].notes[:1] and len(a[0].notes[0]) == 4:
                agree[where[0]] += 1 if _count(a) == _count(b) else -1
    changed, doubt = set(), set()
    for j, (bar, staves, time, where) in enumerate(track):
        length = B.bar_length(time, D)
        for staff in range(1, staves + 1):
            chords, own = score.get((j + 1, staff), "slash"), page.get((*where, staff))
            old = VP._staff_notes(bar, staff)
            if chords == "slash" or not length or any(n.findtext("notehead") == "slash" for _, n in old):
                continue
            if drums and old and chords == [] and all(n.find("pitch") is not None for _, n in old):
                clear(bar, staff, length)
                changed.add(where)
                continue
            if any(n.find("pitch") is None for _, n in old) or any(None in x for c in chords or () for x in c.notes):
                if chords is None or {F(on, D) for on, _ in old} != {c.onset for c in chords if c.notes}:
                    doubt.add(j + 1)
                continue
            have = Counter((F(on, D), *VP._pitch(n), F(int(n.findtext("duration", "0")), D)) for on, n in old)
            if chords is not None and _count(chords) == have:
                continue
            if isinstance(own, list) and sum(agree[where[0] + d] for d in (-1, 0, 1)) > 0:
                if _count(own) == have:
                    continue
                if chords is not None and _count(own) != _count(chords):
                    if not chords or max((c.onset + c.value for c in own), default=0) == F(length, D):
                        chords = own
                    doubt.add(j + 1)
                elif chords == own == []:
                    clear(bar, staff, length)
                    changed.add(where)
                    continue
            else:
                doubt.add(j + 1)
                if chords and max(c.onset + c.value for c in chords) != F(length, D) and \
                        {k[:4] for k in have} == {k[:4] for k in _count(chords)}:
                    continue            # only a value differs, and with the score's the bar is not full (21 Utility 16)
            evs = _sequence(chords, F(length, D)) if chords and _count(chords) else None
            if evs is None or any((dur * D).denominator != 1 for dur, *_ in evs):
                doubt.add(j + 1)
                continue
            VN.rebuild(bar, staff, evs, D)
            changed.add(where)
    return changed, doubt
