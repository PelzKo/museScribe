"""Born-digital pages read from their vector drawing: slash (rhythm) notation, measure repeats, barlines.

Neither Audiveris nor homr reads slash noteheads (Ghost 20 Guitar: 76 of 608 slash rhythms right).
On a born-digital page they are music-font glyphs on the middle staff line, with stems (lines),
beams (filled shapes), flags, rests, dots and ties (filled curves) as vector drawings, so their
rhythm can be read exactly. A bar is used only if it holds slashes and no normal noteheads, and its
durations fill the bar.

shortcut: glyph codes of the EngraverFontSet font (Ghost / Finale engravings); add a font's codes
to GLYPHS when another show uses another music font.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from fractions import Fraction

GLYPHS = {   # font -> {char: (kind, quarters)}
    "EngraverFontSet": {"Û": ("slash", None), "’": ("slash", None), "|": ("hollow", None), "Ó": ("rest", Fraction(2)),
                        "∑": ("rest", Fraction(4)), "‰": ("rest", Fraction(1, 2)),
                        "Œ": ("rest", Fraction(1)), "œ": ("head", None),
                        "˙": ("head", None), "w": ("head", None),
                        "J": ("flag", None), "j": ("flag", None), ".": ("dot", None),
                        ">": ("accent", None), "-": ("tenuto", None), "≈": ("rest", Fraction(1, 4)),
                        "o": ("open", None),        # open hi-hat
                        "ﬂ": ("accent-staccato", None), "˘": ("accent-staccato", None)},  # one glyph, both marks
    "EngraverFontExtras": {"+": ("stopped", None)},      # closed hi-hat
    # drum heads: black normal / x heads take their value from the stem; ⊗ half (X), ⊗ / normal whole
    "MaestroPercussion": {"œ": ("drum", None), "x": ("drum", None), "X": ("drum", Fraction(2)), "˙": ("drum", Fraction(2)),
                          "Y": ("drum", Fraction(4)), "w": ("drum", Fraction(4))},
}


@dataclass
class Event:
    x: float
    kind: str                       # slash | rest | drum
    dur: Fraction                   # quarters
    tie_start: bool = False
    tie_stop: bool = False
    marks: list = field(default_factory=list)   # accent | staccato | tenuto
    voice: int = 1                  # drums: 1 = stems up, 2 = stems down
    pos: tuple = ()                 # drums: staff positions of the chord ("C5", "F4")
    heads: int = 0                  # read_marks: heads in the column
    ties: list = field(default_factory=list)    # read_marks: tied heads, index from the top
    # read_marks: (x of the end column, over the notes?) of each slur starting here; x None: it runs off the system end
    slurs: list = field(default_factory=list)
    slurs_in: list = field(default_factory=list)    # read_marks: over the notes?, for each slur from the system before
    hollow: bool = False            # a hollow slash: held for 2 beats (stem) or 4
    under: list = field(default_factory=list)   # read_marks: the marks drawn below the heads (`marks`: those above)
    low: bool = False               # read_marks: a drawn "8vb" line runs under it


@dataclass
class SlashBar:
    page: int                       # Page.number
    x0: float                       # bar left / right, page (image) coordinates
    x1: float
    top: float                      # staff top / bottom
    bottom: float
    events: list[Event] = field(default_factory=list)

    @property
    def length(self) -> Fraction:
        return sum((e.dur for e in self.events if e.voice == 1), Fraction(0))


def _staves(lines: list[tuple]) -> list[list[float]]:
    """Five-line staves from long horizontal lines (x0, x1, y); of more lines close together the five longest neighbours
    (a bracket over the staff, Ghost 3 Guitar 6-10)."""
    long: dict[float, float] = {}
    for x0, x1, y in lines:
        long[round(y, 1)] = long.get(round(y, 1), 0) + x1 - x0
    groups: list[list[float]] = []
    for y in sorted(long):
        if any(abs(y - o) < 1 and long[o] > long[y] for o in long):
            continue                    # a lyric line right on a staff line
        cur = groups[-1] if groups else []
        if not cur or y - cur[-1] > 1.5 * (cur[1] - cur[0] if len(cur) > 1 else 6):
            groups.append([])
        groups[-1].append(y)
    return [max((g[k:k + 5] for k in range(len(g) - 4)), key=lambda five: sum(long[y] for y in five))
            for g in groups if len(g) >= 5]


def _barlines(vlines: list[tuple], top: float, bottom: float, left: float, right: float) -> list[float]:
    """x of the barlines inside a staff: vertical lines over its full height (stems are drawn
    0.5-1 pt wide and skipped before); a double or final barline counts once."""
    sp = (bottom - top) / 4
    xs = sorted(x for x, y0, y1 in vlines if y0 <= top + 0.5 and y1 >= bottom - 0.5 and left + sp < x < right - sp)
    return [x for before, x in zip([None, *xs], xs) if before is None or x - before >= sp]    # ":|:" is three lines


def text_spans(pdf_page) -> list[dict]:
    """The text spans of a page, with their characters. The piano reduction's music font is Mac Roman read as Latin-1
    ("Ï" for "œ", "·" for a whole rest that is a diamond head in the other books): put right here for every reader."""
    spans = [sp for b in pdf_page.get_text("rawdict")["blocks"] for ln in b.get("lines", []) for sp in ln["spans"]]
    chars = [c for sp in spans if "EngraverFontSet" in sp["font"] for c in sp["chars"]]
    if any(c["c"] in "ÏÎîäúÅ" for c in chars):       # its "œŒÓ‰˙≈", in no other book
        for c in chars:
            if "\x7f" < c["c"] < "\u0100":
                c["c"] = c["c"].encode("latin-1").decode("mac_roman")
    return spans


def _glyphs(pdf_page) -> list[tuple]:
    """(x, y, w, kind, quarters) of the music-font glyphs in GLYPHS; y = the head centre / baseline."""
    glyphs = []
    spans = text_spans(pdf_page)
    full = max((sp["size"] for sp in spans if sp["font"].startswith("MaestroPercussion")), default=0)
    for span in spans:
        table = next((t for f, t in GLYPHS.items() if span["font"].startswith(f)), None)
        if table is None:
            continue
        for ch in span["chars"]:
            g = table.get(ch["c"])
            if g and not (g[0] == "drum" and span["size"] < 0.8 * full):    # cue-size drum heads
                b = ch["bbox"]
                # "’" (Ghost 4 slashes) has its baseline a space below the head: use the box centre
                y = (b[1] + b[3]) / 2 if ch["c"] in CENTRED else ch["origin"][1]
                glyphs.append((b[0], y, b[2] - b[0], *g))
    return glyphs


def _drawings(pdf_page) -> tuple[list, list, list, list, list]:
    """Staff lines, barline candidates, stems, filled shapes (beams) and filled curves (ties)."""
    hlines, vthin, stems, fills, curves = [], [], [], [], []
    for d in pdf_page.get_drawings():
        r = d["rect"]
        for it in d["items"]:
            if it[0] == "l" and d["type"] == "s":
                (a, b) = it[1], it[2]
                if abs(a.y - b.y) < 0.1 and abs(b.x - a.x) > 100:
                    hlines.append((a.x, b.x, a.y))
                elif abs(a.x - b.x) < 0.1:
                    (stems if 0.5 < (d.get("width") or 0) < 1.0 else vthin).append((a.x, min(a.y, b.y), max(a.y, b.y)))
        if d["type"] == "f" and any(it[0] == "c" for it in d["items"]):
            curves.append((r.x0, r.x1, r.y0, r.y1))
        elif d["type"] == "f":
            fills.append((r.x0, r.x1, r.y0, r.y1))
            if r.height > 4 * r.width:      # a thick barline drawn as a filled box
                vthin.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
    # Anastasia's piano reduction draws barlines as wide as stems: they end exactly on the outer staff lines
    staves = _staves(hlines) if stems else []
    bars = [v for v in stems if over_staves(v, staves)]
    return hlines, vthin + bars, [v for v in stems if v not in bars], fills, curves


def over_staves(line: tuple, staves: list) -> bool:
    """A vertical line (x, y0, y1) from the top line of a staff to the bottom line of one."""
    return any(abs(line[1] - s[0]) < 0.15 for s in staves) and any(abs(line[2] - s[4]) < 0.15 for s in staves)


def _stem_value(stem, end: float, fills, mine, w: float, sp: float) -> Fraction:
    """Value of a black head from the beams / flag at its stem's free end."""
    beams = [f for f in fills if f[0] - 0.5 <= stem[0] <= f[1] + 0.5 and end - 2.5 * sp <= f[2] <= end + sp]
    flag = any(g[3] == "flag" and abs(g[0] - stem[0]) < w and abs(g[1] - end) < 3 * sp for g in mine)
    return Fraction(1, 2 ** max(len(beams), 1 if flag else 0))


