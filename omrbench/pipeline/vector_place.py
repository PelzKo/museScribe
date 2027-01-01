"""What a vector page prints exactly, placed on the bars the readers gave (Ghost; IMPROVEMENTS G1-G10):
double barlines, fermatas, pitches of two-staff parts, the beat under a chord symbol.
Only for pages set in EngraverFontSet: other music fonts have other glyph codes and line widths."""
from __future__ import annotations

from lxml import etree

from . import bars as B
from . import vector as SL
from . import vocal as V
from ..musicxml import _add_tie

FONT = "EngraverFontSet"
FONTS = SL.FONTS
# clef glyph -> diatonic number (C0 = 0) of the top staff line: F5, A3; "V" has an 8 below, the pitches are without it (`Bar.low`)
TOP_LINE = {"&": 38, "V": 38, "?": 26}
ACCIDENTALS = {"b": -1, "#": 1, "n": 0, "‹": 2}
SHARPS, FLATS = "FCGDAEB", "BEADGCF"


def _pages(pdf, pages: list):
    """(pymupdf page, layout page, pixels per point, [(x, baseline y, width, char, size)], head size)"""
    import pymupdf as fitz

    from ..pdfkind import classify_page
    from ..rasterize import FITZ_LOCK
    with FITZ_LOCK, fitz.open(pdf) as doc:
        for i, p in enumerate(doc):
            if i >= len(pages) or not any(f[3].split("+")[-1] in FONTS for f in p.get_fonts()) \
                    or classify_page(p, i + 1).kind != "vector":
                continue
            spans = [s for s in SL.text_spans(p) if s["font"].split("+")[-1] in FONTS]
            # "|", the wide diamond, is drawn one staff space above its baseline
            glyphs = [(c["bbox"][0], c["origin"][1] - (s["size"] / 4 if c["c"] == "|" else 0), c["bbox"][2] - c["bbox"][0],
                       c["c"], s["size"]) for s in spans for c in s["chars"]]
            yield p, pages[i], pages[i].width / p.rect.width, glyphs, max((s["size"] for s in spans), default=0)


def _on_page(plans: list, page) -> list:
    return [p for p in plans if p.n and p.chosen and not p.system.skip and p.system.page == page.number]


def _staff_notes(bar: B.Bar, staff: int, rests: bool = False) -> list[tuple[int, etree._Element]]:
    return [(on, n) for on, n in B.onsets(bar) if n.tag == "note" and n.find("grace") is None
            and (rests or n.find("rest") is None) and int(n.findtext("staff", "1") or 1) == staff]


def _notations(note):
    nt = note.find("notations")
    return nt if nt is not None else etree.SubElement(note, "notations")


def double_lines(vlines: list[tuple], top: float, bottom: float) -> list[float]:
    """x of the double barlines of a staff: two thin lines over its full height, closer than a staff space."""
    sp = (bottom - top) / 4
    xs = sorted(x for x, y0, y1 in vlines if y0 <= top + 0.5 and y1 >= bottom - 0.5)
    return [b for a, b in zip(xs, xs[1:]) if 0.15 * sp < b - a < sp]


def repeat_signs(glyphs, vlines: list[tuple], st: list) -> list[tuple[float, str]]:
    """(x, "repeat-start" | "repeat-end") of a staff: two dots around the middle line beside a full-height line. A chord
    with two dotted heads has no line there."""
    sp = (st[4] - st[0]) / 4
    dots = [[x + w / 2 for x, y, w, c, _ in glyphs if c == "." and abs(y - st[2] - d * sp / 2) < .25 * sp] for d in (-1, 1)]
    tall = [x for x, y0, y1 in vlines if y0 <= st[0] + .5 and y1 >= st[4] - .5]
    out = []
    for x in sorted(x for x in dots[0] if any(abs(x - q) < .1 * sp for q in dots[1])):
        near = min(tall, key=lambda t: abs(t - x), default=None)
        if near is not None and abs(near - x) < 1.6 * sp:
            out.append((x, "repeat-end" if near > x else "repeat-start"))
    return out


