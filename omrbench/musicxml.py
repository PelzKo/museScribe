"""MusicXML I/O and event extraction shared by all metrics.

Everything works on `score-partwise` lxml trees. `.mxl` containers and timewise
files are normalised on load.
"""
from __future__ import annotations

import copy
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from lxml import etree

MUSICXML_SUFFIXES = (".musicxml", ".xml", ".mxl")

_PARSER = etree.XMLParser(remove_blank_text=True, recover=True, resolve_entities=False,
                          no_network=True, huge_tree=True)


def load(path: Path) -> etree._Element:
    """Return the <score-partwise> root of a .musicxml/.xml/.mxl file."""
    path = Path(path)
    if path.suffix.lower() == ".mxl":
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            inner = None
            if "META-INF/container.xml" in names:
                c = etree.fromstring(z.read("META-INF/container.xml"), _PARSER)
                rf = c.find(".//{*}rootfile")
                if rf is not None:
                    inner = rf.get("full-path")
            if inner is None:
                inner = next(n for n in names
                             if n.endswith((".xml", ".musicxml")) and not n.startswith("META-INF"))
            data = z.read(inner)
    else:
        data = path.read_bytes()
    root = etree.fromstring(data, _PARSER)
    _strip_ns(root)
    if root.tag == "score-timewise":
        root = _timewise_to_partwise(root)
    if root.tag != "score-partwise":
        raise ValueError(f"{path}: not a MusicXML score (root <{root.tag}>)")
    return root