def read_page(pdf_page, page) -> list[SlashBar]:
    """Slash bars of one vector page, in the coordinates of `page` (layout.Page)."""
    sx = page.width / pdf_page.rect.width if pdf_page.rect.width else 1.0
    glyphs = _glyphs(pdf_page)
    if not any(k in ("slash", "hollow") for *_, k, _ in glyphs):
        return []
    hlines, vthin, stems, fills, curves = _drawings(pdf_page)
    out = []
    for st in _staves(hlines):
        top, mid, bottom = st[0], st[2], st[4]
        sp = (bottom - top) / 4
        left = min(x0 for x0, _, y in hlines if abs(y - top) < 0.2)
        right = max(x1 for _, x1, y in hlines if abs(y - top) < 0.2)
        edges = [left] + _barlines(vthin, top, bottom, left, right) + [right]
        mine = [g for g in glyphs if top - 3 * sp <= g[1] <= bottom + 4 * sp]
        # the baseline of a hollow slash is a space below the middle line
        heads = sorted((g for g in mine if g[3] in ("slash", "hollow")
                        and abs(g[1] - mid - (sp if g[3] == "hollow" else 0)) < sp / 2), key=lambda g: g[0])
        events_by_x = {}
        for x, y, w, kind, dur in heads:
            stem = next((s for s in stems if x - 1 <= s[0] <= x + w + 1 and s[1] < mid + sp and s[2] > mid), None)
            if kind == "hollow":
                dur = Fraction(2 if stem else 4)
            elif dur is None:
                dur = Fraction(1)
                if stem:
                    dur = _stem_value(stem, stem[2] if stem[2] > mid + sp else stem[1], fills, mine, w, sp)
            events_by_x[x] = Event(x, "slash", dur, hollow=kind == "hollow")
        for x, y, w, kind, dur in mine:
            if kind == "rest" and abs(y - mid) < 1.5 * sp:
                events_by_x[x] = Event(x, "rest", dur)
        evs = sorted(events_by_x.values(), key=lambda e: e.x)
        for e in evs:   # articulations right above / below a slash (a dot there is a staccato)
            if e.kind == "slash":
                for g in mine:
                    if g[3] in ("accent", "tenuto", "dot") and abs(g[0] - e.x) < sp and sp < abs(g[1] - mid) < 4 * sp:
                        e.marks.append("staccato" if g[3] == "dot" else g[3])
        for e in evs:   # augmentation dot: right of the head / rest, in the space above the middle line; not the ":" of ":|"
            if any(g[3] == "dot" and e.x + 3 <= g[0] <= e.x + 0.9 * 4 * sp and abs(g[1] - (mid - sp / 2)) < sp / 2
                   and not any(o[3] == "dot" and abs(o[0] - g[0]) < 0.5 and abs(o[1] - g[1] - sp) < 0.2 * sp for o in mine)
                   for g in mine):
                e.dur *= Fraction(3, 2)
        slash_evs = [e for e in evs if e.kind == "slash"]
        for x0, x1, y0, y1 in curves:   # ties: a curve from one slash to the next
            if not (mid - 3 * sp <= y0 <= mid + 3 * sp):
                continue
            a = next((e for e in slash_evs if abs(e.x - x0) < 2 * sp), None)
            b = next((e for e in slash_evs if e.x > (a.x if a else x0) and abs(e.x - x1) < 2 * sp), None)
            if a and (b or a is slash_evs[-1] and x1 > right - 2 * sp):      # or over the end of the line
                a.tie_start = True
            if b and (a or b is slash_evs[0]):
                b.tie_stop = True
        normal = [g for g in mine if g[3] == "head"]
        for l, r in zip(edges, edges[1:]):
            bar_evs = [e for e in evs if l <= e.x < r]
            if not any(e.kind == "slash" for e in bar_evs) or any(l <= g[0] < r for g in normal):
                continue
            out.append(SlashBar(page.number, l * sx, r * sx, top * sx, bottom * sx,
                                [Event(e.x * sx, e.kind, e.dur, e.tie_start, e.tie_stop, e.marks,
                                       hollow=e.hollow) for e in bar_evs]))
    return out


STEPS = "CDEFGAB"


