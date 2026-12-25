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
RESTS = {"∑": None, "Ó": F(2), "Œ": F(1), "‰": F(1, 2), "≈": F(1, 4)}
FLAGS = {"j": 1, "J": 1, "r": 2, "R": 2}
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


def read_bar(heads, rests, glyphs, stems, shapes, top: float, sp: float, length: F) -> list[tuple] | None:
    """(x, duration, voice, heads) of every chord and rest of a staff bar in order, or None when they do not
    fill `length` quarters, as one voice or as two (stems up / down)."""
    def dotted(g, reach: float, rise: float) -> bool:
        right = g[0] + g[2]
        return any(d[3] == "." and right - 0.5 <= d[0] <= right + reach * sp and abs(d[1] - g[1]) <= rise * sp for d in glyphs)

    # ":" of a repeat barline
    glyphs = [g for g in glyphs if g[3] != "." or not any(o[3] == "." and abs(o[0] - g[0]) < 0.5 and abs(abs(o[1] - g[1]) - sp)
                                                          < 0.2 * sp and abs(o[1] + g[1] - 2 * top - 4 * sp) < 0.4 * sp for o in glyphs)]
    groups: dict = {}
    for h in heads:
        stem = ("beat" if h[3] == "’" else "whole", round(h[0]))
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
    clash = any(b[0] - a[0] < 0.8 * a[4] for a, b in zip(evs, evs[1:]))
    if not clash and sum(e[1] for e in evs) == length:
        return [(x, dur, 1, hs) for x, dur, _, hs, _ in evs]
    if all(e[2] for e in evs) and all(sum(e[1] for e in evs if e[2] == v) == length for v in (1, 2)):
        return [e[:4] for e in evs]
    return None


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
    n, tails = 0, {}        # tails: (line, staff) -> diatonic number -> alter of the last chord before
    for p, page, sx, glyphs, full in VP._pages(pdf, pages):
        hlines, _, stems, _, curves = SL._drawings(p)
        staves, shapes, by_staff = SL._staves(hlines), _beam_shapes(p), {}
        for g in sorted(glyphs) if staves else ():
            k = min(range(len(staves)), key=lambda k: max(staves[k][0] - g[1], g[1] - staves[k][4], 0))
            by_staff.setdefault(k, []).append(g)
        for plan in sorted(VP._on_page(plans, page), key=lambda q: q.system.top):
            for gi, bars in plan.chosen.items():
                group = plan.system.groups()[gi]
                if len(group) > 2 or plan.system.piano_group not in (None, gi):
                    continue
                for staff, st in enumerate(group, 1):
                    k = next((k for k, v in enumerate(staves) if abs(v[0] * sx - st.top) < st.interline), None)
                    if k is None:
                        continue
                    line = (plan.system.logical[gi], staff)
                    done, tails[line] = _staff_bars(plan, bars, staff, by_staff.get(k, []), staves[k], sx, full,
                                                    stems, shapes, curves, tails.get(line, {}), D, len(group) == 1)
                    n += done
    return n


def _staff_bars(plan, bars, staff, glyphs, lines, sx, full, stems, shapes, curves, prev: dict, D: int,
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
        evs = read_bar(heads, rests, here, stems, shapes, top, sp, F(length, D)) if heads and length else None
        if evs is None:
            continue
        key = VP._key_alters(next((f for x, f in reversed(keys) if x * sx < (l + r) / 2), 0))
        carried: dict = {}
        for h in evs[0][3] if clefs else ():        # a tie over the barline keeps the accidental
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
        prev = {o * 7 + STEPS.index(s): a for s, o, a, _ in read[-1][2]} | {"key": key}
        want, at = Counter(), Counter()
        for dur, v, spelled in read:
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