def write(root: etree._Element, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doctype = ('<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
               '"http://www.musicxml.org/dtds/partwise.dtd">')
    tmp = path.with_name(path.name + ".tmp")    # atomic: a crash never leaves a truncated score
    tmp.write_bytes(etree.tostring(root, xml_declaration=True, encoding="UTF-8",
                                   doctype=doctype, pretty_print=True))
    tmp.replace(path)


def _strip_ns(root: etree._Element) -> None:
    for el in root.iter():
        if isinstance(el.tag, str) and el.tag.startswith("{"):
            el.tag = el.tag.split("}", 1)[1]


def _timewise_to_partwise(tw: etree._Element) -> etree._Element:
    pw = etree.Element("score-partwise", version=tw.get("version", "4.0"))
    for child in tw:
        if child.tag != "measure":
            pw.append(copy.deepcopy(child))
    parts: dict[str, etree._Element] = {}
    for sp in tw.iterfind("part-list/score-part"):
        parts[sp.get("id")] = etree.SubElement(pw, "part", id=sp.get("id"))
    for m in tw.iterfind("measure"):
        for p in m.iterfind("part"):
            if p.get("id") not in parts:
                parts[p.get("id")] = etree.SubElement(pw, "part", id=p.get("id"))
            dst = parts[p.get("id")]
            nm = etree.SubElement(dst, "measure", dict(m.attrib))
            for c in p:
                nm.append(copy.deepcopy(c))
    return pw


def merge_pages(roots: list[etree._Element]) -> etree._Element:
    """Concatenate per-page scores (homr/oemer output) into one score.

    Parts are matched by index. Pages with more parts than the first page add new
    parts padded with nothing (they simply start later). Measures are renumbered.
    """
    if not roots:
        raise ValueError("no pages to merge")
    out = copy.deepcopy(roots[0])
    out_parts = out.findall("part")
    part_list = out.find("part-list")
    for page in roots[1:]:
        for i, p in enumerate(page.findall("part")):
            if i >= len(out_parts):
                new_id = f"P{len(out_parts) + 1}"
                sp = page.findall("part-list/score-part")
                if part_list is not None and i < len(sp):
                    sp_copy = copy.deepcopy(sp[i])
                    sp_copy.set("id", new_id)
                    part_list.append(sp_copy)
                np_ = etree.SubElement(out, "part", id=new_id)
                out_parts.append(np_)
            dst = out_parts[i]
            for m in p.findall("measure"):
                dst.append(copy.deepcopy(m))
    for p in out_parts:
        for n, m in enumerate(p.findall("measure"), start=1):
            m.set("number", str(n))
    return out


def _rename_ids(el: etree._Element, old: str, new: str) -> None:
    for e in el.iter():
        v = e.get("id")
        if v is not None and (v == old or v.startswith(old + "-")):
            e.set("id", new + v[len(old):])


def merge_parts(roots: list[etree._Element], order: list[int] | None = None) -> etree._Element:
    """Stack the parts of several scores (e.g. per-instrument GT exports) into one score.

    Header (work, identification, defaults) comes from the first score. Part ids are
    renumbered P1..Pn in the given order. System text (tempo, rall. ...; MuseScore marks
    it system="only-top"/"also-top" and repeats it in every part export) is kept only in
    the first part, as printed. `order`: indices into all parts in input order (the stacking order).
    """
    if not roots:
        raise ValueError("no scores to merge")
    out = copy.deepcopy(roots[0])
    part_list = out.find("part-list")
    for el in list(part_list) + out.findall("part"):
        el.getparent().remove(el)
    entries = []
    for r in roots:
        parts = {p.get("id"): p for p in r.findall("part")}
        entries += [(sp, parts[sp.get("id")]) for sp in r.iterfind("part-list/score-part")]
    k = 0
    for i in order if order is not None else range(len(entries)):
        sp, part = entries[i]
        old = sp.get("id")
        k += 1
        new = f"P{k}"
        sp, part = copy.deepcopy(sp), copy.deepcopy(part)
        _rename_ids(sp, old, new)
        _rename_ids(part, old, new)
        if k > 1:
            for d in part.findall("measure/direction"):
                if d.get("system") in ("only-top", "also-top"):
                    d.getparent().remove(d)
        part_list.append(sp)
        out.append(part)
    return out


def _bar_rest(duration: int | str, staff: int, staves: int) -> etree._Element:
    n = etree.Element("note")
    etree.SubElement(n, "rest", measure="yes")
    etree.SubElement(n, "duration").text = str(duration)
    etree.SubElement(n, "voice").text = str(4 * staff - 3)
    if staves > 1:
        etree.SubElement(n, "staff").text = str(staff)
    return n


def pad_parts(score: etree._Element) -> int:
    """Parts with fewer bars than the longest one get rest bars at the end: MuseScore calls a score with
    parts of different length corrupt. Returns the number of bars added."""
    parts = {p: p.findall("measure") for p in score.findall("part")}
    longest = max(parts.values(), key=len, default=[])
    times, beats = [], Fraction(4)
    for m in longest:
        t = m.find("attributes/time")
        if t is not None and t.findtext("beats") and t.findtext("beat-type"):
            beats = sum(Fraction(b) for b in t.findtext("beats").split("+")) * 4 / Fraction(t.findtext("beat-type"))
        times.append((t, beats))
    added, ends = 0, Counter()
    for ms in parts.values():
        ends.update(ms[-1].xpath("barline[@location='right'][not(repeat)]/bar-style/text()") if ms else [])
    for p, ms in parts.items():
        D = int(next((d.text for m in reversed(ms) for d in m.findall("attributes/divisions")), "1"))
        staves = int(p.findtext("measure/attributes/staves") or 1)
        for i in range(len(ms), len(longest)):
            m = etree.SubElement(p, "measure", number=longest[i].get("number", str(i + 1)))
            t, beats = times[i]
            if t is not None:
                etree.SubElement(m, "attributes").append(copy.deepcopy(t))
            dur = str(int(beats * D))
            for s in range(1, staves + 1):
                if s > 1:
                    etree.SubElement(etree.SubElement(m, "backup"), "duration").text = dur
                m.append(_bar_rest(dur, s, staves))
            added += 1
    if added and ends:                             # the song ends where the longest part does
        for p, ms in parts.items():
            last = p.findall("measure")[-1]
            if ms and ms[-1] is not last:
                for bl in ms[-1].xpath("barline[@location='right'][not(repeat)]"):
                    ms[-1].remove(bl)
            if last.find("barline[@location='right']") is None:
                bl = etree.SubElement(last, "barline", location="right")
                etree.SubElement(bl, "bar-style").text = ends.most_common(1)[0][0]
    return added


def settle_rests(score: etree._Element) -> tuple[int, int]:
    """Rests as MuseScore should show them: no stored height (it becomes an offset), and a visible whole-bar rest where
    a staff shows nothing (MuseScore would fill it with an invisible one). A bar that is only partly filled stays: a
    note may be missing there. Returns (heights removed, bars given a rest)."""
    heights = shown = 0
    for r in score.iter("rest"):
        heights += r.find("display-step") is not None
        for el in r.xpath("display-step | display-octave"):
            r.remove(el)
    parts = []                                     # [(staves, [(measure, divisions, end of its content, time)])]
    longest: dict[int, Fraction] = {}              # MuseScore's bar is as long as its longest part
    for p in score.findall("part"):
        D, beats, bars = 1, Fraction(4), []
        for i, m in enumerate(p.findall("measure")):
            pos = end = 0
            for el in m:
                if el.tag == "attributes":
                    D = int(el.findtext("divisions") or D)
                    if (t := el.find("time[beats]")) is not None:
                        beats = sum(Fraction(b) for b in t.findtext("beats").split("+")) * 4 / int(t.findtext("beat-type"))
                elif el.tag in ("backup", "forward") or el.tag == "note" and el.find("chord") is None:
                    pos += int(el.findtext("duration") or 0) * (-1 if el.tag == "backup" else 1)
                    end = max(end, pos)
            bars.append((m, D, pos, beats))
            longest[i] = max(longest.get(i, Fraction(0)), Fraction(end, D))
        parts.append((int(p.findtext("measure/attributes/staves") or 1), bars))
    for staves, bars in parts:
        for i, (m, D, pos, beats) in enumerate(bars):
            full = int((longest[i] or beats) * D)
            for s in range(1, staves + 1):
                notes = [n for n in m.findall("note") if (n.findtext("staff") or "1") == str(s)]
                if any(n.find("rest") is None or n.get("print-object") != "no" and n.find("rest").get("measure") != "yes"
                       for n in notes):
                    continue
                if len(notes) == 1 and len(m.findall("note")) == 1 and m.find("backup") is None and m.find("forward") is None:
                    n = notes[0]                   # the bar's only event: shown, as long as the bar
                    if n.get("print-object") == "no" or n.findtext("duration") != str(full):
                        n.attrib.pop("print-object", None)
                        n.find("rest").set("measure", "yes")
                        n.find("duration").text = str(full)
                        for el in n.xpath("type | dot"):
                            n.remove(el)
                        pos = full
                        shown += 1
                elif notes:
                    shown += any(n.attrib.pop("print-object", None) for n in notes)
                elif m.find("attributes/measure-style") is None:
                    last = m.find("barline[@location='right']")
                    at = len(m) if last is None else m.index(last)
                    if pos:
                        b = etree.Element("backup")
                        etree.SubElement(b, "duration").text = str(pos)
                        m.insert(at, b)
                        at += 1
                    m.insert(at, _bar_rest(full, s, staves))
                    pos = full
                    shown += 1
    return heights, shown


PLAY_WORDS = re.compile(r"pizz|arco|gedämpft|offen|\bdiv|unis|\bsul\b|solo|tutti|sord|col legno|harm|^zu ", re.I)
# R41: words that are no part label even when only one book prints them
_KEEP_WORDS = re.compile(r"mute|open|loco|8va|8vb|15ma|\bsim|^\W*to |cresc|dim|espr|dolce", re.I)
KEEP_DIRECTIONS = {"rehearsal", "segno", "coda", "octave-shift"}


def slurs_to_ties(root: etree._Element) -> int:
    """A slur from a note to the next note of the same pitch (same staff and voice) is a tie (truth
    convention, user 2026-10-16: a slur only joins different pitches). Returns how many were turned."""
    turned = 0
    for part in root.iter("part"):
        last: dict[tuple, etree._Element] = {}
        for n in part.iter("note"):
            key = (n.findtext("staff") or "1", n.findtext("voice") or "1")
            if n.find("rest") is not None:
                last.pop(key, None)     # a rest between two notes: no tie across it
                continue
            if n.find("chord") is not None or n.find("grace") is not None:
                continue
            a, last[key] = last.get(key), n
            p, q = (x.find("pitch") if x is not None else None for x in (a, n))
            if p is None or q is None or [p.findtext(k) or "0" for k in ("step", "alter", "octave")] != \
                    [q.findtext(k) or "0" for k in ("step", "alter", "octave")]:
                continue
            for s in a.findall("notations/slur[@type='start']"):
                stop = n.find(f"notations/slur[@type='stop'][@number='{s.get('number', '1')}']")
                if stop is None and s.get("number") is None:
                    stop = n.find("notations/slur[@type='stop']")
                if stop is None:
                    continue
                if a.find("notations/tied[@type='start']") is not None:     # the tie is there already
                    for sl in (s, stop):
                        sl.getparent().remove(sl)
                    _add_tie(n, "stop")
                    turned += 1
                    break
                for el, typ, sl in ((a, "start", s), (n, "stop", stop)):
                    nt = sl.getparent()
                    nt.replace(sl, etree.Element("tied", type=typ))
                    tie = etree.Element("tie", type=typ)
                    anchor = el.find("duration")
                    if anchor is not None:
                        anchor.addnext(tie)
                turned += 1
                break
    return turned


def drop_duplicate_curves(root: etree._Element) -> int:
    """Two slurs joining the same two notes, or a second tie start / stop on one note: keep one
    (MuseScore keeps both; they come from merging readers, user 2026-11-01). Returns the count dropped."""
    dropped = 0
    for part in root.iter("part"):
        open_: dict[str, tuple] = {}
        pairs: set[tuple[int, int]] = set()     # note positions (id() of lxml proxies gets reused)
        for i, n in enumerate(part.iter("note")):
            for kind in ("tied", "tie"):
                for typ in ("start", "stop"):
                    for extra in n.findall(f".//{kind}[@type='{typ}']")[1:]:
                        extra.getparent().remove(extra)
                        dropped += kind == "tied"
            for sl in n.findall("notations/slur"):
                num = sl.get("number", "1")
                if sl.get("type") == "start":
                    open_[num] = (i, sl)
                elif sl.get("type") == "stop" and num in open_:
                    a, start = open_.pop(num)
                    if (a, i) in pairs:
                        start.getparent().remove(start)
                        sl.getparent().remove(sl)
                        dropped += 1
                    else:
                        pairs.add((a, i))
                elif sl.get("type") == "stop":      # its start was dropped
                    sl.getparent().remove(sl)
        for nt in [x for x in part.iter("notations") if not len(x)]:
            nt.getparent().remove(nt)
    return dropped


def drop_long_curves(root: etree._Element, tie_bars: int = 1, slur_bars: int = 5) -> int:
    """A tie ends in the same or the next bar, a slur at most 5 bars after its start (user
    2026-11-09): a longer one is a misread pairing, both ends go. A tie whose next bar holds its
    pitch in another voice of the staff stays (a voice change; the truth ties it). Returns the count dropped."""
    dropped = 0
    for part in root.iter("part"):
        ties: dict[tuple, tuple] = {}
        slurs: dict[str, tuple] = {}
        ms = part.findall("measure")
        held = [{(n.findtext("staff"), _pitch_key(n)) for n in m.iter("note")} for m in ms]
        for mi, m in enumerate(ms):
            for n in m.iter("note"):
                key = (n.findtext("voice"), n.findtext("staff"), _pitch_key(n))
                for t in n.findall("notations/tied"):
                    if t.get("type") == "stop" and key in ties:
                        a, start = ties.pop(key)
                        if mi - a > tie_bars and (key[1], key[2]) not in held[a + 1]:
                            for el, typ in ((start, "start"), (n, "stop")):
                                for x in el.findall(f"tie[@type='{typ}']") + el.findall(f"notations/tied[@type='{typ}']"):
                                    x.getparent().remove(x)
                            dropped += 1
                    elif t.get("type") == "start":
                        ties[key] = (mi, n)
                for sl in n.findall("notations/slur"):
                    num = sl.get("number", "1")
                    if sl.get("type") == "start":
                        slurs[num] = (mi, sl)
                    elif sl.get("type") == "stop" and num in slurs:
                        a, start = slurs.pop(num)
                        # R65: a curve to / from a rest is no slur (bass l.v. curves; the truths have none)
                        if mi - a > slur_bars or n.find("rest") is not None or start.getparent().getparent().find("rest") is not None:
                            start.getparent().remove(start)
                            sl.getparent().remove(sl)
                            dropped += 1
        for nt in [x for x in part.iter("notations") if not len(x)]:
            nt.getparent().remove(nt)
    return dropped


def _pitch_key(n: etree._Element) -> tuple:
    p = n.find("pitch")
    return tuple(p.findtext(k) or "0" for k in ("step", "alter", "octave")) if p is not None else ()


def _add_tie(n: etree._Element, typ: str) -> None:
    if n.find(f"notations/tied[@type='{typ}']") is not None:
        return
    nt = n.find("notations")
    if nt is None:
        nt = etree.SubElement(n, "notations")
    nt.append(etree.Element("tied", type=typ))
    anchor = (n.findall("tie") or n.findall("duration") or [None])[-1]
    if anchor is not None:
        anchor.addnext(etree.Element("tie", type=typ))


def tie_held_chords(root: etree._Element) -> int:
    """A chord tied to the next chord of exactly the same pitches (same staff and voice) gets a tie
    on every note: a reader often ties only one, and the untied notes would be played again (user
    2026-10-18). Returns how many ties were added."""
    added = 0
    for part in root.iter("part"):
        for chords in _chords(part).values():
            for a, b in zip(chords, chords[1:]):
                if len(a) < 2 or any(x.find("rest") is not None for x in a + b) \
                        or not any(x.find("notations/tied[@type='start']") is not None for x in a):
                    continue
                pa = sorted(map(_pitch_key, a))
                if pa != sorted(map(_pitch_key, b)) or len(set(pa)) != len(pa):
                    continue
                by_pitch = {_pitch_key(x): x for x in b}
                for x in a:
                    if x.find("notations/tied[@type='start']") is None:
                        _add_tie(x, "start")
                        _add_tie(by_pitch[_pitch_key(x)], "stop")
                        added += 1
    return added


def _chords(part: etree._Element) -> dict[tuple, list[list]]:
    """(staff, voice) -> its chords (lists of notes, rests included) in order, graces left out."""
    seq: dict[tuple, list[list]] = {}
    for n in part.iter("note"):
        if n.find("grace") is not None:
            continue
        key = (n.findtext("staff") or "1", n.findtext("voice") or "1")
        if n.find("chord") is not None and seq.get(key):
            seq[key][-1].append(n)
        else:
            seq.setdefault(key, []).append([n])
    return seq


def close_ties(root: etree._Element) -> int:
    """A tie start gets its stop on the next note of the same pitch: in the next chord of its staff and
    voice (lost over a system break, or a start added from the vector curves), else in any voice of the
    staff within the bar after it. Returns the count."""
    added = 0
    for part in root.iter("part"):
        for chords in _chords(part).values():
            for a, b in zip(chords, chords[1:]):
                for x in a:
                    if x.find("notations/tied[@type='start']") is None or x.find("pitch") is None:
                        continue
                    y = next((y for y in b if _pitch_key(y) == _pitch_key(x)), None)
                    if y is not None and y.find("notations/tied[@type='stop']") is None:
                        _add_tie(y, "stop")
                        added += 1
        measures = part.findall("measure")
        for m, after in zip(measures, measures[1:]):
            for x in m.findall("note"):
                if x.find("notations/tied[@type='start']") is None or x.find("pitch") is None:
                    continue
                same = [y for y in [*x.itersiblings("note"), *after.findall("note")] if y.find("grace") is None
                        and y.find("pitch") is not None and _pitch_key(y) == _pitch_key(x)
                        and (y.findtext("staff") or "1") == (x.findtext("staff") or "1")]
                if same and same[0].find("notations/tied[@type='stop']") is None:
                    _add_tie(same[0], "stop")
                    added += 1
    return added


def slash_flams(root: etree._Element, pitched: bool = False) -> int:
    """A single grace note on a percussion staff is a flam, printed with a slash the readers do not report;
    two or more in a row (a drag) are beamed and have none. `pitched`: single eighth graces of the other staves too
    (scanned books: 149 of 150 in the truths of Anastasia have the slash). Returns how many got it."""
    n = 0
    for m in root.iter("measure"):
        voices: dict[str, list] = {}
        for el in m.findall("note"):
            if el.find("chord") is None:
                voices.setdefault(el.findtext("voice", "1"), []).append(el)
        for notes in voices.values():
            graces = [False] + [el.find("grace") is not None for el in notes] + [False]
            for i, el in enumerate(notes, 1):
                if graces[i - 1:i + 2] == [False, True, False] and el.find("grace").get("slash") != "yes" and (
                        el.find("unpitched") is not None or pitched and el.findtext("type") == "eighth"):
                    el.find("grace").set("slash", "yes")
                    n += 1
    return n


def join_sextuplets(root: etree._Element) -> int:
    """Two sixteenth triplets on one quarter beat become one sextuplet: the truths of both shows never write the two
    triplets. Returns how many were joined."""
    n = 0
    for part in root.findall("part"):
        quarters, measures = True, part.findall("measure")
        rows: dict[tuple, list] = {}
        for bi, pos, el in _starts(part):
            rows.setdefault((bi, el.findtext("staff", "1"), el.findtext("voice", "1")), []).append((pos, el))
        for bi, m in enumerate(measures):
            if beat := m.findtext("attributes/time/beat-type"):
                quarters = beat in ("2", "4")
            for row in [r for k, r in rows.items() if k[0] == bi] if quarters else []:
                starts = [(pos, el) for pos, el in row if el.find("notations/tuplet[@type='start']") is not None
                          and _ratio(el) == ("3", "2", "16th")]
                for (a, _), (b, second) in zip(starts, starts[1:]):
                    if a.denominator != 1 or b != a + Fraction(1, 2):
                        continue
                    group = [(pos, el) for pos, el in row if a <= pos < a + 1]
                    if any(el.find("time-modification") is None for _, el in group):
                        continue
                    for pos, el in group:
                        for note in [el, *_chord_notes(el)]:
                            note.find("time-modification/actual-notes").text = "6"
                            note.find("time-modification/normal-notes").text = "4"
                        for tup in el.findall("notations/tuplet"):
                            if tup.get("type") == ("stop" if pos < b else "start"):
                                tup.getparent().remove(tup)
                    n += 1
    return n


def _ratio(note) -> tuple:
    mod = note.find("time-modification")
    return mod is not None and (mod.findtext("actual-notes"), mod.findtext("normal-notes"),
                                mod.findtext("normal-type") or note.findtext("type"))


def _chord_notes(note):
    """The other notes of the chord that `note` starts."""
    for el in note.itersiblings("note"):
        if el.find("chord") is None:
            return
        yield el


def _starts(part: etree._Element):
    """(bar index, onset in quarters, note) for every first note of a chord and every rest."""
    div = 1
    for bi, m in enumerate(part.findall("measure")):
        pos = Fraction(0)
        for el in m:
            if el.tag == "attributes" and el.findtext("divisions"):
                div = int(el.findtext("divisions"))
            elif el.tag in ("backup", "forward"):
                d = Fraction(int(el.findtext("duration") or 0), div)
                pos += d if el.tag == "forward" else -d
            elif el.tag == "note" and el.find("grace") is None:
                if el.find("chord") is not None:
                    continue
                yield bi, pos, el
                pos += Fraction(int(el.findtext("duration") or 0), div)


def dedup_lyrics(parts: list[etree._Element]) -> int:
    """A syllable several singers have at the same time stays in the uppermost staff only (house rule, user 2026-12-25;
    the truth of Anastasia 4 does it syllable by syllable). `parts` from the top down. Returns syllables removed."""
    seen: set[tuple] = set()
    removed = 0
    for p in parts:
        mine = [((bi, pos, " ".join(_norm_text(t.text or "") for t in n.iterfind("lyric/text"))), n)
                for bi, pos, n in _starts(p) if n.find("lyric") is not None]
        for key, n in mine:
            if key in seen:
                for ly in n.findall("lyric"):
                    n.remove(ly)
                removed += 1
        seen |= {k for k, _ in mine}
    return removed


def _sung_marks(part: etree._Element) -> dict[tuple, list]:
    """(bar, beat, what) -> elements of the dynamics, words and hairpins (a hairpin with its end) of a singer."""
    out: dict[tuple, list] = {}
    opened: dict[str, tuple] = {}
    div = 1
    for bi, m in enumerate(part.findall("measure")):
        pos = Fraction(0)
        for el in m:
            if el.tag == "attributes" and el.findtext("divisions"):
                div = int(el.findtext("divisions"))
            elif el.tag in ("backup", "forward") or el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
                d = Fraction(int(el.findtext("duration") or 0), div)
                pos += -d if el.tag == "backup" else d
            elif el.tag == "direction":
                at = pos + Fraction(int(el.findtext("offset") or 0), div)
                for dy in el.iterfind("direction-type/dynamics"):
                    out.setdefault((bi, at, " ".join(_dyn_token(x) for x in dy)), []).append(dy)
                for w in el.iterfind("direction-type/words"):
                    out.setdefault((bi, at, _norm_text(w.text or "")), []).append(w)
                for w in el.iterfind("direction-type/wedge"):
                    if w.get("type") != "stop":
                        opened[w.get("number", "1")] = (bi, at, w)
                    elif w.get("number", "1") in opened:
                        b0, a0, start = opened.pop(w.get("number", "1"))
                        out.setdefault((b0, a0, start.get("type"), bi, at), []).extend([start, w])
    return out


def dedup_sung_marks(upper: list[etree._Element], men: etree._Element) -> int:
    """The men's staff gets a dynamic, hairpin or word only where it differs from the staves above it (user
    2026-12-25). Returns the marks removed."""
    above = {k for p in upper for k in _sung_marks(p)}
    same = [els for k, els in _sung_marks(men).items() if k in above]
    for el in (x for els in same for x in els):
        kind = el.getparent()
        kind.remove(el)
        if not len(kind) and (d := kind.getparent()) is not None:
            d.remove(kind)
            if d.find("direction-type") is None:
                d.getparent().remove(d)
    return len(same)


def share_fermatas(parts: list[etree._Element], bars: int | None = None) -> int:
    """A fermata that at least half of the parts with a note or rest starting at that bar and beat
    have goes onto the others (the readers miss many, mostly over rests; user 2026-10-18). Returns
    how many were added. A note with a fermata loses its staccato. Only parts with the song's bar count `bars` (else the most common one) take
    part: an extra or missing bar would move the fermata."""
    counts = [len(p.findall("measure")) for p in parts]
    common = int(bars) if bars else max(set(counts), key=counts.count, default=0)   # workbook cells are text
    parts = [p for p, c in zip(parts, counts) if c == common]
    have: dict[tuple, int] = {}
    starts = []
    for p in parts:
        s = {}
        for bi, on, el in _starts(p):
            s.setdefault((bi, on), el)
        starts.append(s)
        for k in {k for k, el in s.items() if el.find("notations/fermata") is not None}:
            have[k] = have.get(k, 0) + 1
    added = 0
    for k, n in have.items():
        present = [s[k] for s in starts if k in s]
        if 2 * n < len(present) or len(present) < 2:
            continue
        for el in present:
            if el.find("notations/fermata") is None:
                nt = el.find("notations")
                if nt is None:
                    nt = etree.Element("notations")
                    lyric = el.find("lyric")
                    (lyric.addprevious if lyric is not None else el.append)(nt)
                nt.append(etree.Element("fermata", type="upright"))
                added += 1
    for p in parts:     # the dot of a fermata is read as a staccato
        for _, _, el in _starts(p):
            if el.find("notations/fermata") is not None:
                for dot in el.findall("notations/articulations/staccato"):
                    arts = dot.getparent()
                    arts.remove(dot)
                    if not len(arts):
                        arts.getparent().remove(arts)
    return added


def _lone_marks(m: etree._Element, kind: str) -> list[tuple[str, etree._Element]]:
    """(token, element) of the dynamics (token = the dynamic), fermatas (token "") or words (token = the
    text) in a measure."""
    if kind == "fermata":
        return [("", f) for f in m.iter("fermata")]
    if kind == "words":     # R41: the text token the metric uses; system text, techniques, playing words stay
        out = []
        for d in m.iter("direction"):
            if d.get("system") in ("only-top", "also-top") or d.find("sound") is not None:
                continue
            for dt in d.findall("direction-type"):
                ws = dt.findall("words")
                text = re.sub(r"[\ue000-\uf8ff]", "", "".join(w.text or "" for w in ws))
                if text.strip() and not (PLAY_WORDS.search(text) or _KEEP_WORDS.search(text)):
                    out += [(_norm_text(text), w) for w in ws]
        return out
    return [(_dyn_token(d), d) for dyn in m.iter("dynamics") for d in dyn]


def _agreed(el: etree._Element) -> bool:
    """D9: two readers agreed on this dynamic (`pipeline.assemble.reader_agreement`)."""
    d = next(el.iterancestors("direction"), None)
    return d is not None and d.get("omrbench-agree") is not None


def strip_internal_attrs(root: etree._Element) -> None:
    """Remove the pipeline's working attributes (omrbench-*) before the files are final."""
    for d in root.iter("direction", "part"):
        for k in [k for k in d.attrib if k.startswith("omrbench-")]:
            del d.attrib[k]


def drop_lone_marks(books: list[list[etree._Element]], kind: str, playing: int,
                    bars: int | None = None) -> int:
    """R42: a dynamic (`kind` "dynamics": the same one) or fermata ("fermata": any) that no other book
    has in that bar, where at least `playing` books have notes, is almost always made up: removed.
    One vote per book, only parts with the song's bar count; a book read from its vector drawing
    (`omrbench-drawn`) keeps its dynamics and fermatas, they are printed (the truths leave its lone words out too). Returns the marks removed."""
    parts = [p for b in books for p in b]
    counts = [len(p.findall("measure")) for p in parts]
    common = int(bars) if bars else max(set(counts), key=counts.count, default=0)
    has: dict[tuple[int, str], int] = {}
    plays: dict[int, int] = {}
    for b in books:
        mine, notes = set(), set()
        for p in [p for p in b if len(p.findall("measure")) == common]:
            for i, m in enumerate(p.findall("measure")):
                mine |= {(i, t) for t, _ in _lone_marks(m, kind)}
                if any(n.find("rest") is None for n in m.iter("note")):
                    notes.add(i)
        for k in mine:
            has[k] = has.get(k, 0) + 1
        for i in notes:
            plays[i] = plays.get(i, 0) + 1
    removed = 0
    for p, c in zip(parts, counts):
        if c != common or kind != "words" and p.get("omrbench-drawn"):
            continue
        for i, m in enumerate(p.findall("measure")):
            if plays.get(i, 0) < playing:
                continue
            for t, el in _lone_marks(m, kind):
                if has.get((i, t), 0) > 1 or (kind == "dynamics" and _agreed(el)):
                    continue
                parent = el.getparent()
                parent.remove(el)
                removed += 1
                # an emptied <dynamics> / <notations> / direction goes too
                while parent is not None and not len(parent) and parent.tag in ("dynamics", "notations",
                                                                              "direction-type", "direction"):
                    up = parent.getparent()
                    up.remove(parent)
                    parent = up
                if parent is not None and parent.tag == "direction" and parent.find("direction-type") is None:
                    parent.getparent().remove(parent)
    return removed


def _barline_marks(m: etree._Element) -> set[str]:
    out = set()
    for bl in m.findall("barline"):
        rep = bl.find("repeat")
        if rep is not None:
            out.add("repeat-start" if rep.get("direction") == "forward" else "repeat-end")
        elif bl.findtext("bar-style") == "light-light":
            out.add("double")
    return out


def share_barlines(books: list[list[etree._Element]], bars: int | None = None) -> int:
    """Double barlines and repeat signs by a vote of the song's books (each part read them per bar
    from Audiveris, which misses and invents some). One vote per book (a drum book or the singers of
    a piano reduction are many parts but one page): the marks of its parts with the song's bar count
    `bars` (else the most common count). A mark 40 % of the voting books have goes into
    every part with that count, the others are removed; parts with another bar count lose theirs
    (their bars are shifted). Fewer than two voting books: no vote, the voters keep their marks as
    read (user 2026-11-10). Returns the marks written."""
    parts = [p for b in books for p in b]
    counts = [len(p.findall("measure")) for p in parts]
    common = int(bars) if bars else max(set(counts), key=counts.count, default=0)   # workbook cells are text
    voters = [p for p, c in zip(parts, counts) if c == common]
    votes: dict[tuple[int, str], int] = {}
    nbooks, sets = 0, []
    for b in books:
        mine = set()
        sets.append(mine)
        for p in [p for p in b if p in voters]:
            ms = p.findall("measure")
            mine |= {(i, mark) for i, m in enumerate(ms) for mark in _barline_marks(m)}
        nbooks += any(p in voters for p in b)
        for k in mine:
            votes[k] = votes.get(k, 0) + 1
    # one printed double barline at a cut stands before its empty bars in some books and after them in others (5B):
    # it belongs to the last bar before the cut (user 2026-12-25). A book with both has two lines (Ghost 8 bars 125, 126)
    silent = {i for i in range(common) if not any(n.find("rest") is None for p in voters for n in p.findall("measure")[i].iter("note"))}
    doubles = sorted(i for i, mark in votes if mark == "double")
    at = None
    for i in doubles:
        if at is not None and silent.issuperset(range(at + 1, i + 1)) and not any({(at, "double"), (i, "double")} <= b for b in sets):
            votes[at, "double"] += votes.pop((i, "double"))
            i = at
        at = i
    keep = {k for k, n in votes.items() if n >= 0.4 * nbooks}     # R27: 6 of 14 books (song 4) count; invented ones have 1 or 2
    # R27: a kept repeat start without an end before the next start gets the end most books have there
    starts = sorted(i for i, mark in keep if mark == "repeat-start")
    for a, b in zip(starts, starts[1:] + [common]):
        ends = [(n, -j) for (j, mark), n in votes.items() if mark == "repeat-end" and a <= j < b]
        if ends and not any((j, "repeat-end") in keep for j in range(a, b)):
            keep.add((-max(ends)[1], "repeat-end"))     # a tie: the first one
    keep -= {(i - 1, "double") for i, mark in keep if mark == "repeat-start"}      # the lines of the repeat sign itself
    written = 0
    for p in parts:
        if nbooks < 2 and p in voters:
            continue
        ms = p.findall("measure")
        for i, m in enumerate(ms):
            last = i == len(ms) - 1
            for bl in m.findall("barline"):
                if bl.find("repeat") is not None or (
                        bl.findtext("bar-style") == "light-light" and (p in voters or not last)):
                    m.remove(bl)
            if p not in voters:
                continue
            want = {mark for (j, mark) in keep if j == i}
            if "repeat-start" in want:
                bl = etree.Element("barline", location="left")
                etree.SubElement(bl, "bar-style").text = "heavy-light"
                etree.SubElement(bl, "repeat", direction="forward")
                m.insert(0, bl)
            right = "repeat-end" if "repeat-end" in want else "double" if "double" in want else "final" if last else None
            if right:
                for bl in m.findall("barline[@location='right']"):
                    m.remove(bl)      # the final barline becomes the end repeat
                bl = etree.SubElement(m, "barline", location="right")
                etree.SubElement(bl, "bar-style").text = "light-light" if right == "double" else "light-heavy"
                if right == "repeat-end":
                    etree.SubElement(bl, "repeat", direction="backward")
            written += len(want)
    return written


# playing words MuseScore plays back (tested 2026-11-01: <sound pizzicato> and <play><mute> import as
# playing-technique annotations, plain <words> stay staff text)
# the word alone: "Pizz. Strings [both hands]" is a keyboard patch label, not a technique
_TECHNIQUES = [(re.compile(r"^\W*pizz(?:icato)?\W*$", re.I), ("pizzicato", "yes")),
               (re.compile(r"^\W*arco\W*$", re.I), ("pizzicato", "no")),
               (re.compile(r"^\W*gedämpft\W*$", re.I), ("mute", "on")),
               (re.compile(r"^\W*offen\W*$", re.I), ("mute", "off"))]


def slash_style(root: etree._Element) -> int:
    """Rhythm slashes as MuseScore's own slash notation (<measure-style><slash>): on import the notes are
    muted and sit on the middle line, so only the chord symbols sound, as in the truths. Without it every
    strum plays the B it is written on. A diamond on the middle line is a hollow slash. Percussion is left alone. Returns the runs marked."""
    def style(kind):
        a = etree.Element("attributes")
        etree.SubElement(etree.SubElement(a, "measure-style"), "slash", {"type": kind, "use-stems": "yes"})
        return a
    n = 0
    for m in root.iter("measure"):
        notes = m.findall("note")
        run = False
        for note in notes:
            head = note.findtext("notehead", "").strip()
            slash = note.find("pitch") is not None and (head == "slash" or head == "diamond" and
                    note.findtext("pitch/step") + note.findtext("pitch/octave") == "B4")
            if slash != run:
                note.addprevious(style("start" if slash else "stop"))
                n += slash
                run = slash
        if run:
            notes[-1].addnext(style("stop"))
    return n


def play_techniques(root: etree._Element) -> int:
    """Give every direction whose words are a playing word its <sound> technique. Returns the count."""
    n = 0
    for d in root.iter("direction"):
        text = "".join(w.text or "" for w in d.iterfind("direction-type/words")).strip()
        for rx, (kind, value) in _TECHNIQUES:
            if text and rx.search(text):
                snd = d.find("sound")
                if snd is None:
                    snd = etree.SubElement(d, "sound")
                if kind == "pizzicato":
                    snd.set("pizzicato", value)
                elif snd.find("play/mute") is None:
                    etree.SubElement(etree.SubElement(snd, "play"), "mute").text = value
                n += 1
                break
    return n


# General MIDI key (1-based, as <midi-unpitched>) of one-sound unpitched instruments: MuseScore imports a
# part with unpitched notes as its instrument only with a <midi-instrument> (else synthesizer / piano)
UNPITCHED_MIDI = {"metal.triangle": 82, "drum.tambourine": 55, "metal.cymbal.splash": 56,
                  "metal.cymbal.crash": 58, "metal.bells.bell-tree": 85, "metal.bells.mark-tree": 85,
                  "wood.wood-block": 77, "wood.castanets": 86, "metal.cowbell": 57,
                  "drum.snare-drum": 39, "wood.temple-block": 77, "rattle.shaker": 83,
                  "metal.bells.sleigh-bells": 84}


def set_sounds(root: etree._Element, sounds: dict, single=None) -> int:
    """Give every <score-part> without instruments a <score-instrument> with its MusicXML sound id
    (`sounds` by part name; `single` for a score of one part), so MuseScore imports the right
    instrument instead of a piano. A value is the sound id or {sound, ms_name, german}. `german` becomes the
    <part-name-display> (MuseScore's part name). The instrument name is `ms_name`, else `german`, else the id: a name MuseScore knows ("Bass", "Voice") wins over the sound (tested
    2026-11-01). Parts with instruments only get the sound on them (drum legend). A part with unpitched notes also gets a <midi-instrument>; a one-sound one
    (UNPITCHED_MIDI) its key, and its notes play it. Returns the parts set."""
    sps = root.findall("part-list/score-part")
    parts = {p.get("id"): p for p in root.findall("part")}
    n = 0
    for sp in sps:
        spec = sounds.get((sp.findtext("part-name") or "").strip()) or (single if len(sps) == 1 else None)
        spec = spec if isinstance(spec, dict) or not spec else {"sound": spec}
        if not spec or not spec.get("sound"):
            continue
        if spec.get("german"):      # U10: shown name; bench and the workbook keep using <part-name>
            for el in sp.findall("part-name-display"):
                sp.remove(el)
            pd = etree.Element("part-name-display")
            etree.SubElement(pd, "display-text").text = spec["german"]
            sp.find("part-name").addnext(pd) if sp.find("part-name") is not None else sp.insert(0, pd)
        if (have := sp.findall("score-instrument")):
            if not any(x.find("instrument-sound") is not None for x in have):
                for x in have:      # a drum legend's kit pieces (drumkit.apply): the kit's sound
                    etree.SubElement(x, "instrument-sound").text = spec["sound"]
                n += 1
            continue
        iid = f"{sp.get('id')}-I1"
        si = etree.Element("score-instrument", id=iid)
        etree.SubElement(si, "instrument-name").text = spec.get("ms_name") or spec.get("german") or spec["sound"]
        etree.SubElement(si, "instrument-sound").text = spec["sound"]
        head = ("part-name", "part-name-display", "part-abbreviation", "part-abbreviation-display", "group")
        sp.insert(max((i for i, c in enumerate(sp) if c.tag in head), default=-1) + 1, si)
        notes = list(parts[sp.get("id")].iter("note")) if sp.get("id") in parts else []
        for nt in notes:        # reader leftovers ("P2-I44") make MuseScore import a synthesizer
            for el in nt.findall("instrument"):
                nt.remove(el)
        unpitched = [nt for nt in notes if nt.find("unpitched") is not None]
        if unpitched:
            mi = etree.Element("midi-instrument", id=iid)
            etree.SubElement(mi, "midi-channel").text = "10"
            # a drum set needs a key to import as the named kit; its notes keep their own positions
            if key := UNPITCHED_MIDI.get(spec["sound"]) or (39 if spec["sound"] == "drum.group.set" else None):
                etree.SubElement(mi, "midi-unpitched").text = str(key)
            if spec["sound"] in UNPITCHED_MIDI:
                for nt in unpitched:
                    at = max((i for i, c in enumerate(nt) if c.tag in ("duration", "tie")), default=-1)
                    nt.insert(at + 1, etree.Element("instrument", id=iid))
            si.addnext(mi)
        n += 1
    return n


def drop_words(root: etree._Element) -> int:
    """Every <words> text goes (directions left empty with it); other direction types stay. Returns the count."""
    n = 0
    for w in list(root.iter("words")):
        dt = w.getparent()
        dt.remove(w)
        n += 1
        if not len(dt):
            d = dt.getparent()
            d.remove(dt)
            if d.find("direction-type") is None:
                d.getparent().remove(d)
    return n


def drop_duplicate_directions(root: etree._Element) -> int:
    """R25: a direction equal to an earlier one of its measure at the same onset and staff goes. Returns the count."""
    n = 0
    for m in root.iter("measure"):
        pos, seen = 0, set()
        for el in list(m):
            if el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
                pos += int(el.findtext("duration") or 0)
            elif el.tag in ("backup", "forward"):
                pos += int(el.findtext("duration") or 0) * (-1 if el.tag == "backup" else 1)
            elif el.tag == "direction":
                key = (pos + int(el.findtext("offset") or 0), el.findtext("staff"),
                       b"".join(etree.tostring(d) for d in el.findall("direction-type")))
                if key in seen:
                    m.remove(el)
                    n += 1
                seen.add(key)
    return n


def keep_first_clef(part: etree._Element) -> int:
    """R14: a one-staff part that starts in treble clef keeps it (no wind / string truth changes clef): later
    clefs are misreads (mostly cue-passage bass clefs over rests) and go. Pitches stay as read. Returns the count."""
    clefs = list(part.iter("clef"))
    if not clefs or part.find("measure/attributes/staves") is not None and \
            part.findtext("measure/attributes/staves").strip() != "1" or \
            (clefs[0].findtext("sign"), clefs[0].findtext("line"), clefs[0].findtext("clef-octave-change")) \
            != ("G", "2", None):
        return 0
    for c in clefs[1:]:
        c.getparent().remove(c)
    return sum((c.findtext("sign"), c.findtext("line")) != ("G", "2") for c in clefs[1:])


def strip_marks(part: etree._Element) -> None:
    """A "plain" part (workbook column `plainArticulation`): notes with their dots, ties, tuplets and tremolos
    only. Articulations (staccato, accents), dynamics, hairpins, slurs, fermatas, ornaments,
    tempo marks and expression text go; playing words (pizz., Arco, gedämpft), rehearsal marks,
    navigation and 8va lines stay."""
    for nt in list(part.iter("notations")):
        for el in list(nt):
            if el.tag == "ornaments":
                for o in [o for o in el if o.tag != "tremolo"]:
                    el.remove(o)
            if el.tag not in ("tied", "tuplet") and not (el.tag == "ornaments" and len(el)):
                nt.remove(el)
        if not len(nt):
            nt.getparent().remove(nt)
    for d in list(part.iter("direction")):
        for dt in d.findall("direction-type"):
            for el in list(dt):
                if el.tag not in KEEP_DIRECTIONS and not (el.tag == "words" and PLAY_WORDS.search(
                        "".join(w.text or "" for w in dt.findall("words")))):
                    dt.remove(el)
            if not len(dt):
                d.remove(dt)
        if d.find("direction-type") is None:
            d.getparent().remove(d)


def drop_measures(root: etree._Element, numbers: list) -> list[str]:
    """Remove measures by their `number` attribute from every part. Returns warnings."""
    wanted = {str(n) for n in numbers}
    found: set[str] = set()
    warnings = []
    for part in root.findall("part"):
        for m in part.findall("measure"):
            num = m.get("number")
            if num not in wanted:
                continue
            found.add(num)
            for a in m.findall("attributes"):
                if any(a.find(t) is not None for t in ("divisions", "key", "time", "clef", "staves")):
                    warnings.append(f"dropped measure {num} of {part.get('id')} contained "
                                    "key/time/clef/divisions changes; they are lost")
            part.remove(m)
    for n in sorted(wanted - found):
        warnings.append(f"measure {n} to drop not found")
    return warnings


def _multirest_count(m: etree._Element) -> int:
    el = m.find("attributes/measure-style/multiple-rest")
    try:
        return int(el.text.strip()) if el is not None and el.text else 1
    except ValueError:
        return 1


def _rest_only(m: etree._Element) -> bool:
    notes = m.findall("note")
    return bool(notes) and all(n.find("rest") is not None for n in notes)


def _rest_copy(m: etree._Element, suffix: int) -> etree._Element:
    c = copy.deepcopy(m)
    for el in list(c):
        if el.tag not in ("note", "backup", "forward"):
            c.remove(el)
    c.set("number", f"{m.get('number', '')}.{suffix}")
    return c


def expand_multirests(root: etree._Element) -> list[int] | None:
    """Expand measures marked <multiple-rest>N into N whole-rest measures, in place.

    MuseScore stores a multi-measure rest as N real measures (the first carries the
    measure-style); some engines emit a single measure. Blocks already followed by
    N-1 rest-only measures are left alone. Returns old->new measure index map, or
    None if nothing changed.
    """
    parts = root.findall("part")
    measures = [p.findall("measure") for p in parts]
    n = max((len(ms) for ms in measures), default=0)
    index_map, offset = [], 0
    for i in range(n):
        index_map.append(i + offset)
        # a part's multirest is already expanded if its own next N-1 measures are rests
        # (other parts may hold notes there: MuseScore part exports merged into one score)
        counts = [(ms, _multirest_count(ms[i])) for ms in measures if i < len(ms)]
        if not any(kp > 1 and not (i + kp <= len(ms) and
                                   all(_rest_only(ms[i + j]) for j in range(1, kp)))
                   for ms, kp in counts):
            continue
        k = max(kp for _, kp in counts)
        for ms in measures:
            if i >= len(ms):
                continue
            src = ms[i]
            copies = [_rest_copy(src, j) for j in range(1, k)]
            for bl in src.findall("barline"):
                if bl.get("location", "right") == "right":
                    copies[-1].append(bl)
            anchor = src
            for c in copies:
                anchor.addnext(c)
                anchor = c
        offset += k - 1
    return index_map if offset else None


# --------------------------------------------------------------------------- events

CATEGORIES = [
    "notes",          # pitch + duration of pitched/unpitched notes
    "pitch",          # pitch only
    "rhythm",         # duration only (notes and rests)
    "rests",
    "clefs",
    "keys",
    "times",
    "dynamics",
    "hairpins",
    "articulations",
    "slurs",
    "ties",
    "lyrics",
    "words",          # tempo / expression text (<words>)
    "playtech",       # playing technique for playback (<sound pizzicato>, <play><mute> / <other-play>)
    "tempo",          # <metronome>
    "fermatas",       # on notes, rests and barlines
    "tuplets",        # tuplet start: actual:normal
    "tremolos",       # single-note and two-note tremolos with stroke count
    "instruments",    # instrument change (<instrument-change> or a mid-part <transpose>), position only
    "structure",      # repeats, voltas, segno / coda / D.S. / D.C. / fine / to coda
    "barlines",       # double / final / dashed ... barlines (not repeats)
    "rehearsal",      # rehearsal marks
    "chords",         # chord symbols (<harmony>)
    "multirest",      # multi-rest counts
    "systemtext",     # <words> marked system="only-top"/"also-top" (MuseScore system text: rit., a tempo)
    "grace",          # grace notes: sounding pitch + slash, at the main note's onset (M1)
    "arpeggios",      # arpeggio lines, once per chord (M4)
    "ornaments",      # trills, wavy lines, mordents, turns (M4)
    "glissandi",      # glissando / slide starts (M4)
    "bowings",        # up / down bow (M4)
    "technique",      # stopped (+), open (o), harmonic, open string, snap pizzicato (M4)
    "dashes",         # cresc. / dim. dash lines (M4)
    "pedals",         # pedal marks (M4)
]

_ORNAMENTS = ("trill-mark", "mordent", "inverted-mordent", "turn", "inverted-turn", "delayed-turn", "shake",
              "schleifer")
_TECHNIQUE = ("stopped", "open", "harmonic", "open-string", "snap-pizzicato")
_STEP_MIDI = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}