def read_drum_page(pdf_page, page) -> list[SlashBar]:
    """Drum-kit bars of one vector page: heads by staff position, stems up = voice 1, down = voice 2,
    values from beams / flags / dots, rests by height. A bar is kept only if every head has a value and
    voice 2 (if any) is as long as voice 1."""
    sx = page.width / pdf_page.rect.width if pdf_page.rect.width else 1.0
    glyphs = _glyphs(pdf_page)
    if not any(k == "drum" for *_, k, _ in glyphs):
        return []
    hlines, vthin, stems, fills, curves = _drawings(pdf_page)
    out = []
    for st in _staves(hlines):
        top, mid, bottom = st[0], st[2], st[4]
        sp = (bottom - top) / 4
        left = min(x0 for x0, _, y in hlines if abs(y - top) < 0.2)
        right = max(x1 for _, x1, y in hlines if abs(y - top) < 0.2)
        edges = [left] + _barlines(vthin, top, bottom, left, right) + [right]
        # marks sit beyond the stem end (Ghost 5: accent + staccato 6 spaces below the staff)
        mine = [g for g in glyphs if top - 4 * sp <= g[1] <= bottom + 4 * sp
                or (g[3] in ("accent", "tenuto", "accent-staccato") and top - 7 * sp <= g[1] <= bottom + 7 * sp)
                or (g[3] in ("stopped", "open") and top - 7 * sp <= g[1] <= top)]
        chords: dict = {}           # stem (or the head itself) -> [heads]
        for g in mine:
            if g[3] != "drum":
                continue
            x, y, w = g[:3]
            stem = next((s for s in stems if x - 1 <= s[0] <= x + w + 1 and s[1] - sp / 2 <= y <= s[2] + sp / 2), None)
            chords.setdefault(stem or g, []).append(g)
        evs = []
        for stem, heads in chords.items():
            x, w = min(h[0] for h in heads), heads[0][2]
            up = stem is None or len(stem) == 5 or abs(stem[2] - heads[0][1]) < abs(stem[1] - heads[0][1])
            dur = heads[0][4]
            if dur is None and len(stem) == 3:
                dur = _stem_value(stem, stem[1] if up else stem[2], fills, mine, w, sp)
            # E4 = bottom line, one step per half space
            steps = [30 + round((bottom - h[1]) / (sp / 2)) for h in heads]
            ev = Event(x, "drum", dur, voice=1 if up else 2,
                       pos=tuple(dict.fromkeys(f"{STEPS[n % 7]}{n // 7}" for n in sorted(steps))))
            if dur is not None and any(g[3] == "dot" and h[0] + w <= g[0] <= h[0] + w + 2 * sp
                                       and abs(g[1] - h[1]) <= 0.6 * sp for h in heads for g in mine):
                ev.dur *= Fraction(3, 2)
            evs.append(ev)
        for x, y, w, kind, dur in mine:
            if kind == "rest" and abs(y - mid) < 4 * sp:
                rest = Event(x, "rest", dur, voice=2 if y > mid else 1)
                if any(g[3] == "dot" and x + w <= g[0] <= x + w + 2 * sp and abs(g[1] - y) <= sp for g in mine):
                    rest.dur *= Fraction(3, 2)
                evs.append(rest)
            elif kind in ("accent", "tenuto", "accent-staccato", "stopped", "open"):
                near = [e for e in evs if e.kind == "drum" and abs(e.x - x) < sp and (e.voice == 1) == (y < mid)]
                if near:
                    near[0].marks.extend(kind.split("-"))
        notes = sorted((e for e in evs if e.kind == "drum"), key=lambda e: e.x)
        for x0, x1, y0, y1 in curves:   # ties: a curve from one head to the next of its voice (above = 1)
            if not (top - 3 * sp <= y0 <= bottom + 3 * sp):
                continue
            v = 1 if y0 < mid else 2
            a = next((e for e in notes if e.voice == v and abs(e.x - x0) < 2 * sp), None)
            b = a and next((e for e in notes if e.voice == v and e.x > a.x), None)
            if b and abs(b.x - x1) < 2 * sp:
                a.tie_start, b.tie_stop = True, True
            elif a and not b and x1 > right - 2 * sp:       # over the end of the line, the second half before its first note
                a.tie_start = True
            elif not a and (first := next((e for e in notes if e.voice == v), None)) and x0 < first.x and abs(first.x - x1) < 2 * sp:
                first.tie_stop = True
        for l, r in zip(edges, edges[1:]):
            bar = sorted((e for e in evs if l <= e.x < r), key=lambda e: (e.voice, e.x))
            if not any(e.kind == "drum" for e in bar) or any(e.dur is None for e in bar):
                continue
            if len({e.voice for e in bar if e.kind == "drum"}) == 1:      # one voice: rests and all
                for e in bar:
                    e.voice = 1
            lens = {v: sum(e.dur for e in bar if e.voice == v) for v in {e.voice for e in bar}}
            if len(set(lens.values())) != 1:
                continue
            out.append(SlashBar(page.number, l * sx, r * sx, top * sx, bottom * sx,
                                [Event(e.x * sx, e.kind, e.dur, e.tie_start, e.tie_stop, e.marks, e.voice, e.pos)
                                 for e in bar]))
    return out


FONTS = ("EngraverFontSet", "Petrucci")     # both with Finale's glyph codes (Ghost; Anastasia's piano reduction)
HEADS = set("œw˙¿")               # their note heads
HEAD_SHAPES = {"¿": "x", "·": "diamond", "|": "diamond", "O": "diamond"}
# "˘" / "ﬂ": accent + staccato above / below in one glyph
MARKS = {">": ["accent"], "^": ["strong-accent"], "˘": ["accent", "staccato"], "ﬂ": ["accent", "staccato"],
         ".": ["staccato"], "-": ["tenuto"], "≤": ["up-bow"], "≥": ["down-bow"], "¨": ["strong-accent", "staccato"],
         "Æ": ["staccatissimo"], "'": ["staccatissimo"]}       # wedges above / below