def place_doubles(plans: list, pages: list, pdf) -> None:
    """G5: the printed double barlines and repeat signs replace the readers' ones; `share_barlines` still votes."""
    for p, page, sx, glyphs, _ in _pages(pdf, pages):
        drawn = SL._drawings(p)
        staves = SL._staves(drawn[0])
        lines = [((it[1].x, min(it[1].y, it[2].y), max(it[1].y, it[2].y)), d.get("width") or 0) for d in p.get_drawings()
                 if d["type"] == "s" for it in d["items"] if it[0] == "l" and abs(it[1].x - it[2].x) < 0.1]
        thin = [v for v, w in lines if w < 0.5 or w < 1 and SL.over_staves(v, staves)]
        mine = _on_page(plans, page)
        for plan in mine:
            for bar in (b for g in plan.chosen.values() for b in g):
                bar.barlines = bar.barlines - {"double", "repeat-start", "repeat-end"}
        for st in staves:
            hit = next(((plan, gi, s) for plan in mine for gi, g in enumerate(plan.system.groups()) for s in g
                        if gi in plan.chosen and abs(s.top - st[0] * sx) < s.interline), None)
            if hit is None:
                continue
            plan, gi, s = hit
            for x in double_lines(thin, st[0], st[4]):
                i = min(range(plan.n), key=lambda i: abs(plan.xs[i][1] - x * sx))
                if abs(plan.xs[i][1] - x * sx) < 2 * s.interline:
                    plan.chosen[gi][i].barlines = plan.chosen[gi][i].barlines | {"double"}
            for x, mark in repeat_signs(glyphs, drawn[1] + drawn[2], st):
                i = V._bar_index(plan, x * sx + (2 if mark == "repeat-start" else -2) * s.interline)
                if i is not None:
                    plan.chosen[gi][i].barlines = plan.chosen[gi][i].barlines | {mark}


# every glyph that is no note: a bar with others (heads, crosses, slashes, one we do not know) is left alone
NO_NOTE = set("jJrR#bn‹&?.>^-˘ﬂ≤≥æ0123456789uU∑ÓŒ‰≈®ÅpPFfƒπzs")


def clear_empty_bars(plans: list, pages: list, pdf, D: int, cues: bool = False) -> int:
    """A bar in whose place the page has no glyph that could be a note is a rest (a "3/4" was read as a note and a rest,
    Ghost 1 Trumpet). `cues`: heads small for their staff are no notes either (parts; a reduction keeps them). Returns
    the count."""
    n = 0
    for _, page, sx, glyphs, _ in _pages(pdf, pages):
        notes = [((x + w / 2) * sx, y * sx, size * sx if cues and (c in SL.HEADS or c in SL.HEAD_SHAPES or c in "Û’") else 1e9)
                 for x, y, w, c, size in glyphs if c.strip() and c not in NO_NOTE]
        for plan in _on_page(plans, page):
            for gi, g in enumerate(plan.system.groups()):
                far = 6 * g[0].interline            # ledger lines
                least = 3.4 * g[0].interline        # a full-size head is set at four spaces, a cue at three
                for i, (l, r) in enumerate(plan.xs):
                    bar = plan.chosen[gi][i] if gi in plan.chosen else None
                    if bar is None or bar.rest_only or r <= l or any(
                            l <= x < r and g[0].top - far < y < g[-1].bottom + far and size > least for x, y, size in notes):
                        continue
                    rest = B.rest_bar(bar.staves, B.bar_length(plan.times[i], D), D)
                    rest.items[0:0] = [e for e in bar.items if e.tag in ("direction", "harmony")]
                    rest.clefs, rest.key, rest.barlines = bar.clefs, bar.key, bar.barlines
                    plan.chosen[gi][i] = rest
                    n += 1
    return n