_NAV = ("segno", "coda", "dacapo", "dalsegno", "fine", "tocoda")


@dataclass
class Staff:
    part_index: int
    part_name: str
    staff_no: int
    # category -> list of (measure_index, onset_quarters, token)
    events: dict[str, list[tuple[int, Fraction, str]]] = field(
        default_factory=lambda: {c: [] for c in CATEGORIES})
    # measure_index -> tuple of (onset, token) for notes+rests (content signature)
    measures: dict[int, list[tuple[Fraction, str]]] = field(default_factory=dict)
    n_measures: int = 0

    @property
    def label(self) -> str:
        return f"{self.part_name or 'P' + str(self.part_index + 1)}/s{self.staff_no}"

    def seq(self, cat: str) -> list[str]:
        """Tokens of one category in musical order (chords/voices normalised)."""
        return [t for _, _, t in sorted(self.events[cat], key=lambda e: (e[0], e[1], e[2]))]

    def measure_signatures(self) -> list[str]:
        return ["|".join(f"{o}:{t}" for o, t in sorted(self.measures.get(i, [])))
                for i in range(self.n_measures)]


_TYPE_Q = {"maxima": 32, "long": 16, "breve": 8, "whole": 4, "half": 2, "quarter": 1,
           "eighth": Fraction(1, 2), "16th": Fraction(1, 4), "32nd": Fraction(1, 8),
           "64th": Fraction(1, 16), "128th": Fraction(1, 32), "256th": Fraction(1, 64),
           "512th": Fraction(1, 128), "1024th": Fraction(1, 256)}


