"""Notes of two-staff parts, and of one-staff bars with crosses, read from the drawing of a vector page (Ghost, G11): heads, stems, beams, flags,
dots and rests of one staff bar. A bar is only replaced when what is printed fills it exactly and differs from
the readers in more than octaves (8va lines) or chord notes the page shows nearer to the other staff."""
from __future__ import annotations

import copy
from collections import Counter
from fractions import Fraction as F

from lxml import etree

from . import bars as B
from . import vector as SL
from . import vector_place as VP

# EngraverFontSet glyphs; None = a whole-bar rest
RESTS = {"∑": None, "Ó": F(2), "Œ": F(1), "‰": F(1, 2), "≈": F(1, 4), "®": F(1, 8)}
FLAGS = {"j": 1, "J": 1, "r": 2, "R": 2, "K": 3}
DIAMOND = {c for c, shape in SL.HEAD_SHAPES.items() if shape == "diamond"}         # half with a stem, else whole
HALF, WHOLE = set("˙") | DIAMOND, set("w")
HEADS = set("œ¿") | HALF | WHOLE
SLASHES = set("Û’")         # with a stem; a beat without one
TYPES = {F(4): "whole", F(2): "half", F(1): "quarter", F(1, 2): "eighth", F(1, 4): "16th", F(1, 8): "32nd"}
STEPS = "CDEFGAB"


def _beam_shapes(page) -> list[tuple]:
    """(rect, straight edges) of the filled polygons."""
    out = []
    for d in page.get_drawings():
        if d["type"] != "f" or d["rect"].width <= 3 or d["rect"].height > 300 or any(i[0] == "c" for i in d["items"]):
            continue
        edges = []
        for it in d["items"]:
            if it[0] == "l":
                edges.append((it[1], it[2]))
            elif it[0] == "qu":
                q = it[1]
                edges += [(q.ul, q.ur), (q.ur, q.lr), (q.lr, q.ll), (q.ll, q.ul)]
            elif it[0] == "re":
                edges += [(it[1].tl, it[1].tr), (it[1].bl, it[1].br)]
        out.append((d["rect"], edges))
    return out


def _beams_at(shapes, x: float, end: float, up: bool, sp: float) -> int:
    """Number of beams at the end of a stem."""
    ys = []
    for r, edges in shapes:
        if not r.x0 - 0.6 <= x <= r.x1 + 0.6:
            continue
        at = min(max(x, r.x0 + 0.05), r.x1 - 0.05)
        cross = [a.y + (b.y - a.y) * (at - a.x) / (b.x - a.x) for a, b in edges
                 if abs(b.x - a.x) > 0.3 and min(a.x, b.x) <= at <= max(a.x, b.x)]
        if cross:
            y = (min(cross) + max(cross)) / 2
            if -0.6 * sp <= (y - end if up else end - y) <= 2.3 * sp:
                ys.append(y)
    ys.sort()
    return sum(1 for a, b in zip([-1e9] + ys, ys) if b - a > 0.4 * sp)


def triplets(evs, threes) -> list[tuple]:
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


def by_values(evs, length) -> list[tuple] | None:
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
            more = by_columns(other, {on: e[0] for on, e in got}, length)
            if more is None:
                return None
            got += more
    return sorted(got + [(F(0), e) for e in held], key=lambda t: t[1][0])


def by_columns(evs, columns: dict, length) -> list[tuple] | None:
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


def value_dots(glyphs, heads, top: float, sp: float) -> list:
    """The dots that lengthen: not the staccato dots centred over or under a head, not the ":" of a repeat barline (a pair
    around the middle line, unless two heads stand before it: the second of 12 PianoReduction 81)."""
    dots = [d for d in glyphs if d[3] == "." and not any(abs(d[0] + d[2] / 2 - h[0] - h[2] / 2) < 0.3 * h[2] for h in heads)]

    def before(d) -> set:
        return {h[:2] for h in heads if -0.5 <= d[0] - h[0] - h[2] <= 1.8 * sp and abs(d[1] - h[1]) <= 0.7 * sp}

    return [d for d in dots if not any(
        abs(d[0] - o[0]) < 0.5 and abs(abs(d[1] - o[1]) - sp) < 0.2 * sp and abs(d[1] + o[1] - 2 * top - 4 * sp) < 0.4 * sp
        and len(before(d) | before(o)) < 2 for o in dots)]