def place_heads(plans: list, pages: list, pdf) -> int:
    """The drawn head shapes (crosses of spoken lines and muted strums, diamonds) onto the notes: the k-th column of a
    staff bar <-> its k-th onset, else by x; in a chord with as many notes as heads the k-th from the top."""
    from types import SimpleNamespace as NS
    n = 0
    for p, page, sx, glyphs, full in _pages(pdf, pages):
        staves = SL._staves(SL._drawings(p)[0])
        by_staff: dict = {}
        for g in sorted(glyphs) if staves else ():
            if g[3] in SL.HEADS or g[3] in SL.HEAD_SHAPES or g[3] in "Û’":
                k = min(range(len(staves)), key=lambda k: max(staves[k][0] - g[1], g[1] - staves[k][4], 0))
                by_staff.setdefault(k, []).append(g)
        for plan in _on_page(plans, page):
            for gi, group in enumerate(plan.system.groups()):
                for si, st in enumerate(group if gi in plan.chosen else (), 1):
                    k = next((k for k, v in enumerate(staves) if abs(v[0] * sx - st.top) < st.interline), None)
                    for i, (l, r) in enumerate(plan.xs):
                        cols: list[list] = []
                        for g in by_staff.get(k, ()):
                            if l <= g[0] * sx < r:
                                if cols and g[3] != "’" and g[0] - cols[-1][0][0] <= 1.01 * g[2]:      # "’": wider than a beat
                                    cols[-1].append(g)
                                else:
                                    cols.append([g])
                        if not any(g[3] in SL.HEAD_SHAPES or g[3] in "Û’" for c in cols for g in c):
                            continue
                        at: dict[int, list] = {}
                        for on, note in _staff_notes(plan.chosen[gi][i], si):
                            at.setdefault(on, []).append(note)
                        events = [NS(x=c[0][0] * sx, heads=sorted(c, key=lambda g: g[1])) for c in cols]
                        same = len(at) == len(events)
                        # slashes with other notes on them: a pattern written out (`continue_patterns`), or a misread bar
                        known = SL.HEAD_SHAPES | ({"Û": "slash", "’": "slash"} if same else {})
                        for ev, on in zip(events, sorted(at)) if same else match_columns(plan, gi, i, si, events, at, page):
                            notes = sorted(at[on], key=_step, reverse=True)
                            shapes = [known.get(g[3]) for g in ev.heads]
                            if len(shapes) != len(notes):
                                shapes = shapes[:1] * len(notes) if len(set(shapes)) == 1 else []
                            for note, shape in zip(notes, shapes):
                                if shape and note.find("notehead") is None:
                                    head = etree.Element("notehead")
                                    head.text = shape
                                    before = next((e for e in note if e.tag in ("staff", "beam", "notations", "lyric")), None)
                                    note.append(head) if before is None else before.addprevious(head)
                                    n += 1
    return n


def place_rolls(plans: list, pages: list, pdf, D: int, drums: bool = False) -> int:
    """The tremolo glyphs (three strokes, centred on the head or its stem) replace the readers' ones, on the nearest note
    of their staff; in a drum book, whose curves nobody else reads, the ties between notes too. Returns the tremolos."""
    n_rolls = 0
    for p, page, sx, glyphs, _ in _pages(pdf, pages):
        mine = _on_page(plans, page)
        for note in (n for q in mine for g in q.chosen.values() for b in g for n in b.notes()):
            for orn in note.findall("notations/ornaments"):
                for t in orn.findall("tremolo"):
                    orn.remove(t)
                if not len(orn):
                    orn.getparent().remove(orn)

        def nearest(x: float, y: float, far: float) -> tuple | None:
            """(plan, group, bar, onset, staff, interline) of the note at x on the staff at y."""
            plan = V._system_of(page, mine, y)
            if plan is None:
                return None
            st = min(plan.system.staves, key=lambda t: max(t.top - y, y - t.bottom, 0))
            gi, g = next((k, g) for k, g in enumerate(plan.system.groups()) if st in g)
            i = V._bar_index(plan, x)
            pos = V._positions(plan, gi, i, g, page, D, g.index(st) + 1) if gi in plan.chosen and i is not None else []
            px, on, _ = min(pos, key=lambda t: abs(t[0] - x), default=(None, 0, None))
            if px is None or len(pos) > 1 and abs(px - x) > far * st.interline:
                return None
            return plan, gi, i, on, g.index(st) + 1, st
        for x, y, w, c, _ in glyphs:
            if c == "æ" and (hit := nearest((x + w / 2) * sx, y * sx, 3)):
                plan, gi, i, on, staff, _ = hit
                note = next(n for o, n in _staff_notes(plan.chosen[gi][i], staff) if o == on)
                nt = _notations(note)
                etree.SubElement(etree.SubElement(nt, "ornaments"), "tremolo", type="single").text = "3"
                n_rolls += 1
        for x0, x1, y0, y1 in SL._drawings(p)[4] if drums else ():
            a, b = (nearest(x * sx, (y0 + y1) / 2 * sx, 2.5) for x in (x0, x1))
            if a is None or b is None or a[:4] == b[:4]:
                continue

            def note_at(hit):       # the head the curve's ends are at
                plan, gi, i, on, staff, st = hit
                return min((n for o, n in _staff_notes(plan.chosen[gi][i], staff) if o == on), key=lambda n: min(
                    abs(st.top + (38 - _step(n)) * st.interline / 2 - y * sx) for y in (y0, y1)))
            n, m = note_at(a), note_at(b)
            if _step(n) == _step(m):
                _add_tie(n, "start")
                _add_tie(m, "stop")
    return n_rolls