def _txt(el, path, default=None):
    x = el.find(path)
    return x.text.strip() if x is not None and x.text else default


_QUOTES = str.maketrans("‘’‚ʼ`“”„", "'''''\"\"\"")   # typographic quotes = plain ones (user, 2026-10-16)


def _norm_text(s: str) -> str:
    s = s.lower().replace(" ", " ").translate(_QUOTES)
    return re.sub(r"\s+", " ", s).strip()


def _alone_in_voice(note, measure) -> bool:
    key = (_txt(note, "voice", "1"), _txt(note, "staff", "1"))
    return all(n is note or (_txt(n, "voice", "1"), _txt(n, "staff", "1")) != key
               for n in measure.iterfind("note"))


def _duration_token(note, measure=None) -> str:
    rest = note.find("rest")
    typ = _txt(note, "type")
    dots = len(note.findall("dot"))
    tm = note.find("time-modification")
    if rest is not None and (rest.get("measure") == "yes" or (
            typ in (None, "whole") and not dots and tm is None
            and measure is not None and _alone_in_voice(note, measure))):
        # engines differ on whether a whole-bar rest carries measure="yes" and/or <type>
        return "measure"
    tup = ""
    if tm is not None:
        tup = f"/{_txt(tm, 'actual-notes', '?')}:{_txt(tm, 'normal-notes', '?')}"
    if typ is None:
        return "?"
    return typ + "." * dots + tup