def read_marks(pdf_page, page) -> list[SlashBar]:
    """Articulations of the notes of one vector page: per staff and bar one Event per onset (heads
    at the same x), its `marks` from the glyphs centred on it. A "." beside a head is an augmentation
    dot, a "-" on the staff side of a head outside the staff a ledger line; cue-size heads are skipped."""
    sx = page.width / pdf_page.rect.width if pdf_page.rect.width else 1.0
    spans = [sp for sp in text_spans(pdf_page)
             if sp["font"].split("+")[-1] in FONTS]
    heads, marks, others, lows = [], [], [], []
    dashed = [d["rect"] for d in pdf_page.get_drawings() if d.get("dashes") not in (None, "", "[] 0")] \
        if any(ch["c"] == "◊" for sp in spans for ch in sp["chars"]) else []
    for sp in spans:
        for ch in sp["chars"]:
            g = (ch["bbox"][0], ch["origin"][1], ch["bbox"][2] - ch["bbox"][0], ch["c"])
            if ch["c"] in "Û’|·":
                others.append(g)
            elif ch["c"] == "◊":            # "8vb": to the end of its dashed line, or for this chord
                lows.append((g[0], max((r.x1 for r in dashed if abs(r.y0 - g[1]) < 6 and 0 < r.x0 - g[0] < 25),
                                       default=g[0] + 2 * g[2]), g[1]))
            if ch["c"] in HEADS:
                heads.append((*g, sp["size"]))
            elif ch["c"] in MARKS:
                marks.append(g)
    if not heads:
        return []
    hlines, vthin, stems, _, curves = _drawings(pdf_page)
    staves = _staves(hlines)
    if not staves:
        return []

    def staff_of(y):
        return min(staves, key=lambda s: max(s[0] - y, y - s[4], 0))
    # cue heads are smaller than the others of their staff; a piano staff can be printed small as a whole
    full = {st[0]: max((h[4] for h in heads if staff_of(h[1]) is st), default=0) for st in staves}
    every = {st[0]: [[h] for h in heads + others if staff_of(h[1]) is st] for st in staves}      # cue heads, slashes too
    heads = [h[:4] for h in heads if h[4] >= 0.8 * full[staff_of(h[1])[0]]]
    out, columns = [], {st[0]: [] for st in staves}     # staff top -> heads of one onset (a second sits beside the chord)
    for h in sorted(heads, key=lambda h: h[0]):
        groups = columns[staff_of(h[1])[0]]
        if groups and h[0] - groups[-1][0][0] <= 1.01 * h[2]:         # a second in a chord: .7-1.0 on all pages, else > 1.02
            groups[-1].append(h)
        else:
            groups.append([h])
    owned = _own_curves(curves, every, staves)

    stem = {h: [s for s in stems if min(abs(s[0] - h[0]), abs(s[0] - h[0] - h[2])) < .6 and s[1] - 1.5 <= h[1] <= s[2] + 1.5]
            for h in heads}

    def at(h, x, w):        # a mark is centred on the head or the stem, or starts with the head (a 2 heads wide "ﬂ")
        mid = x + w / 2
        return min(abs(h[0] + h[2] / 2 - mid), abs(h[0] - x)) <= .4 * h[2] or any(abs(s[0] - mid) < .15 * h[2] for s in stem[h])

    def away(h, y):         # from a mark to the head or the end of its stem
        return min(abs(y - e) for e in [h[1], *(e for _, *ends in stem[h] for e in ends)])
    for st in staves:
        top, bottom = st[0], st[4]
        sp = (bottom - top) / 4
        left = min(x0 for x0, _, y in hlines if abs(y - top) < 0.2)
        right = max(x1 for _, x1, y in hlines if abs(y - top) < 0.2)
        edges = [left] + _barlines(vthin, top, bottom, left, right) + [right]
        groups = columns[top]
        evs = [Event(g[0][0], "head", Fraction(0), heads=len(g)) for g in groups]
        for a, b, y in lows:
            if st is max((s for s in staves if s[4] - sp < y), key=lambda s: s[0], default=None):
                for e in evs:
                    e.low |= a - 2 * sp <= e.x <= b
        tied = list(_ties(owned[top], groups, st, right))
        for k, h, _ in tied:
            evs[k].ties.append(sorted(groups[k], key=lambda g: g[1]).index(h))
        for k, m, over in _slurs([c for c in owned[top] if not any(c is t for *_, t in tied)], groups, st, left, right):
            if k is None:
                evs[m].slurs_in.append(over)
            else:
                evs[k].slurs.append((None if m is None else groups[m][0][0] * sx, over))
        for x, y, w, c in marks:
            near = min((h for h in heads if at(h, x, w)), key=lambda h: (away(h, y), abs(h[1] - y)), default=None)
            k = next((k for k, g in enumerate(groups) if near in g), None)
            # with two voices a mark sits beyond the stem end; a bowing above everything else
            if k is None or not 0.6 * sp <= abs(near[1] - y) <= (9 if c in "≤≥" else 7.5) * sp:
                continue
            if c == "-" and (near[1] < y < top - 0.2 * sp or bottom + 0.2 * sp < y < near[1]):
                continue        # a ledger line between the head and the staff
            side = evs[k].marks if y < near[1] else evs[k].under
            side.extend(m for m in MARKS[c] if m not in side)
        for l, r in zip(edges, edges[1:]):
            bar = [e for e in evs if l <= e.x < r]
            if bar:
                out.append(SlashBar(page.number, l * sx, r * sx, top * sx, bottom * sx,
                                    [Event(e.x * sx, e.kind, e.dur, marks=e.marks, under=e.under, heads=e.heads, ties=e.ties,
                                           slurs=e.slurs, slurs_in=e.slurs_in, low=e.low)
                                     for e in bar]))
    return out


# D1: dynamics glyphs of the exact font EngraverFontSet (fonts starting with "Maestro" also hold an "s" of
# text); neighbouring glyphs of one word form one token ("f" + "p" = fp)
DYN_GLYPHS = {"p": "p", "P": "mp", "F": "mf", "f": "f", "ƒ": "ff", "π": "pp", "z": "z", "s": "s", "∏": "ppp", "ß": "sfz", "Í": "fp"}
DYN_TOKENS = {"p", "pp", "ppp", "mp", "mf", "f", "ff", "fff", "fp", "sf", "sfz", "fz", "sfp"}


def read_dynamics_page(pdf_page, page, small: bool = False) -> list[tuple[float, float, str]]:
    """(x centre, y centre, token) in page pixels of the full-size (small: cue-size) dynamics of one vector page."""
    sx = page.width / pdf_page.rect.width if pdf_page.rect.width else 1.0
    spans = [sp for sp in text_spans(pdf_page)
             if sp["font"].split("+")[-1] in FONTS]
    full = max((sp["size"] for sp in spans), default=0)
    out = []
    for sp in spans:
        if (sp["size"] < 0.8 * full) != small:
            continue
        run: list = []
        for ch in [c for c in sp["chars"] if c["c"] != " "] + [None]:       # "s" " " "Í" = sfp
            if ch is not None and ch["c"] in DYN_GLYPHS and (not run or ch["bbox"][0] - run[-1]["bbox"][2] < 0.3 * sp["size"]):
                run.append(ch)
                continue
            tok = "".join(DYN_GLYPHS[c["c"]] for c in run)
            if tok in DYN_TOKENS:
                x0, x1 = run[0]["bbox"][0], run[-1]["bbox"][2]
                y0, y1 = min(c["bbox"][1] for c in run), max(c["bbox"][3] for c in run)
                out.append(((x0 + x1) / 2 * sx, (y0 + y1) / 2 * sx, tok))
            run = [ch] if ch is not None and ch["c"] in DYN_GLYPHS else []
    return out