def _step(note) -> int:
    """Diatonic number (C0 = 0) of a note's place on the staff."""
    s = note.findtext("pitch/step") or note.findtext("unpitched/display-step") or "B"
    return "CDEFGAB".index(s) + 7 * int(note.findtext("pitch/octave") or note.findtext("unpitched/display-octave") or 4)


def place_fermatas(plans: list, pages: list, pdf, D: int) -> None:
    """G9: the full-size fermata glyphs replace the readers' ones, on the nearest note or rest of their staff; a caesura
    ("//") goes on the one before it."""
    for _, page, sx, glyphs, full in _pages(pdf, pages):
        mine = _on_page(plans, page)
        for bar in (b for p in mine for g in p.chosen.values() for b in g):
            for n in bar.notes():
                for f in n.findall("notations/fermata"):
                    f.getparent().remove(f)
        for x, y, w, c, size in glyphs:
            if c not in "Uu\"" or size < 0.8 * full:
                continue
            x, y = (x + w / 2) * sx, y * sx
            plan = V._system_of(page, mine, y)
            if plan is None:
                continue
            st = min(plan.system.staves, key=lambda t: max(t.top - y, y - t.bottom, 0))
            gi, g = next((k, g) for k, g in enumerate(plan.system.groups()) if st in g)
            i, staff = V._bar_index(plan, x), g.index(st) + 1
            if gi not in plan.chosen or i is None:
                continue
            bar = plan.chosen[gi][i]
            els = {}
            for on, n in _staff_notes(bar, staff, rests=True):
                els.setdefault(on, n)
            if not els:
                continue
            l, r = plan.xs[i]
            length = B.bar_length(plan.times[i], D) or 4 * D
            at = {on: px for px, on, _ in V._positions(plan, gi, i, g, page, D, staff)}
            for on in els:      # rests: a lone one is centred, else by its time
                at.setdefault(on, (l + r) / 2 if len(els) == 1 else l + (r - l) * (0.08 + 0.9 * on / length))
            if c == '"':
                last = els[max((o for o in els if at[o] < x), default=min(els))]
                etree.SubElement(etree.SubElement(_notations(last), "articulations"), "caesura")
                continue
            on = min(els, key=lambda o: abs(at[o] - x))
            etree.SubElement(_notations(els[on]), "fermata", type="upright" if c == "U" else "inverted")


def arpeggios(pdf_page) -> list[tuple]:
    """(x, top, bottom) of the vertical wavy lines: a column of turned "~", or one glyph with an arrow (Ghost 20C)."""
    cols = [[c["origin"][0], c["origin"][1] - 1.2 * s["size"], c["origin"][1] + 1.2 * s["size"]] for s in SL.text_spans(pdf_page)
            if s["font"].split("+")[-1] == "EngraverTextT" for c in s["chars"] if c["c"] == "J"]
    waves = [(c["origin"][0], c["bbox"][1], c["bbox"][3]) for b in pdf_page.get_text("rawdict")["blocks"] for ln in b.get("lines", []) if abs(ln["dir"][1]) > 0.97
             for s in ln["spans"] if s["font"].split("+")[-1] in ("Maestro", *FONTS) for c in s["chars"] if c["c"] == "~"]
    for x, y0, y1 in sorted(waves, key=lambda w: w[1]):
        col = next((c for c in cols if abs(c[0] - x) < 4 and y0 - c[2] < 3), None)
        if col:
            col[2] = max(col[2], y1)
        else:
            cols.append([x, y0, y1])
    return [tuple(c) for c in cols]