def _pitch_token(note) -> str | None:
    p = note.find("pitch")
    if p is not None:
        alter = _txt(p, "alter", "0")
        try:
            a = int(float(alter))
        except ValueError:
            a = 0
        acc = {-2: "bb", -1: "b", 0: "", 1: "#", 2: "##"}.get(a, f"[{alter}]")
        return f"{_txt(p, 'step', '?')}{acc}{_txt(p, 'octave', '?')}"
    u = note.find("unpitched")
    if u is not None:
        return f"u:{_txt(u, 'display-step', '?')}{_txt(u, 'display-octave', '?')}"
    return None


def extract_staves(root: etree._Element) -> list[Staff]:
    """Split a score into staves and collect categorised events per staff."""
    names = {sp.get("id"): _txt(sp, "part-name", "") for sp in root.iterfind("part-list/score-part")}
    staves: list[Staff] = []
    for pi, part in enumerate(root.findall("part")):
        staves.extend(part_staves(part, pi, names.get(part.get("id"), "")))
    return staves


def part_staves(part: etree._Element, pi: int = 0, name: str = "") -> list[Staff]:
    """The staves of one <part> with their categorised events (see `extract_staves`)."""
    pstaves: dict[int, Staff] = {}

    def st(n: int) -> Staff:
        if n not in pstaves:
            pstaves[n] = Staff(pi, name, n)
        return pstaves[n]

    st(1)
    divisions = Fraction(1)
    transpose = None
    measures = part.findall("measure")
    # curves are scored with their end (M2): an open start waits for its stop, then its token gets
    # "><bars later>:<stop onset>"; a start that never stops keeps ">?". Numbers are local references.
    open_slurs: dict[str, tuple] = {}
    open_wedges: dict[str, tuple] = {}
    open_ties: dict[tuple, list] = {}
    chord_marks: set = set()      # (staff, bar, onset): arpeggio once per chord

    def close(opened: dict, key, mi: int, onset) -> None:
        if key in opened:
            lst, k, m0, tok = opened.pop(key)
            lst[k] = (lst[k][0], lst[k][1], f"{tok}>{mi - m0}:{onset}")

    for mi, measure in enumerate(measures):
        cur = mend = Fraction(0)
        last_onset = Fraction(0)
        changed = False     # instrument change in this measure
        if measure.find(".//instrument-change") is not None and measure.find("attributes/transpose") is None:
            transpose = ("0", "0")    # MuseScore writes <transpose> only for a non-zero interval
        for el in measure:
            tag = el.tag
            mend = max(mend, cur)
            if tag == "attributes":
                d = _txt(el, "divisions")
                if d and Fraction(d) > 0:      # Audiveris sometimes writes <divisions>0
                    divisions = Fraction(d)
                tr = el.find("transpose")
                if tr is not None:
                    t = (_txt(tr, "chromatic", "0"), _txt(tr, "octave-change", "0"))
                    changed |= transpose is not None and t != transpose
                    transpose = t
                mr = el.find("measure-style/multiple-rest")
                if mr is not None and mr.text:
                    st(1).events["multirest"].append((mi, cur, f"mr:{mr.text.strip()}"))
                ns = _txt(el, "staves")
                if ns and ns.isdigit():
                    for k in range(1, int(ns) + 1):
                        st(k)
                for key in el.findall("key"):
                    tok = f"key:{_txt(key, 'fifths', '?')}"
                    targets = [int(key.get("number"))] if key.get("number") else list(pstaves)
                    for k in targets:
                        st(k).events["keys"].append((mi, cur, tok))
                for time_ in el.findall("time"):
                    if time_.find("senza-misura") is not None:
                        tok = "time:senza"
                    else:
                        tok = f"time:{_txt(time_, 'beats', '?')}/{_txt(time_, 'beat-type', '?')}"
                    targets = [int(time_.get("number"))] if time_.get("number") else list(pstaves)
                    for k in targets:
                        st(k).events["times"].append((mi, cur, tok))
                for clef in el.findall("clef"):
                    oc = _txt(clef, "clef-octave-change", "")
                    tok = f"clef:{_txt(clef, 'sign', '?')}{_txt(clef, 'line', '')}{oc and '^' + oc}"
                    st(int(clef.get("number", "1"))).events["clefs"].append((mi, cur, tok))
            elif tag == "backup":
                cur -= Fraction(_txt(el, "duration", "0")) / divisions
            elif tag == "forward":
                cur += Fraction(_txt(el, "duration", "0")) / divisions
            elif tag == "note":
                is_chord = el.find("chord") is not None
                is_grace = el.find("grace") is not None
                onset = last_onset if is_chord else cur
                s = st(int(_txt(el, "staff", "1") or 1))
                dur_tok = _duration_token(el, measure)
                if is_grace:
                    dur_tok = "grace:" + dur_tok
                ev = s.events
                if el.find("rest") is not None:
                    ev["rests"].append((mi, onset, "R:" + dur_tok))
                    ev["rhythm"].append((mi, onset, "R:" + dur_tok))
                    s.measures.setdefault(mi, []).append((onset, "R:" + dur_tok))
                else:
                    pt = _pitch_token(el) or "~"
                    ev["notes"].append((mi, onset, f"{pt}:{dur_tok}"))
                    ev["pitch"].append((mi, onset, pt))
                    if not is_chord:
                        ev["rhythm"].append((mi, onset, "N:" + dur_tok))
                    s.measures.setdefault(mi, []).append((onset, f"{pt}:{dur_tok}"))
                if is_grace and el.find("rest") is None:
                    ev["grace"].append((mi, onset, f"g:{_sounding(el, transpose)}"
                                                   + ("/" if el.find("grace").get("slash") == "yes" else "")))
                for notations in el.findall("notations"):
                    for sl in notations.findall("slur"):      # stops first: a note can end one slur and start the next
                        if sl.get("type") == "stop":
                            close(open_slurs, sl.get("number", "1"), mi, onset)
                    for ti in notations.findall("tied"):
                        if ti.get("type") == "stop" and open_ties.get((s.staff_no, _pitch_token(el))):
                            open_ties[(s.staff_no, _pitch_token(el))].pop(0)
                    if notations.find("arpeggiate") is not None and (s.staff_no, mi, onset) not in chord_marks:
                        chord_marks.add((s.staff_no, mi, onset))
                        ev["arpeggios"].append((mi, onset, "arpeggio"))
                    for o in notations.findall("ornaments/*"):
                        if o.tag in _ORNAMENTS or (o.tag == "wavy-line" and o.get("type") == "start"):
                            ev["ornaments"].append((mi, onset, o.tag))
                    for g in [*notations.findall("glissando"), *notations.findall("slide")]:
                        if g.get("type") == "start":
                            ev["glissandi"].append((mi, onset, "gliss"))
                    for t in notations.findall("technical/*"):
                        if t.tag in ("up-bow", "down-bow"):
                            ev["bowings"].append((mi, onset, t.tag))
                        elif t.tag in _TECHNIQUE:
                            ev["technique"].append((mi, onset, t.tag))
                    for art in notations.findall("articulations/*"):
                        ev["articulations"].append((mi, onset, art.tag))
                    for f in notations.findall("fermata"):
                        ev["fermatas"].append((mi, onset, "fermata"))
                    for sl in notations.findall("slur"):
                        if sl.get("type") == "start":
                            ev["slurs"].append((mi, onset, "slur>?"))
                            open_slurs[sl.get("number", "1")] = (ev["slurs"], len(ev["slurs"]) - 1, mi, "slur")
                    for ti in notations.findall("tied"):
                        if ti.get("type") == "start":
                            # a tie with no stop on a later note of its pitch becomes "tie>?" (M2)
                            ev["ties"].append((mi, onset, "tie"))
                            open_ties.setdefault((s.staff_no, _pitch_token(el)), []).append(
                                (ev["ties"], len(ev["ties"]) - 1))
                    for dyn in notations.findall("dynamics/*"):
                        ev["dynamics"].append((mi, onset, _dyn_token(dyn)))
                    for tu in notations.findall("tuplet"):
                        if tu.get("type") == "start":
                            tm = el.find("time-modification")
                            ratio = (f"{_txt(tm, 'actual-notes', '?')}:{_txt(tm, 'normal-notes', '?')}"
                                     if tm is not None else "?")
                            ev["tuplets"].append((mi, onset, f"tuplet:{ratio}"))
                    for tr in notations.findall("ornaments/tremolo"):
                        if tr.get("type", "single") in ("single", "start"):
                            ev["tremolos"].append((mi, onset, f"trem:{tr.get('type', 'single')}:"
                                                              f"{(tr.text or '').strip()}"))
                for ly in el.findall("lyric"):
                    text = "".join(t.text or "" for t in ly.findall("text"))
                    if text.strip():
                        verse = ly.get("number", "1")
                        # syllabic (omitted = single) and the melisma line belong to the lyric (M3)
                        syl = _txt(ly, "syllabic", "single")
                        syl = "" if syl == "single" else "|" + syl
                        ext = ly.find("extend")
                        ext = "_" if ext is not None and ext.get("type") != "stop" else ""
                        ev["lyrics"].append((mi, onset, f"v{verse}:{_norm_text(text)}{syl}{ext}"))
                if not is_chord and not is_grace:
                    last_onset = cur
                    cur += Fraction(_txt(el, "duration", "0")) / divisions
                elif not is_chord:
                    last_onset = cur
            elif tag == "direction":
                s = st(int(_txt(el, "staff", "1") or 1))
                off = el.find("offset")
                onset = cur + (Fraction(off.text.strip()) / divisions
                               if off is not None and off.text else 0)
                for dt in el.findall("direction-type"):
                    for dyn in dt.findall("dynamics/*"):
                        s.events["dynamics"].append((mi, onset, _dyn_token(dyn)))
                    for w in dt.findall("wedge"):
                        if w.get("type") == "stop":
                            close(open_wedges, w.get("number", "1"), mi, onset)
                        elif w.get("type") in ("crescendo", "diminuendo"):
                            s.events["hairpins"].append((mi, onset, w.get("type") + ">?"))
                            open_wedges[w.get("number", "1")] = (s.events["hairpins"], len(s.events["hairpins"]) - 1,
                                                                 mi, w.get("type"))
                    for d in dt.findall("dashes"):
                        if d.get("type") == "start":
                            s.events["dashes"].append((mi, onset, "dashes"))
                    for pd in dt.findall("pedal"):
                        if pd.get("type") in ("start", "sostenuto"):
                            s.events["pedals"].append((mi, onset, "pedal"))
                    cat = "systemtext" if el.get("system") in ("only-top", "also-top") else "words"
                    # one text split over several <words> runs (line break, tempo glyph) is one token
                    text = re.sub(r"[\ue000-\uf8ff]", "", "".join(w.text or "" for w in dt.findall("words")))
                    if text.strip():
                        s.events[cat].append((mi, onset, _norm_text(text)))
                    for mm in dt.findall("metronome"):
                        unit = _txt(mm, "beat-unit", "?") + "." * len(mm.findall("beat-unit-dot"))
                        s.events["tempo"].append((mi, onset, f"{unit}={_txt(mm, 'per-minute', '?')}"))
                    for r in dt.findall("rehearsal"):
                        if r.text and r.text.strip():
                            s.events["rehearsal"].append((mi, onset, "reh:" + _norm_text(r.text)))
                    for nav in ("segno", "coda"):
                        if dt.find(nav) is not None:
                            s.events["structure"].append((mi, onset, nav))
                snd = el.find("sound")
                if snd is not None:
                    _sound(snd, st(1), mi, onset, skip=("segno", "coda"))
                    changed |= snd.find("instrument-change") is not None
            elif tag == "sound":
                _sound(el, st(1), mi, cur)
                changed |= el.find("instrument-change") is not None
            elif tag == "harmony":
                s = st(1)       # MuseScore exports a chord symbol of the left hand without its staff
                off = el.find("offset")
                onset = cur + (Fraction(off.text.strip()) / divisions
                               if off is not None and off.text else 0)
                acc = {"-1": "b", "1": "#", "-2": "bb", "2": "##"}
                bass = _txt(el, "bass/bass-step")
                tok = (f"{_txt(el, 'root/root-step', '?')}{acc.get(_txt(el, 'root/root-alter', '0'), '')}:"
                       f"{_txt(el, 'kind', '')}"
                       + (f"/{bass}{acc.get(_txt(el, 'bass/bass-alter', '0'), '')}" if bass else ""))
                for dg in el.findall("degree"):    # added / altered / removed degrees (M4, R38)
                    tok += (f"({_txt(dg, 'degree-type', 'add')}{_txt(dg, 'degree-value', '?')}"
                            f"{acc.get(_txt(dg, 'degree-alter', '0'), '')})")
                s.events["chords"].append((mi, onset, tok))
            elif tag == "barline":
                s = st(1)
                at = max(mend, cur) if el.get("location", "right") != "left" else Fraction(0)
                if el.find("fermata") is not None:
                    s.events["fermatas"].append((mi, at, "fermata"))
                rep = el.find("repeat")
                if rep is not None:
                    s.events["structure"].append((mi, at, f"repeat:{rep.get('direction')}"))
                end = el.find("ending")
                if end is not None and end.get("type") == "start":
                    s.events["structure"].append((mi, at, f"ending:{end.get('number', '?')}"))
                for nav in ("segno", "coda"):
                    if el.find(nav) is not None:
                        s.events["structure"].append((mi, at, nav))
                style = _txt(el, "bar-style")
                if rep is None and style and style not in ("regular", "none"):
                    s.events["barlines"].append((mi, at, f"bar:{style}"))
        if changed:
            st(1).events["instruments"].append((mi, Fraction(0), "ic"))
    for pending in open_ties.values():
        for lst, k in pending:
            lst[k] = (*lst[k][:2], "tie>?")
    for s in pstaves.values():
        s.n_measures = len(measures)
    return [pstaves[k] for k in sorted(pstaves)]