def read_dynamics(pdf, pages: list, small: bool = False) -> dict[int, list[tuple[float, float, str]]]:
    """D1: {page number: dynamics} of the vector pages of `pdf` (pages[i] is PDF page i)."""
    import pymupdf as fitz

    from ..pdfkind import classify_page
    from ..rasterize import FITZ_LOCK
    with FITZ_LOCK, fitz.open(pdf) as doc:
        return {pages[i].number: read_dynamics_page(p, pages[i], small) for i, p in enumerate(doc)
                if i < len(pages) and p.get_fonts() and classify_page(p, i + 1).kind == "vector"
                and any(f[3].split("+")[-1] in FONTS for f in p.get_fonts())}


def read_hairpins_page(pdf_page, page) -> list[tuple[float, float, float, float, str]]:
    """(x0, x1, y0, y1, CRESCENDO | DIMINUENDO) in page pixels of the hairpins of one vector page: a
    stroked drawing of two slanted lines that meet at the tip (tip right = diminuendo)."""
    sx = page.width / pdf_page.rect.width if pdf_page.rect.width else 1.0
    out = []
    for d in pdf_page.get_drawings():
        ls = [it for it in d["items"] if it[0] == "l"] if d["type"] == "s" else []
        if len(ls) != 2:
            continue
        (a0, a1), (b0, b1) = (ls[0][1], ls[0][2]), (ls[1][1], ls[1][2])
        tip = next((p for p in (a0, a1) if any(abs(p.x - q.x) < 0.5 and abs(p.y - q.y) < 0.5 for q in (b0, b1))), None)
        if tip is None:
            continue
        ends = [p for p in (a0, a1, b0, b1) if abs(p.x - tip.x) >= 0.5 or abs(p.y - tip.y) >= 0.5]
        if len(ends) != 2 or abs(ends[0].x - ends[1].x) > 1 or abs(ends[0].x - tip.x) < 5 \
                or not 1 < abs(ends[0].y - ends[1].y) < 0.25 * abs(ends[0].x - tip.x) + 12:
            continue
        x0, x1 = sorted((tip.x, ends[0].x))
        y0, y1 = min(e.y for e in ends), max(e.y for e in ends)
        out.append((x0 * sx, x1 * sx, y0 * sx, y1 * sx, "DIMINUENDO" if tip.x > ends[0].x else "CRESCENDO"))
    return out


def read_hairpins(pdf, pages: list) -> dict[int, list]:
    """D1: {page number: hairpins} of the vector pages of `pdf` (pages[i] is PDF page i)."""
    import pymupdf as fitz

    from ..pdfkind import classify_page
    from ..rasterize import FITZ_LOCK
    with FITZ_LOCK, fitz.open(pdf) as doc:
        return {pages[i].number: read_hairpins_page(p, pages[i]) for i, p in enumerate(doc)
                if i < len(pages) and p.get_fonts() and classify_page(p, i + 1).kind == "vector"}


def _over(curve, group: list) -> bool:
    return curve[2] + curve[3] < 2 * sum(g[1] for g in group) / len(group)


def _outer(curve, group: list) -> tuple:
    """The chord's head a curve goes to: the highest under it, the lowest over it."""
    return (min if _over(curve, group) else max)(group, key=lambda g: g[1])


def _is_tie(curve, a: list, b: list) -> bool:
    """A curve between two neighbour columns with equal outer heads: a slur goes from the middle of a head to the middle
    of the other, a tie from behind the first to the near edge of the second (measured on all Ghost books)."""
    p, q = _outer(curve, a), _outer(curve, b)
    return abs(p[1] - q[1]) < .3 and not (curve[0] < p[0] + .58 * p[2] and curve[1] > q[0] + .42 * q[2])


def _own_curves(curves, groups: dict[float, list], staves: list) -> dict[float, list]:
    """Staff top -> its curves. Between two staves a curve belongs to the one whose heads its ends touch."""
    out: dict[float, list] = {st[0]: [] for st in staves}
    for c in curves:
        def far(st) -> tuple:
            sp = (st[4] - st[0]) / 4
            ends = [min((min(abs(h[1] - c[2]), abs(h[1] - c[3])) / sp for g in groups[st[0]] for h in g
                         if h[0] - 1.2 * sp <= x <= h[0] + h[2] + 1.2 * sp), default=9) for x in c[:2]]
            return min(ends[0], 9) + min(ends[1], 9), max(st[0] - c[3], c[2] - st[4], 0)
        near = [st for st in staves if max(st[0] - c[3], c[2] - st[4], 0) <= 2 * (st[4] - st[0])]
        if near:
            out[min(near, key=far)[0]].append(c)
    return out


def _slurs(curves, groups: list[list], st, left: float, right: float):
    """(start column, end column, over the notes?) of the slurs of one staff; None: the slur comes from the system
    before / goes on in the next one. A tie over the break starts behind the middle of the line's last head and ends
    before the middle of the first; a slur touches the middle or the stem."""
    sp = (st[4] - st[0]) / 4
    for c in curves:
        x0, x1, y0, y1 = c
        if x1 - x0 <= 1.5 * sp:
            continue

        def column(x):
            near = [(max(g[0][0] - x, x - g[-1][0] - g[-1][2], 0), k) for k, g in enumerate(groups)]
            d, k = min(near, default=(9 * sp, None))
            return k if d <= 1.2 * sp else None
        k, m = column(x0), column(x1)
        if m is not None and x1 > max(right - .6 * sp, groups[m][-1][0] + 1.3 * groups[m][-1][2]) \
                and min(abs(y - h[1]) for y in (y0, y1) for h in groups[m]) > 2.5 * sp:
            m = None                # it runs off the line high over the last note
        if m is None and x1 >= right - 2.5 * sp and k is not None:
            h = _outer(c, groups[k])
            if k < len(groups) - 1 or not .65 < (x0 - h[0]) / h[2] < 1.05:
                yield k, None, _over(c, groups[k])
        elif k is None and m is not None and x0 < groups[0][0][0] and x0 > left:
            h = _outer(c, groups[m])
            if m or x1 > h[0] + .4 * h[2]:
                yield None, m, _over(c, groups[m])
        elif k is not None and m is not None and k < m:
            if m > k + 1 or not _is_tie(c, groups[k], groups[m]):
                yield k, m, _over(c, groups[k])