def place_ornaments(plans: list, pages: list, pdf, D: int) -> None:
    """The printed trills and arpeggios replace the readers' ones (singers with a trill: 14 of 19 in Ghost were false);
    no vector book prints a mordent or turn."""
    for p, page, sx, glyphs, _ in _pages(pdf, pages):
        mine = _on_page(plans, page)
        for el in [e for q in mine for g in q.chosen.values() for b in g for n in b.notes()
                   for e in n.iter("trill-mark", "wavy-line", "arpeggiate", "mordent", "inverted-mordent", "turn")]:
            up = el.getparent()
            up.remove(el)
            if up.tag == "ornaments" and not len(up):
                up.getparent().remove(up)
        marks = [(x + w, y, "trill-mark") for x, y, w, c, _ in glyphs if c == "Ÿ"]
        for ax, y0, y1 in arpeggios(p):     # on every chord it stands before
            marks += [(x + w / 2, y, "arpeggiate") for x, y, w, c, size in glyphs
                      if c in SL.HEADS and 0 < x + w / 2 - ax < size and y0 - 5 < y < y1 + 5]
        for x, y, tag in marks:
            x, y = x * sx, y * sx
            plan = V._system_of(page, mine, y)
            if plan is None:
                continue
            st = min(plan.system.staves, key=lambda t: max(t.top - y, y - t.bottom, 0))
            gi, g = next((k, g) for k, g in enumerate(plan.system.groups()) if st in g)
            i = V._bar_index(plan, x)
            pos = V._positions(plan, gi, i, g, page, D, g.index(st) + 1) if gi in plan.chosen and i is not None else []
            near = min(pos, key=lambda q: abs(q[0] - x), default=None)
            if near and abs(near[0] - x) < 3 * st.interline and near[2].find(f"notations//{tag}") is None:
                nt = _notations(near[2])
                etree.SubElement(nt if tag == "arpeggiate" else etree.SubElement(nt, "ornaments"), tag)


def _spell(h, clefs, glyphs, top: float, sp: float, carried: dict, key: dict) -> tuple | None:
    """(step, octave, alter, accidental printed) of a head glyph; `carried` = the bar's accidentals so far."""
    clef = [c for c in clefs if c[0] < h[0]]
    if not clef:
        return None
    d = TOP_LINE[clef[-1][3]] - round((h[1] - top) / (sp / 2))
    step = "CDEFGAB"[d % 7]
    # a head moved to the right of a chord has its accidental left of the chord (16 Utility 40)
    beside = max((g[2] for g in glyphs if g[3] in SL.HEADS and 0 < h[0] - g[0] < 1.3 * g[2] and abs(g[1] - h[1]) < 3 * sp), default=0)
    acc = [a for a in glyphs if a[3] in ACCIDENTALS and abs(a[1] - h[1]) < 0.3 * sp and 0 < h[0] - a[0] < 3.3 * sp + beside]
    if acc:
        carried[d] = ACCIDENTALS[max(acc)[3]]
    return step, d // 7, carried.get(d, key.get(step, 0)), bool(acc)


def _key_alters(fifths: int) -> dict:
    return {s: 1 for s in SHARPS[:max(fifths, 0)]} | {s: -1 for s in FLATS[:max(-fifths, 0)]}


def place_pitches(plans: list, pages: list, pdf) -> int:
    """G4: on two-staff groups the head glyphs correct the pitches, never the number of notes: only where the
    staff bar has as many onsets as the page has head columns and the chord as many heads. Returns the count."""
    n_fixed, keys = 0, {}
    for p, page, sx, glyphs, full in _pages(pdf, pages):
        staves = SL._staves(SL._drawings(p)[0])
        by_staff: dict = {}
        for g in sorted(glyphs) if staves else ():
            st = min(range(len(staves)), key=lambda k: max(staves[k][0] - g[1], g[1] - staves[k][4], 0))
            by_staff.setdefault(st, []).append(g)
        for plan in sorted(_on_page(plans, page), key=lambda q: q.system.top):
            for gi, bars in plan.chosen.items():
                group = plan.system.groups()[gi]
                if len(group) != 2:
                    continue
                start = keys.get(plan.system.logical[gi], 0)
                for staff, st in enumerate(group, 1):
                    k = next((k for k, v in enumerate(staves) if abs(v[0] * sx - st.top) < st.interline), None)
                    if k is None:
                        continue
                    top, bottom = staves[k][0], staves[k][4]
                    n_fixed += _staff_pitches(plan, bars, staff, by_staff.get(k, []), top, (bottom - top) / 4,
                                              sx, full, start)
                for bar in bars:
                    if bar.key is not None:
                        keys[plan.system.logical[gi]] = int(bar.key)
    return n_fixed