def read_bar(heads, rests, glyphs, stems, shapes, top: float, sp: float, length: F, threes=()) -> list[tuple] | None:
    """(x, duration, voice, heads) of every chord and rest of a staff bar in order, every voice from the bar start without
    a gap, or None when they do not fill `length` quarters (see by_values). threes: x of the printed 3 of triplets."""
    dots = value_dots(glyphs, heads, top, sp)

    def dotted(g, reach: float, rise: float) -> bool:
        right = g[0] + g[2]
        return any(right - 0.5 <= d[0] <= right + reach * sp and abs(d[1] - g[1]) <= rise * sp for d in dots)

    groups: dict = {}
    for h in heads:
        stem = ("beat", h[0]) if h[3] == "’" else next(         # the heads of a second stand beside each other
            (s for s in groups if s[0] == "whole" and abs(s[1] - h[0]) < 1.4 * h[2]), ("whole", h[0]))
        if h[3] not in WHOLE:
            reach = (1.3 if h[3] in SLASHES else 0.6) * sp         # the stem of a slash starts at its end
            near = [s for s in stems if h[0] - 1 <= s[0] <= h[0] + h[2] + 1 and s[1] - reach <= h[1] <= s[2] + reach]
            if not near and h[3] not in DIAMOND | {"¿", "’"}:
                return None
            stem = near and min(near, key=lambda s: min(abs(s[0] - h[0]), abs(s[0] - h[0] - h[2]))) or stem
        groups.setdefault(stem, []).append(h)
    evs = []        # (x, duration, voice, heads, width)
    for stem, hs in groups.items():
        # slashes without stems share a bar of their own: halves in 2/2 (9 PianoReduction 127)
        dur, voice = F(4) if stem[0] == "whole" else length / len(heads) if all(h[3] == "’" for h in heads) and not rests else F(1), 0
        if stem[0] not in ("whole", "beat"):
            up = min(h[1] for h in hs) - stem[1] > stem[2] - max(h[1] for h in hs)
            voice, end = (1, stem[1]) if up else (2, stem[2])
            flags = max((FLAGS[g[3]] for g in glyphs if g[3] in FLAGS and abs(g[0] - stem[0]) < hs[0][2]
                         and abs(g[1] - end) < 3.5 * sp), default=0)
            dur = F(2) if any(h[3] in HALF for h in hs) else F(1, 2 ** max(_beams_at(shapes, stem[0], end, up, sp), flags))
        if any(dotted(h, 1.8, 0.7) for h in hs):
            dur *= F(3, 2)
        evs.append((min(h[0] for h in hs), dur, voice, hs, hs[0][2]))
    for g in rests:
        dur = (RESTS[g[3]] or length) * (F(3, 2) if dotted(g, 1.5, 1.5) else 1)
        evs.append((g[0], dur, 1 if g[1] <= top + 2 * sp else 2, [], g[2]))
    evs.sort(key=lambda e: e[0])
    plain = [k for k, e in enumerate(evs) if e[1] == 1 and any(h[3] == "¿" for h in e[3])]
    if len(plain) == 1 and sum(e[1] for e in evs) == length - 1:
        k = plain[0]            # a cross looks the same as a quarter and as a half (18 Utility)
        evs[k] = (evs[k][0], F(2), *evs[k][2:])
    placed = by_values(evs, length) or threes and by_values(triplets(evs, threes), length)
    return without_gaps(placed, length) if placed else None


def without_gaps(placed: list[tuple], length: F) -> list[tuple] | None:
    """[(onset, event)] -> (x, duration, voice, heads) by x: no two of a voice overlap, and rests fill the gaps."""
    two = any(a[0] + a[1][1] > b[0] for a, b in zip(placed, placed[1:]))
    voices: dict[int, list] = {}
    for on, e in sorted(placed, key=lambda t: (not t[1][3], t[0], t[1][0])):        # the notes first, then the rests
        voice = next(v for v in ((e[2] or 1) if two else 1, *range(1, 99))
                     if not any(on < b + f[1] and b < on + e[1] for b, f in voices.get(v, ())))
        voices.setdefault(voice, []).append((on, e))
    out = []
    for v, mine in voices.items():
        at, x = F(0), 0
        for on, e in sorted(mine, key=lambda t: t[0]) + [(length, None)]:
            gap = on - at
            while gap > 0:
                rest = max((q for q in TYPES if q <= gap), default=None)
                if rest is None:
                    return None
                out.append((x, rest, v, []))
                gap -= rest
            if e:
                out.append((e[0], e[1], v, e[3]))
                at, x = on + e[1], e[0]
    return sorted(out, key=lambda e: e[0])