def _ties(curves, groups: list[list], st, right: float):
    """(column, head, curve) of the tie curves of one staff: a flat curve from a head to the head at the
    same height in the next column, or off the system end from the last column (#39). A tall one joins the outer heads."""
    sp = (st[4] - st[0]) / 4
    for curve in curves:
        x0, x1, y0, y1 = curve
        yc = (y0 + y1) / 2
        tall = y1 - y0 > 2 * sp
        if y1 - y0 > 4 * sp:
            continue
        if x1 >= right - 2 * sp and y1 - y0 <= 2.5 * sp:
            # over the break: it starts behind the middle of a head, close to it; the notes of another voice may
            # follow (13 PianoReduction 136), a slur starts at the middle or farther off
            own = [(abs(h[1] - (y1 if yc < h[1] else y0)), k, h) for k, g in enumerate(groups) for h in g
                   if .6 < (x0 - h[0]) / h[2] < 1.6 and abs(h[1] - (y1 if yc < h[1] else y0)) < sp]
            if own:
                _, k, h = min(own)
                yield k, h, curve
                continue
        k = max((k for k, g in enumerate(groups) if g[0][0] + g[0][2] <= x0 + sp), default=None)
        if k is None or abs(groups[k][0][0] + groups[k][0][2] - x0) > 2 * sp:
            continue
        near = [h for h in groups[k] if abs(h[1] - yc) <= 1.5 * sp]
        if k + 1 < len(groups) and abs(groups[k + 1][0][0] - x1) <= 2 * sp:
            if tall or not near:
                near = [h for h in [_outer(curve, groups[k])] if _is_tie(curve, groups[k], groups[k + 1])
                        and min(abs(h[1] - y0), abs(h[1] - y1)) <= 1.5 * sp]
            near = [h for h in near if any(abs(h[1] - g[1]) < 0.3 for g in groups[k + 1])]
        elif tall or not (k == len(groups) - 1 and x1 >= right - 2 * sp):
            continue
        if near:
            yield k, min(near, key=lambda h: abs(h[1] - yc)), curve


def read(pdf, pages: list, drums: bool = False, marks: bool = False) -> list[SlashBar]:
    """Slash bars (drum-kit bars) of the vector pages of `pdf` (pages[i] is PDF page i)."""
    import pymupdf as fitz

    from ..pdfkind import classify_page
    from ..rasterize import FITZ_LOCK
    with FITZ_LOCK, fitz.open(pdf) as doc:
        return [b for i, p in enumerate(doc) if i < len(pages) and p.get_fonts()
                and classify_page(p, i + 1).kind == "vector"
                for b in (read_marks if marks else read_drum_page if drums else read_page)(p, pages[i])]


CENTRED = {"’"}

REPEAT_GLYPHS = {"EngraverFontSet": {"‘": 1, "«": 2}}   # one-bar repeat (%), two-bar repeat


@dataclass
class Repeat:
    page: int
    x: float            # glyph centre (a two-bar repeat sits on the barline between its bars)
    top: float          # staff top
    bars: int
    index: int = -1     # bar of the sign within the system (by the printed barlines), its first bar
    count: int = 0      # bars of the system
    number: int = 0     # printed bar number of that bar (0: unknown)


def read_repeats(pdf_page, page) -> list[Repeat]:
    """Measure-repeat signs on the middle of a staff, in the coordinates of `page`."""
    sx = page.width / pdf_page.rect.width if pdf_page.rect.width else 1.0
    signs, numbers = [], []
    for span in text_spans(pdf_page):
        text = "".join(ch["c"] for ch in span["chars"]).strip()
        if text.isdecimal() and span["chars"]:
            numbers.append((span["bbox"][0], span["bbox"][3], int(text)))
        table = next((t for f, t in REPEAT_GLYPHS.items() if span["font"].startswith(f)), {})
        for ch in span["chars"]:
            if ch["c"] in table:
                b = ch["bbox"]
                signs.append(((b[0] + b[2]) / 2, ch["origin"][1], table[ch["c"]]))
    if not signs:
        return []
    hlines, vthin = [], []
    for d in pdf_page.get_drawings():
        for it in d["items"]:
            if it[0] == "l" and d["type"] == "s":
                a, b = it[1], it[2]
                if abs(a.y - b.y) < 0.1 and abs(b.x - a.x) > 100:
                    hlines.append((a.x, b.x, a.y))
                elif abs(a.x - b.x) < 0.1 and not 0.5 < (d.get("width") or 0) < 1.0:
                    vthin.append((a.x, min(a.y, b.y), max(a.y, b.y)))
        r = d["rect"]
        if d["type"] == "f" and r.height > 4 * r.width:
            vthin.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
    out = []
    for st in _staves(hlines):
        sp = (st[4] - st[0]) / 4
        left = min(x0 for x0, _, y in hlines if abs(y - st[0]) < 0.2)
        right = max(x1 for _, x1, y in hlines if abs(y - st[0]) < 0.2)
        inner = _barlines(vthin, st[0], st[4], left, right)
        # the system's first bar number, printed above the staff start
        start = next((v for x, y, v in numbers if x < left + 3 * sp and st[0] - 4 * sp < y <= st[0] + sp), 0)
        for x, y, n in signs:
            if abs(y - st[2]) < 1.5 * sp:
                first = x - (2 * sp if n == 2 else 0)      # a two-bar sign sits on the barline
                index = sum(1 for b in inner if b < first)
                out.append(Repeat(page.number, x * sx, st[0] * sx, n, index, len(inner) + 1,
                                  start + index if start else 0))
    return out


def read_all_repeats(pdf, pages: list) -> list[Repeat]:
    import pymupdf as fitz

    from ..pdfkind import classify_page
    from ..rasterize import FITZ_LOCK
    with FITZ_LOCK, fitz.open(pdf) as doc:
        return [r for i, p in enumerate(doc) if i < len(pages) and p.get_fonts()
                and classify_page(p, i + 1).kind == "vector" for r in read_repeats(p, pages[i])]


def read_lines(pdf, pages: list, pattern, left: bool = False) -> list[tuple[int, float, float, str]]:
    """(page number, centre x (left: left x), top y, text) of every text-layer line of the vector
    pages that matches `pattern` as a whole, in page coordinates (small labels like "Play" that
    Audiveris misses)."""
    import pymupdf as fitz

    from ..pdfkind import classify_page
    from ..rasterize import FITZ_LOCK
    out = []
    with FITZ_LOCK, fitz.open(pdf) as doc:
        for i, p in enumerate(doc):
            if i >= len(pages) or not p.get_fonts() or classify_page(p, i + 1).kind != "vector":
                continue
            sx = pages[i].width / p.rect.width if p.rect.width else 1.0
            for block in p.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    text = "".join(sp["text"] for sp in line["spans"]).strip()
                    if pattern.match(text):
                        x0, y0, x1, _ = line["bbox"]
                        out.append((pages[i].number, (x0 if left else (x0 + x1) / 2) * sx, y0 * sx, text))
    return out


