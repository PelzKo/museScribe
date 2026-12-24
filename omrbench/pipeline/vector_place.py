"""What a vector page prints exactly, placed on the bars the readers gave (Ghost; IMPROVEMENTS G1-G10):
double barlines, fermatas, pitches of two-staff parts, slur ends, the beat under a chord symbol.
Only for pages set in EngraverFontSet: other music fonts have other glyph codes and line widths."""
from __future__ import annotations

from lxml import etree

from . import bars as B
from . import vector as SL
from . import vocal as V

FONT = "EngraverFontSet"
TOP_LINE = {"&": 38, "?": 26}           # clef glyph -> diatonic number (C0 = 0) of the top staff line: F5, A3
ACCIDENTALS = {"b": -1, "#": 1, "n": 0}
SHARPS, FLATS = "FCGDAEB", "BEADGCF"


def _pages(pdf, pages: list):
    """(pymupdf page, layout page, pixels per point, [(x, baseline y, width, char, size)], head size)"""
    import pymupdf as fitz

    from ..pdfkind import classify_page
    from ..rasterize import FITZ_LOCK
    with FITZ_LOCK, fitz.open(pdf) as doc:
        for i, p in enumerate(doc):
            if i >= len(pages) or not any(f[3].split("+")[-1] == FONT for f in p.get_fonts()) \
                    or classify_page(p, i + 1).kind != "vector":
                continue
            spans = [s for b in p.get_text("rawdict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"]
                     if s["font"].split("+")[-1] == FONT]
            glyphs = [(c["bbox"][0], c["origin"][1], c["bbox"][2] - c["bbox"][0], c["c"], s["size"])
                      for s in spans for c in s["chars"]]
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


def place_doubles(plans: list, pages: list, pdf) -> None:
    """G5: the printed double barlines replace the readers' ones; `share_barlines` still votes."""
    for p, page, sx, _, _ in _pages(pdf, pages):
        thin = [(it[1].x, min(it[1].y, it[2].y), max(it[1].y, it[2].y)) for d in p.get_drawings()
                if d["type"] == "s" and (d.get("width") or 0) < 0.5
                for it in d["items"] if it[0] == "l" and abs(it[1].x - it[2].x) < 0.1]
        mine = _on_page(plans, page)
        for plan in mine:
            for bar in (b for g in plan.chosen.values() for b in g):
                bar.barlines = bar.barlines - {"double"}
        for st in SL._staves(SL._drawings(p)[0]):
            hit = next(((plan, gi, s) for plan in mine for gi, g in enumerate(plan.system.groups()) for s in g
                        if gi in plan.chosen and abs(s.top - st[0] * sx) < s.interline), None)
            if hit is None:
                continue
            plan, gi, s = hit
            for x in double_lines(thin, st[0], st[4]):
                i = min(range(plan.n), key=lambda i: abs(plan.xs[i][1] - x * sx))
                if abs(plan.xs[i][1] - x * sx) < 2 * s.interline:
                    plan.chosen[gi][i].barlines = plan.chosen[gi][i].barlines | {"double"}


def place_fermatas(plans: list, pages: list, pdf, D: int) -> None:
    """G9: the full-size fermata glyphs replace the readers' ones, on the nearest note or rest of their staff."""
    for _, page, sx, glyphs, full in _pages(pdf, pages):
        mine = _on_page(plans, page)
        for bar in (b for p in mine for g in p.chosen.values() for b in g):
            for n in bar.notes():
                for f in n.findall("notations/fermata"):
                    f.getparent().remove(f)
        for x, y, w, c, size in glyphs:
            if c not in "Uu" or size < 0.8 * full:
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
            on = min(els, key=lambda o: abs(at[o] - x))
            etree.SubElement(_notations(els[on]), "fermata", type="upright" if c == "U" else "inverted")


def _spell(h, clefs, glyphs, top: float, sp: float, carried: dict, key: dict) -> tuple | None:
    """(step, octave, alter, accidental printed) of a head glyph; `carried` = the bar's accidentals so far."""
    clef = [c for c in clefs if c[0] < h[0]]
    if not clef:
        return None
    d = TOP_LINE[clef[-1][3]] - round((h[1] - top) / (sp / 2))
    step = "CDEFGAB"[d % 7]
    acc = [a for a in glyphs if a[3] in ACCIDENTALS and abs(a[1] - h[1]) < 0.3 * sp and 0 < h[0] - a[0] < 3.3 * sp]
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


def close_slurs(curves: list[tuple], notes: dict) -> int:
    """G7: a slur start without a stop gets it where its printed curve ends. curves: (key of the start column,
    key of the end column); notes: column key -> its notes. A note that already ends a slur is left alone."""
    n = 0
    for a, b in curves:
        starts = [s for x in notes.get(a, ()) for s in x.findall("notations/slur[@type='start']")]
        if not starts or b not in notes or any(x.find("notations/slur[@type='stop']") is not None for x in notes[b]):
            continue
        _notations(notes[b][0]).append(etree.Element("slur", type="stop", number=starts[0].get("number") or "1"))
        n += 1
    return n


def chord_onset(plan, gi: int, i: int, staff: int, x: float, page, D: int) -> int | None:
    """G10: onset of the note column whose left edge is nearest to a chord symbol's; the bar start counts too."""
    g = plan.system.groups()[gi]
    il = g[0].interline
    at = {on: px - 0.6 * il for px, on, _ in V._positions(plan, gi, i, g, page, D, staff if len(g) == 1 else None)}
    if not at:
        return None
    at.setdefault(0, plan.xs[i][0] + 1.5 * il)
    return min(at, key=lambda on: abs(at[on] - x))