def tied(h, curves, sp: float) -> bool:
    """A flat curve ends at the head: at the end of a long tie its box reaches far away from the head (19 PianoReduction 93)."""
    return any(abs(c[1] - h[0]) < 1.5 * sp and (abs((c[2] + c[3]) / 2 - h[1]) < 1.8 * sp or c[3] - c[2] < 2.5 * sp and
                                                min(abs(c[2] - h[1]), abs(c[3] - h[1])) < 1.3 * sp) for c in curves)


def key_signatures(glyphs, clefs, sp: float, top: float | None = None) -> list[tuple[float, int]]:
    """(x, fifths) of the key signatures printed on one staff line (top line at y = top), the one at its start first."""
    heads = [g for g in glyphs if g[3] in HEADS]
    big = 0.8 * max((g[4] for g in glyphs), default=0)
    runs: list[list] = []
    for g in sorted(g for g in glyphs if g[3] in ("b", "#", "n") and g[4] >= big):
        if any(0 < h[0] - g[0] < (3.3 if g[3] == "n" else 2.2) * sp and abs(h[1] - g[1]) < 0.3 * sp for h in heads):
            continue            # the accidental of a note
        if runs and g[0] - runs[-1][-1][0] < 1.6 * sp and g[3] == runs[-1][-1][3]:
            runs[-1].append(g)
        else:
            runs.append([g])
    start = clefs[0][0] if clefs else 0
    first = min((h[0] for h in heads), default=1e9)

    def alone(g) -> bool:
        """One sign inside the line is a key only on the F / B line, without a note behind it."""
        clef = [c for c in clefs if c[0] < g[0]]
        if top is None or not clef or not top - sp / 4 < g[1] < top + 4.25 * sp:
            return False
        d = VP.TOP_LINE[clef[-1][3]] - round((g[1] - top) / (sp / 2))
        return STEPS[d % 7] in {"#": "F", "b": "B", "n": "FB"}[g[3]] and not any(
            0 < h[0] - g[0] < 3.3 * sp and abs(h[1] - g[1]) < 0.3 * sp for h in heads)

    def in_order(r) -> bool:
        """The signs of a key stand in its order; the accidentals of a chord do not (16 Utility 40: Db and Ab)."""
        clef = [c for c in clefs if c[0] < r[0][0]]
        if top is None or not clef or r[0][3] == "n":
            return True
        steps = "".join(STEPS[(VP.TOP_LINE[clef[-1][3]] - round((g[1] - top) / (sp / 2))) % 7] for g in r)
        return steps == "".join(VP.SHARPS if r[0][3] == "#" else VP.FLATS)[:len(r)]
    # naturals end the old key; signs of a new one behind them are the next run
    runs = [r for r in runs if len(r) == 1 or in_order(r)]
    return [(start, 0)] + [(r[0][0], len(r) * {"#": 1, "b": -1, "n": 0}[r[0][3]]) for r in runs
                           if len(r) > 1 or 0 < r[0][0] - start < 6 * sp and r[0][0] < first or alone(r[0])]


def _note(spelled: tuple | None, dur: F, D: int, voice: str, staff: int, chord: bool, old) -> etree._Element:
    """A new note (None: rest) that keeps the ties, notations and notehead of the one it replaces."""
    n = etree.Element("note")
    if chord:
        etree.SubElement(n, "chord")
    if spelled is None:
        etree.SubElement(n, "rest")
    else:
        step, octave, alter, printed = spelled
        p = etree.SubElement(n, "pitch")
        etree.SubElement(p, "step").text = step
        if alter:
            etree.SubElement(p, "alter").text = str(alter)
        etree.SubElement(p, "octave").text = str(octave)
    etree.SubElement(n, "duration").text = str(int(dur * D))
    n.extend(copy.deepcopy(t) for t in (old.findall("tie") if old is not None else ()))
    etree.SubElement(n, "voice").text = voice
    triplet = dur not in B.VALUES and dur * F(3, 2) in B.VALUES
    if dur in B.VALUES or triplet:
        B._set_value(n, int(dur * D), D, triplet)
    if spelled is not None and printed:
        etree.SubElement(n, "accidental").text = {2: "double-sharp", 1: "sharp", -1: "flat", -2: "flat-flat", 0: "natural"}[alter]
    etree.SubElement(n, "staff").text = str(staff)
    if old is not None:
        n.extend(copy.deepcopy(t) for tag in ("notations", "notehead") for t in old.findall(tag))
    return n