def _time_sigs(chars: list[tuple[float, float, float, str]], st: list[float]) -> list[tuple[float, tuple[str, str]]]:
    """(x, (beats, beat-type)) of the time signatures printed on staff `st`: music-font digits
    with their baseline (Finale fonts: the glyph centre) on the second line (beats) over digits on the fourth line, same x;
    C and cut C on the middle line."""
    sp = (st[4] - st[0]) / 4

    def row(y: float) -> list[tuple[float, float, str]]:
        cs = sorted((x, x + w, c) for x, base, w, c in chars if abs(base - y) < sp / 2)
        out: list[tuple[float, float, str]] = []
        for x0, x1, c in cs:        # "12": adjacent digits are one number
            if out and x0 - out[-1][1] < sp / 2:
                out[-1] = (out[-1][0], x1, out[-1][2] + c)
            else:
                out.append((x0, x1, c))
        return out
    def digits(text: str, by: int) -> str:
        return "".join(str((int(c) + by) % 10) for c in text)
    dens = [d for d in row(st[3]) if d[2].isdigit()]
    out = [(x, {"c": ("4", "4"), "C": ("2", "2")}[c]) for x, _, c in row(st[2]) if c in ("c", "C")]
    for x0, x1, num in row(st[1]):
        for d0, d1, den in dens:
            if num.isdigit() and abs((x0 + x1) - (d0 + d1)) / 2 < sp:
                by = den not in ("2", "4", "8", "16")       # a font with its codes off by one: "01/7" is 12/8 (Ghost 7)
                out.append((x0, (digits(num, by), digits(den, by))))
    return sorted(out)


def _digits(pdf_page) -> list[tuple[float, float, float, str]]:
    """Full-size music-font digits (x, baseline, width, char): time signatures (C and cut C too) and multi-rest counts."""
    spans = [sp for sp in text_spans(pdf_page)
             if sp["font"].split("+")[-1].startswith(("Maestro", "EngraverFontSet"))
             and "Times" not in sp["font"] and "Percussion" not in sp["font"]]
    big = max((sp["size"] for sp in spans), default=0)
    return [(c["bbox"][0], c["origin"][1], c["bbox"][2] - c["bbox"][0], c["c"]) for sp in spans
            if sp["size"] > 0.9 * big for c in sp["chars"] if c["c"].isdigit() or c["c"] in "cC"]


SIGNATURE = set("&?VBãb#n0123456789cC")       # clefs, accidentals, time signatures of the music fonts


def _only_signature(chars: list[tuple[float, float, str]], st: list[float], a: float, b: float) -> bool:
    """Nothing but a clef, key or time stands between two barlines, and no more room than they need."""
    sp = (st[4] - st[0]) / 4
    here = [c for x, y, c in chars if a - 1 <= x < b and st[0] - 1.5 * sp < y < st[4] + 1.5 * sp]
    if any(c.isdigit() and a <= x < b and st[0] - 3 * sp < y <= st[0] + sp / 2 for x, y, c in chars):
        return False            # the count over a multi-bar rest
    return bool(here) and set(here) <= SIGNATURE and b - a < (8 + 2 * sum(c not in "&?VBã" for c in here)) * sp


def read_systems(pdf_page, page) -> list[tuple[float, list[tuple[float, float]], list]]:
    """(staff top, [(left, right) of every printed bar], [(x, time signature)]) of each staff, in the
    coordinates of `page`: the exact bar count, bar x ranges and printed times of a born-digital page."""
    sx = page.width / pdf_page.rect.width if pdf_page.rect.width else 1.0
    hlines, vlines = [], []
    for d in pdf_page.get_drawings():
        r = d["rect"]
        for it in d["items"]:
            if it[0] == "l" and d["type"] == "s":
                a, b = it[1], it[2]
                if abs(a.y - b.y) < 0.1 and abs(b.x - a.x) > 100:
                    hlines.append((a.x, b.x, a.y))
                elif abs(a.x - b.x) < 0.1 and not 0.5 < (d.get("width") or 0) < 1.0:
                    vlines.append((a.x, min(a.y, b.y), max(a.y, b.y)))
        if d["type"] == "f" and r.height > 4 * r.width:
            vlines.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
    chars = _digits(pdf_page)
    music = [(c["origin"][0], c["origin"][1], c["c"]) for s in text_spans(pdf_page) if "Times" not in s["font"]
             for c in s["chars"] if c["c"].strip()]
    out = []
    for st in _staves(hlines):
        left = min(x0 for x0, _, y in hlines if abs(y - st[0]) < 0.2)
        right = max(x1 for _, x1, y in hlines if abs(y - st[0]) < 0.2)
        edges = [left] + _barlines(vlines, st[0], st[4], left, right) + [right]
        sp = (st[4] - st[0]) / 4
        # no bars: the gap inside a repeat barline ":||:" (< 1.5 spaces), the clef / key / time before a start repeat,
        # between ":|" and "|:" and after the last barline (< 6 spaces at a staff end, or nothing else in it)
        ends = (0, len(edges) - 2) if len(edges) > 2 else ()
        bars = [(a, b) for k, (a, b) in enumerate(zip(edges, edges[1:]))
                if b - a >= (6 if k in ends else 1.5) * sp and not _only_signature(music, st, a, b)]
        if bars:            # what is printed over the clef belongs to the first bar
            bars[0] = (left, bars[0][1])
        out.append((st[0] * sx, [(a * sx, b * sx) for a, b in bars], [(x * sx, t) for x, t in _time_sigs(chars, st)]))
    return out


def read_all_systems(pdf, pages: list) -> dict[int, list]:
    """Page.number -> read_systems of the vector pages of `pdf`. Empty when no staff of the file has two bars:
    its barlines are drawn in a way read_systems does not know (the Anastasia vocal score, song 11 bars 1-7)."""
    import pymupdf as fitz

    from ..pdfkind import classify_page
    from ..rasterize import FITZ_LOCK
    with FITZ_LOCK, fitz.open(pdf) as doc:
        out = {pages[i].number: read_systems(p, pages[i]) for i, p in enumerate(doc)
               if i < len(pages) and p.get_fonts() and classify_page(p, i + 1).kind == "vector"}
    return out if any(len(xs) > 1 for staves in out.values() for _, xs, _ in staves) else {}