def _sounding(note, transpose) -> str:
    """Sounding MIDI pitch of a note ("u:<step><octave>" unpitched) for the grace-note token."""
    p = note.find("pitch")
    if p is None:
        return _pitch_token(note) or "~"
    try:
        alter = int(float(_txt(p, "alter", "0")))
    except ValueError:
        alter = 0
    midi = _STEP_MIDI.get(_txt(p, "step", "C"), 0) + alter + 12 * (int(_txt(p, "octave", "4")) + 1)
    if transpose:
        midi += int(float(transpose[0])) + 12 * int(float(transpose[1]))
    return str(midi)


def _sound(snd, s: Staff, mi: int, onset, skip=()) -> None:
    """Navigation (D.S., D.C., fine, to coda, ...) and playing techniques carried by a <sound> element."""
    for nav in _NAV:
        if nav not in skip and snd.get(nav):
            s.events["structure"].append((mi, onset, nav))
    if snd.get("pizzicato") in ("yes", "no"):
        s.events["playtech"].append((mi, onset, "pizz" if snd.get("pizzicato") == "yes" else "arco"))
    for m in snd.findall("play/mute"):
        s.events["playtech"].append((mi, onset, "open" if (m.text or "").strip() in ("off", "") else "mute"))
    for o in snd.findall("play/other-play"):
        s.events["playtech"].append((mi, onset, "other:" + _norm_text(o.get("type") or o.text or "")))


def _dyn_token(el) -> str:
    if el.tag == "other-dynamics":
        return _norm_text(el.text or "other")
    return el.tag


# --------------------------------------------------------------------------- stats

def measure_count(root: etree._Element) -> int:
    return max((len(p.findall("measure")) for p in root.findall("part")), default=0)