def _staff_pitches(plan, bars, staff, glyphs, top, sp, sx, full, fifths) -> int:
    full = max((g[4] for g in glyphs if g[3] in SL.HEADS), default=full)    # a piano staff can be small as a whole
    clefs = [g for g in glyphs if g[3] in TOP_LINE and g[4] > 0.5 * full and top - 2 < g[1] < top + 4 * sp + 2]
    cols: list[list] = []
    for h in (g for g in glyphs if g[3] in SL.HEADS and g[4] >= 0.8 * full):
        if cols and h[0] - cols[-1][0][0] <= 1.1 * h[2]:
            cols[-1].append(h)
        else:
            cols.append([h])
    n = 0
    for i, bar in enumerate(bars):
        fifths = int(bar.key) if bar.key is not None else fifths
        here = [c for c in cols if plan.xs[i][0] <= c[0][0] * sx < plan.xs[i][1]]
        onsets: dict[int, list] = {}
        for on, note in _staff_notes(bar, staff):
            if note.find("pitch") is not None:
                onsets.setdefault(on, []).append(note)
        if len(onsets) != len(here):
            continue
        carried: dict = {}
        for col, on in zip(here, sorted(onsets)):
            heads = sorted(col, key=lambda h: -h[1])
            want = [_spell(h, clefs, glyphs, top, sp, carried, _key_alters(fifths)) for h in heads]
            have = sorted(onsets[on], key=lambda x: (_pitch(x)[1] * 7 + "CDEFGAB".index(_pitch(x)[0]), _pitch(x)[2]))
            if None in want or len(set(want)) != len(have) or len(want) != len(have):
                continue
            for (step, octave, alter, printed), note in zip(want, have):
                old = _pitch(note)
                if old[:2] == (step, octave) and (not printed or old[2] == alter):
                    continue
                pt = note.find("pitch")
                for el in list(pt) + note.findall("accidental"):
                    el.getparent().remove(el)
                etree.SubElement(pt, "step").text = step
                if alter:
                    etree.SubElement(pt, "alter").text = str(alter)
                etree.SubElement(pt, "octave").text = str(octave)
                n += 1
    return n


def _pitch(note) -> tuple[str, int, int]:
    pt = note.find("pitch")
    return pt.findtext("step"), int(pt.findtext("octave")), int(float(pt.findtext("alter") or 0))


def match_columns(plan, gi: int, i: int, staff: int, events: list, onsets, page) -> list[tuple]:
    """G8: (event, onset) by x for a bar whose onsets and printed head columns differ in number."""
    g = plan.system.groups()[gi]
    il = g[0].interline
    left = {on: x for x, on, _ in V._positions(plan, gi, i, g, page, 0, staff) if on in onsets}
    out = []
    for ev in events:
        on = min(left, key=lambda o: abs(left[o] - 0.6 * il - ev.x), default=None)      # head centre -> left edge
        if on is not None and abs(left[on] - 0.6 * il - ev.x) < 1.2 * il:
            out.append((ev, on))
            del left[on]
    return out


def chord_onset(plan, gi: int, i: int, staff: int, x: float, page, D: int) -> int | None:
    """G10: onset of the note column whose left edge is nearest to a chord symbol's; the bar start counts too."""
    g = plan.system.groups()[gi]
    il = g[0].interline
    at = {on: px - 0.6 * il for px, on, _ in V._positions(plan, gi, i, g, page, D, staff if len(g) == 1 else None)}
    if not at:
        return None
    at.setdefault(0, plan.xs[i][0] + 1.5 * il)
    return min(at, key=lambda on: abs(at[on] - x))