def rebuild(bar: B.Bar, staff: int, evs: list[tuple], D: int) -> None:
    """Replace the notes of one staff by (duration, voice, [spelled notes]) events, the other staff stays. Marks inside
    the bar keep their onset, grace notes the note they stand before."""
    streams: dict[tuple, list] = {}
    pool, graces, inside = {}, {}, []
    for on, n in B.onsets(bar):
        if n.tag != "note":
            if n.tag == "direction" and on:
                inside.append((on, n))
            continue
        st = int(n.findtext("staff", "1") or 1)
        if st != staff:
            streams.setdefault((st, n.findtext("voice", "1")), []).append((on, n))
        elif n.find("grace") is not None:
            graces.setdefault(on, []).append(n)
        elif n.find("pitch") is not None:
            pool.setdefault((on, VP._pitch(n)[:2]), n)
    at: Counter = Counter()
    for dur, v, spelled in evs:
        on = int(at[v] * D)
        at[v] += dur
        voice = str(v if staff == 1 else v + 4)
        for g in graces.pop(on, ()) if spelled else ():
            g.find("voice").text = voice
            streams.setdefault((staff, voice), []).append((on, g))
        for k, s in enumerate(spelled or [None]):
            old = pool.pop((on, s[:2]), None) if s else None
            if old is None and s and k == 0:        # another pitch was read here: its marks stay, its ties do not
                old = next((pool.pop(key) for key in list(pool) if key[0] == on), None)
                for t in [*old.findall("tie"), *old.findall("notations/tied")] if old is not None else ():
                    t.getparent().remove(t)
            streams.setdefault((staff, voice), []).append((on, _note(s, dur, D, voice, staff, k > 0, old)))

    items = [e for e in bar.items if e.tag not in ("note", "backup", "forward") and not any(e is d for _, d in inside)]
    pos = 0

    def move(to: int) -> None:
        if to != pos:
            el = etree.Element("forward" if to > pos else "backup")
            etree.SubElement(el, "duration").text = str(abs(to - pos))
            items.append(el)
    for on, d in inside:
        move(on)
        pos = on
        for off in d.findall("offset"):     # its onset counts it already
            d.remove(off)
        items.append(d)
    for key in sorted(streams):
        move(0)
        pos = 0
        for on, n in streams[key]:
            if n.find("chord") is None and n.find("grace") is None:
                move(on)
                pos = on + int(n.findtext("duration", "0"))
            items.append(n)
    bar.items = items


def place_notes(plans: list, pages: list, pdf, D: int) -> int:
    """Rebuild the staff bars of two-staff groups the readers got wrong (see the module doc). Returns the count."""
    from .full_score import _near, _page
    n, tails = 0, {}        # tails: (line, staff) -> diatonic number -> alter of the last chord before
    for p, page, sx, glyphs, full in VP._pages(pdf, pages):
        drawn = {**_page(p), "glyphs": [(*g, VP.FONT) for g in sorted(glyphs)]}
        staves, stems, shapes, curves = (drawn[k] for k in ("staves", "stems", "shapes", "curves"))
        by_staff = _near(drawn, range(len(staves))) if staves else {}
        for plan in sorted(VP._on_page(plans, page), key=lambda q: q.system.top):
            for gi, bars in plan.chosen.items():
                group = plan.system.groups()[gi]
                vocal = plan.system.piano_group not in (None, gi)
                if len(group) > 2 or vocal and gi in plan.system.cue_groups:
                    continue
                for staff, st in enumerate(group, 1):
                    k = next((k for k, v in enumerate(staves) if abs(v[0] * sx - st.top) < st.interline), None)
                    if k is None:
                        continue
                    line = (plan.system.logical[gi], staff)
                    threes = [w[0] for w in drawn["words"] if w[2] == "3" and staves[k][0] - 30 < w[1] < staves[k][4] + 35]
                    done, tails[line] = _staff_bars(plan, bars, staff, by_staff.get(k, []), staves[k], sx, full, threes,
                                                    stems, shapes, curves, tails.get(line, {}), D, len(group) == 1 and not vocal)
                    for (l, r), bar in zip(plan.xs, bars) if vocal else ():
                        if clef := [g for g in sorted(by_staff.get(k, [])) if g[3] in VP.TOP_LINE and g[0] * sx < (l + r) / 2]:
                            bar.low = clef[-1][3] == "V"        # Audiveris and homr guess the 8 (12: Molly 251-255)
                    n += done
    return n