def _counts(chars: list[tuple[float, float, float, str]], st: list[float]) -> list[tuple[float, int]]:
    """(x centre, number) of the bar counts over staff `st` ("16" over a multi-bar rest, "2" over a two-bar
    repeat): music-font digits with their baseline up to three spaces above the top line."""
    sp = (st[4] - st[0]) / 4
    out: list[list] = []
    for x, _, w, c in sorted(c for c in chars if st[0] - 3 * sp < c[1] < st[0] and c[3].isdigit()):
        if out and x - out[-1][1] < sp / 2:
            out[-1][1:] = [x + w, out[-1][2] + c]
        else:
            out.append([x, x + w, c])
    return [((x0 + x1) / 2, int(t)) for x0, x1, t in out if int(t) > 1]


def read_counts(pdf, pages: list) -> dict[int, list[tuple[float, float, int, bool]]]:
    """Page.number -> (staff top, x centre, bars, over the thick line of a multi-bar rest?) of the counts printed over
    the staves, vector pages only."""
    import pymupdf as fitz

    from ..pdfkind import classify_page
    from ..rasterize import FITZ_LOCK
    out = {}
    with FITZ_LOCK, fitz.open(pdf) as doc:
        for i, p in enumerate(doc):
            if i >= len(pages) or not p.get_fonts() or classify_page(p, i + 1).kind != "vector":
                continue
            sx = pages[i].width / p.rect.width if p.rect.width else 1.0
            chars = _digits(p)
            thick = [(it[1].x, it[2].x, it[1].y) for d in p.get_drawings() if d["type"] == "s" and (d.get("width") or 0) > 1.5
                     for it in d["items"] if it[0] == "l" and abs(it[1].y - it[2].y) < .1]
            out[pages[i].number] = [(st[0] * sx, x * sx, n, any(a < x < b and abs(y - st[2]) < 1 for a, b, y in thick))
                                    for st in _staves(_drawings(p)[0]) for x, n in _counts(chars, st)]
    return out


def read_heads(pdf, pages: list) -> dict[int, list[tuple[float, float]]]:
    """Page.number -> (x centre, y) of every full-size note head glyph, in page pixels."""
    import pymupdf as fitz

    from ..rasterize import FITZ_LOCK
    out = {}
    with FITZ_LOCK, fitz.open(pdf) as doc:
        for p, page in zip(doc, pages):
            sx = page.width / p.rect.width if p.rect.width else 1.0
            spans = [sp for sp in text_spans(p)
                     if sp["font"].split("+")[-1] in FONTS]
            full = max((sp["size"] for sp in spans), default=0)
            out[page.number] = [((ch["bbox"][0] + ch["bbox"][2]) / 2 * sx, ch["origin"][1] * sx)
                                for sp in spans if sp["size"] >= 0.8 * full for ch in sp["chars"] if ch["c"] in HEADS]
    return out


def read_lyric_marks(pdf, pages: list) -> dict[int, tuple]:
    """U5: page number -> (lyric hyphens: (x centre, y centre) of every "-" text item, horizontal lines:
    (x0, x1, y), words in the lyric font, that font is for lyrics only) of the vector pages, in page coordinates. Audiveris pairs syllables by guess ("found" +
    "by" read as "found-by"); the text layer has every printed hyphen and melisma line."""
    import pymupdf as fitz

    from ..pdfkind import classify_page
    from ..rasterize import FITZ_LOCK
    out = {}
    with FITZ_LOCK, fitz.open(pdf) as doc:
        fonts = _lyric_font(doc)
        for i, p in enumerate(doc):
            if i >= len(pages) or not p.get_fonts() or classify_page(p, i + 1).kind != "vector":
                continue
            sx = pages[i].width / p.rect.width if p.rect.width else 1.0
            hyphens = [((sp["bbox"][0] + sp["bbox"][2]) / 2 * sx, (sp["bbox"][1] + sp["bbox"][3]) / 2 * sx)
                       for block in p.get_text("dict")["blocks"] for line in block.get("lines", [])
                       for sp in line["spans"] if sp["text"].strip() == "-"]
            lines = [(r.x0 * sx, r.x1 * sx, r.y0 * sx) for d in p.get_drawings()
                     if (r := d["rect"]).height < 1 and r.width > 0]
            words = [(x0 * sx, y0 * sx, (x1 - x0) * sx, (y1 - y0) * sx, t) for x0, y0, x1, y1, t in _lyric_words(p, fonts)]
            out[pages[i].number] = (hyphens, lines, words, bool(fonts) and "Lyrics" in fonts[0][0])
    return out


def _lyric_words(p, fonts: list) -> list[tuple[float, float, float, float, str]]:
    """R66: the text-layer words (x0, y0, x1, y1, text) in the lyric fonts (Audiveris' OCR misses whole lyric lines). A
    syllable get_text("words") joins with the notes drawn near it (Ghost 12: "Klick!jÏÏß") is read from its own span."""
    import pymupdf as fitz
    spans = [(sp, fitz.Rect(sp["bbox"])) for block in p.get_text("dict")["blocks"] for line in block.get("lines", [])
             for sp in line["spans"] if any(sp["font"] == f and abs(sp["size"] - size) < 0.06 for f, size in fonts)]
    inside = lambda r, box: r.contains(fitz.Point((box[0] + box[2]) / 2, (box[1] + box[3]) / 2))
    out = [w[:5] for w in p.get_text("words") if any(inside(r, w) for _, r in spans)]
    syllable = re.compile(r"[^\W\d]*[a-zäöüß]{2}[^\W\d]*[,.!?]*")
    return out + [(*sp["bbox"], sp["text"].strip()) for sp, r in spans
                  if syllable.fullmatch(sp["text"].strip()) and not any(inside(r, w) for w in out)]


def _lyric_font(doc) -> list[tuple[str, float]]:
    """The (font, size) of the lyrics: every size of a font named for them (Finale), else those of the hyphens that stand
    alone between syllables (Ghost 13A sets the cue's lyrics smaller), else the book's most common one of text spans with
    three letters or more. A music font is none ("œœœ" are letters)."""
    from collections import Counter

    from .ocr import MUSIC_FONT
    spans = [((sp["font"], round(sp["size"], 1)), sum(ch.isalpha() for ch in sp["text"]), sp["text"].strip()) for p in doc
             for block in p.get_text("dict")["blocks"] for line in block.get("lines", []) for sp in line["spans"]
             if not MUSIC_FONT.search(sp["font"])]
    return sorted({f for f, n, _ in spans if n and "Lyrics" in f[0]}) or sorted({f for f, _, t in spans if t == "-"}) or [
        f for f, _ in Counter(f for f, n, _ in spans if n >= 3).most_common(1)]