def _staff_bars(plan, bars, staff, glyphs, lines, sx, full, threes, stems, shapes, curves, prev: dict, D: int,
                single: bool = False) -> tuple[int, dict]:
    top, sp = lines[0], (lines[4] - lines[0]) / 4
    full = max((g[4] for g in glyphs if g[3] in HEADS), default=full)       # a piano staff can be small as a whole
    clefs = [g for g in glyphs if g[3] in VP.TOP_LINE and g[4] > 0.5 * full and top - 2 < g[1] < top + 4 * sp + 2]
    keys = key_signatures(glyphs, clefs, sp, top)
    n = 0
    for i, bar in enumerate(bars):
        l, r = plan.xs[i]
        here = [g for g in glyphs if l <= g[0] * sx < r]
        heads = [g for g in here if g[3] in HEADS | SLASHES and g[4] >= 0.8 * full] or \
            [g for g in here if g[3] in SLASHES]        # small ones over the piano (22 PianoReduction 23)
        rests = [g for g in here if g[3] in RESTS and g[4] >= 0.8 * full]
        length = B.bar_length(plan.times[i], D)
        # one-staff parts: only the bars with crosses, which no reader knows (16 Guitar), and slashes `place_slashes` left
        if single and not any(h[3] == "¿" for h in heads) and (not any(h[3] in SLASHES for h in heads) or any(
                n.findtext("notehead") == "slash" for n in bar.notes())):
            continue
        evs = read_bar(heads, rests, here, stems, shapes, top, sp, F(length, D),
                       [x for x in threes if l <= x * sx < r]) if heads and length else None
        if evs is None:
            continue
        key = VP._key_alters(next((f for x, f in reversed(keys) if x * sx < (l + r) / 2), 0))
        carried: dict = {}
        first, last = {}, {}                        # voice -> its first and its last chord
        for _, _, v, hs in evs:
            first.setdefault(v, hs)
        for h in [h for hs in first.values() for h in hs] if clefs else ():     # a tie over the barline keeps the accidental
            d = VP.TOP_LINE[clefs[0][3]] - round((h[1] - top) / (sp / 2))
            if d in prev and prev["key"] == key and tied(h, curves, sp):       # not into a new key (1 Violin 58)
                carried[d] = prev[d]
        # a slash stands for the middle line, as in `slash_bar`
        read = [(dur, v, [VP._spell((h[0], top + 2 * sp, *h[2:]) if h[3] in SLASHES else h, clefs, glyphs, top, sp, carried, key)
                          for h in hs]) for _, dur, v, hs in evs]
        if any(None in s for _, _, s in read):
            prev = {}
            continue
        read = [(dur, v, sorted(s, key=lambda t: (t[1], STEPS.index(t[0])))) for dur, v, s in read]
        last.update((v, spelled) for _, v, spelled in read if spelled)
        prev = {o * 7 + STEPS.index(s): a for spelled in last.values() for s, o, a, _ in spelled} | {"key": key}
        want, at = Counter(), Counter()
        for (_, _, _, hs), (dur, v, spelled) in zip(evs, read):
            if hs:
                xs, on, x = bar.drawn_x.setdefault(staff, {}), int(at[v] * D), (hs[0][0] + hs[0][2] / 2) * sx
                xs[on] = min(x, xs.get(on, x))
            want.update((int(at[v] * D), s, o, a, int(dur * D)) for s, o, a, _ in spelled)
            at[v] += dur
        have = Counter((on, *VP._pitch(x), int(x.findtext("duration", "0"))) for on, x in VP._staff_notes(bar, staff)
                       if x.find("pitch") is not None)
        # nothing new, or only octaves differ (8va line)
        if (want == have if single else want <= have) or Counter((a, s, al, d) for a, s, _, al, d in want.elements()) == \
                Counter((a, s, al, d) for a, s, _, al, d in have.elements()):
            continue
        rebuild(bar, staff, read, D)
        for t in [t for x in bar.notes() if single for t in (*x.findall("tie"), *x.findall("notations/tied"))]:
            t.getparent().remove(t)         # the readers' ties; the drawn ones are placed next
        n += 1
    return n, prev
