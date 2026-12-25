"""Engine-neutral measures ("bars") that can be mixed across engines.

A Bar holds copies of one engine's measure content with every duration rescaled to
one common <divisions> value, plus the clef/key/time in force at its start, so bars
from homr and Audiveris can be concatenated and the attributes re-emitted only where
they really change.
"""
from __future__ import annotations

from collections import Counter

import copy
import math
import re
from dataclasses import dataclass, field
from fractions import Fraction

from lxml import etree

from .. import log as logmod

# direction types taken over from Audiveris (text is rebuilt from the page layout)
KEEP_DIRECTION_TYPES = {"dynamics", "wedge", "metronome", "rehearsal", "pedal",
                        "octave-shift", "dashes", "bracket", "segno", "coda"}

Clef = tuple[str, str, str]      # sign, line, octave change


@dataclass
class Bar:
    items: list[etree._Element]            # note/backup/forward/direction/... in order
    source: str                            # crop | audiveris | rest
    staves: int = 1
    clefs: dict[int, Clef] = field(default_factory=dict)   # in force at start, per staff
    key: str | None = None                 # fifths
    time: tuple[str, str] | None = None    # beats, beat-type
    multirest: int = 0                     # printed <multiple-rest> count (homr)
    read_key: str | None = None            # key the reader spelled the notes in (fifths)
    barlines: frozenset = frozenset()      # "double" / "repeat-end" (right), "repeat-start" (left) as read;
                                           # kept per song only by a vote across the parts (share_barlines)
    ranked_rest: bool = False              # vector two-staff bar: the higher-ranked reader saw only rests, so the
                                           # bar may still be the extra one of an over-counted multi-rest
    low: bool = False                      # the reader saw a treble-8vb clef; `clefs` and pitches are without the 8
    drawn_x: dict = field(default_factory=dict)     # staff -> {onset: x centre of its heads}, page pixels (vector pages)

    def notes(self) -> list[etree._Element]:
        return [e for e in self.items if e.tag == "note"]

    @property
    def rest_only(self) -> bool:
        ns = self.notes()
        return all(n.find("rest") is not None for n in ns)

    @property
    def empty(self) -> bool:
        return not self.notes()


def common_divisions(roots) -> int:
    d = 1
    for r in roots:
        for el in r.iter("divisions"):
            try:
                v = int(float(el.text))
            except (TypeError, ValueError):
                continue
            if v > 0:
                d = math.lcm(d, v)
    return d


def _scale(el: etree._Element, factor: Fraction) -> None:
    for tag in ("duration", "offset"):
        for d in el.iter(tag):
            if d.text and d.text.strip():
                d.text = str(int(round(Fraction(d.text.strip()) * factor)))


def _clef(c) -> Clef:
    return (c.findtext("sign", "G"), c.findtext("line", ""), c.findtext("clef-octave-change", ""))


LOG = logmod.get("bars")


def homr_as_printed(part: etree._Element) -> None:
    """homr >= 0.7.1 writes what MusicXML needs, not what is printed: a time estimated from the
    bar lengths (in the <divisions> block; a printed one follows the clef in a second block) and
    a multi-measure rest of n as n measures. Back to the printed staff, in place: no estimated
    time (the song's time is carried over) and one bar per multi-rest (Bar.multirest = n)."""
    for t in part.xpath("measure[1]/attributes[divisions and not(clef) and not(key)]/time"):
        t.getparent().remove(t)
    for m in part.findall("measure"):
        n = (m.findtext("attributes/measure-style/multiple-rest") or "").strip()
        for _ in range(int(n) - 1 if n.isdigit() else 0):
            nxt = m.getnext()
            if nxt is None or any(el.tag != "note" or el.find("rest[@measure='yes']") is None for el in nxt):
                break
            part.remove(nxt)
    # a repeat start closes the measure before it, also at the start of the staff: a measure of
    # attributes only that is no bar. Its contents go to the front of the next measure
    for m in part.findall("measure"):
        nxt = m.getnext()
        if nxt is not None and m.find("note") is None and m.find("attributes/measure-style") is None:
            for el in reversed(m):
                nxt.insert(0, el)
            part.remove(m)


def part_bars(part: etree._Element, D: int, source: str, staves: int = 1) -> list[Bar]:
    """Split a MusicXML <part> into Bars (durations rescaled to D divisions). Lyrics are
    dropped: vocal scores get them from the page layout (lyrics.py). The 8 of an octave clef goes and the
    pitches become the ones the plain clef has: homr never reads the 8, Audiveris makes some up from text at the
    clef (Ghost 12 Utility, 13 Trumpet); a singer's bars are lowered later (Bar.low, assemble._octave_treble)."""
    bars: list[Bar] = []
    div = Fraction(1)
    clefs: dict[int, Clef] = {}
    key = None
    time = None
    for m in part.findall("measure"):
        items: list[etree._Element] = []
        start = None             # (clefs, key, time) in force when the first note starts
        multirest = 0
        marks: set[str] = set()
        seen_content = False
        for el in m:
            if el.tag == "attributes":
                if el.findtext("divisions"):
                    try:
                        new_div = Fraction(el.findtext("divisions").strip())
                    except ValueError:
                        new_div = Fraction(0)
                    if new_div > 0:
                        div = new_div
                    else:
                        # Audiveris exports <divisions>0</divisions> for a bar whose rhythm
                        # it gave up on (seen on bar 1); keep the last. That bar's length is
                        # off, but the bar-length checks pick the other engine's bar there
                        LOG.debug(f"{source}: invalid <divisions>{el.findtext('divisions')}"
                                    f"</divisions> in measure {m.get('number')}, kept {div}")
                if el.findtext("staves"):
                    staves = max(staves, int(el.findtext("staves")))
                mr = el.find("measure-style/multiple-rest")
                if mr is not None and (mr.text or "").strip().isdigit():
                    multirest = int(mr.text)
                for k in el.findall("key"):
                    key = k.findtext("fifths", key)
                for t in el.findall("time"):
                    time = (t.findtext("beats", "4"), t.findtext("beat-type", "4"))
                new_clefs = {int(c.get("number", "1")): _clef(c) for c in el.findall("clef")}
                if not seen_content:
                    clefs.update(new_clefs)
                elif new_clefs:
                    # mid-bar clef change: keep inline, clef only
                    a = etree.Element("attributes")
                    for c in el.findall("clef"):
                        a.append(copy.deepcopy(c))
                    for o in a.findall("clef/clef-octave-change"):
                        o.getparent().remove(o)
                    items.append(a)
                    clefs.update(new_clefs)
                continue
            if el.tag == "barline":
                rep, style = el.find("repeat"), el.findtext("bar-style") or "regular"
                if rep is not None:
                    marks.add("repeat-start" if rep.get("direction") == "forward" else "repeat-end")
                elif style not in ("regular", "none", "dashed", "dotted") and el.get("location", "right") == "right":
                    marks.add("double")     # a final barline inside the song is a misread double
                continue
            if el.tag in ("print", "sound"):
                continue
            if el.tag in ("note", "backup", "forward") and not seen_content:
                seen_content = True
                start = (dict(clefs), key, time)
            c = copy.deepcopy(el)
            _scale(c, Fraction(D) / div)
            if c.tag == "note":
                for ly in c.findall("lyric"):
                    c.remove(ly)
                shift = clefs.get(int(c.findtext("staff") or 1), ("", "", ""))[2]
                if shift and (o := c.find("pitch/octave")) is not None:
                    o.text = str(int(o.text) - int(shift))
            if c.tag == "direction" and not _keep_direction(c):
                continue
            items.append(c)
        if start is None:
            start = (dict(clefs), key, time)
        bars.append(Bar(items, source, staves, {n: (*c[:2], "") for n, c in start[0].items()}, start[1], start[2],
                        multirest, start[1], frozenset(marks), low=any(c[2] == "-1" for c in start[0].values())))
    return bars


def _keep_direction(d: etree._Element) -> bool:
    """Drop <words> (rebuilt from layout); keep the other direction types."""
    for dt in list(d.findall("direction-type")):
        for mm in dt.findall("metronome"):
            # Audiveris sometimes turns text into a metronome ("Celesta - sounds 8va")
            if not re.fullmatch(r"\d{2,3}(\.\d+)?", (mm.findtext("per-minute") or "").strip()):
                dt.remove(mm)
        for r in dt.findall("rehearsal"):
            # Audiveris turns boxed labels ("Bell", "Glock mallets") and boxed bar numbers
            # into rehearsal marks; the truth scores keep letters only
            if not re.fullmatch(r"[A-Z]{1,2}\d?", (r.text or "").strip()):
                dt.remove(r)
        kids = [k for k in dt if k.tag in KEEP_DIRECTION_TYPES]
        if not kids:
            d.remove(dt)
    return d.find("direction-type") is not None


def bar_length(time: tuple[str, str] | None, D: int) -> int | None:
    if not time:
        return None
    try:
        beats = sum(Fraction(x) for x in time[0].split("+"))
        return int(beats * 4 * D / Fraction(time[1]))
    except (ValueError, ZeroDivisionError):
        return None


def voice_lengths(bar: Bar) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    for n in bar.notes():
        if n.find("chord") is not None or n.find("grace") is not None:
            continue
        k = (n.findtext("staff", "1"), n.findtext("voice", "1"))
        out[k] = out.get(k, 0) + int(n.findtext("duration", "0") or 0)
    return out


def bar_ok(bar: Bar, length: int | None, side_voices: bool = False) -> bool:
    """Every voice fills the bar exactly (whole-bar rests count as full).
    side_voices (homr >= 0.7.1 writes several voices per staff): one voice per staff must fill the
    bar; a further voice printed for a part of the bar only has to lie inside it."""
    if length is None or bar.empty:
        return not bar.empty
    lens = voice_lengths(bar)
    for n in bar.notes():
        r = n.find("rest")
        if r is not None and r.get("measure") == "yes":
            lens[(n.findtext("staff", "1"), n.findtext("voice", "1"))] = length
    if not side_voices or all(v == length for v in lens.values()):
        return bool(lens) and all(v == length for v in lens.values())
    ends: dict[tuple[str, str], int] = {}
    for on, n in onsets(bar):
        if n.tag == "note" and n.find("grace") is None:
            k = (n.findtext("staff", "1"), n.findtext("voice", "1"))
            if on < 0:
                return False
            ends[k] = max(ends.get(k, 0), on + int(n.findtext("duration", "0") or 0))
    return all(e <= length for e in ends.values()) and \
        all(any(v == length for (st, _), v in lens.items() if st == staff) for staff in {st for st, _ in lens})


def fit_measure_rests(bar: Bar, length: int) -> None:
    """A voice of rests only is a whole-bar rest and lasts the bar in any meter: the crop's durations
    (a whole rest of 4 quarters in a 3/4 bar, 3 + 2 quarters of rests) would make MuseScore stretch the
    bar. Its rests become one measure rest; the <backup> after it moves along (later onsets stay)."""
    items = bar.items
    moves = ("note", "backup", "forward")
    rests = [n for n in items if n.tag == "note" and n.find("grace") is None]
    if rests and all(n.find("rest") is not None for n in rests):
        # a bar of rests only (voices of several staves interleaved): one measure rest per staff
        first = {}
        for n in rests:
            first.setdefault(n.findtext("staff", "1"), n)
        keep = [e for e in items if e.tag not in moves]
        for k, n in enumerate(first.values()):
            if k:
                b = etree.Element("backup")
                etree.SubElement(b, "duration").text = str(length)
                keep.append(b)
            n.find("duration").text = str(length)
            n.find("rest").set("measure", "yes")
            keep.append(n)
        items[:] = keep
        return
    voices: dict[tuple[str, str], list[etree._Element]] = {}
    for n in items:
        if n.tag == "note" and n.find("grace") is None:
            voices.setdefault((n.findtext("staff", "1"), n.findtext("voice", "1")), []).append(n)
    for notes in voices.values():
        if any(n.find("rest") is None or n.find("chord") is not None or n.find("duration") is None for n in notes):
            continue
        idx = [items.index(n) for n in notes]       # now: an earlier voice may have removed rests
        total = sum(int(n.findtext("duration", "0") or 0) for n in notes)
        if any(items[k].tag in moves for k in range(idx[0], idx[-1]) if k not in idx):
            continue
        nxt = next((items[k] for k in range(idx[-1] + 1, len(items)) if items[k].tag in moves), None)
        if nxt is not None:
            back = int(nxt.findtext("duration", "0") or 0) + length - total
            if nxt.tag != "backup" or back < 0:
                continue
            nxt.find("duration").text = str(back)
        notes[0].find("duration").text = str(length)
        notes[0].find("rest").set("measure", "yes")
        for n in notes[1:]:
            items.remove(n)
    # a staff of rests only shows one full-bar rest (user 2026-11-09): a second voice's measure rest
    # goes with the <backup> next to it
    for staff in {st for st, _ in voices}:
        ks = [k for k in voices if k[0] == staff]
        if any(n.find("rest") is None for k in ks for n in voices[k]):
            continue
        for k in ks[1:]:
            n = voices[k][0]
            if n not in items or n.find("rest").get("measure") != "yes":
                continue
            i = items.index(n)
            b = next((items[j] for j in (i - 1, i + 1) if 0 <= j < len(items) and items[j].tag == "backup"
                      and items[j].findtext("duration") == str(length)), None)
            if b is not None:
                items.remove(n)
                items.remove(b)


def pad_short_bar(bar: Bar, length: int) -> None:
    """A bar whose voices all end before the bar length gets a rest after the note that ends last
    (the reader missed a rest; MuseScore breaks a short bar). The <backup> after it moves along."""
    items, cur, end, last = bar.items, 0, 0, None
    for i, el in enumerate(items):
        d = int(el.findtext("duration", "0") or 0)
        if el.tag == "backup":
            cur -= d
        elif el.tag == "forward":
            cur += d
            end, last = (cur, None) if cur > end else (end, last)
        elif el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
            cur += d
            if cur >= end:
                end, last = cur, i
    if last is None or not 0 < end < length:
        return
    while last + 1 < len(items) and items[last + 1].tag == "note" and items[last + 1].find("chord") is not None:
        last += 1                                  # after the whole chord
    nxt = next((e for e in items[last + 1:] if e.tag in ("note", "backup", "forward")), None)
    if nxt is not None and nxt.tag != "backup":
        return
    if nxt is not None:
        nxt.find("duration").text = str(int(nxt.findtext("duration", "0") or 0) + length - end)
    src, rest = items[last], etree.Element("note")
    etree.SubElement(rest, "rest")
    etree.SubElement(rest, "duration").text = str(length - end)
    for tag in ("voice", "staff"):
        if src.find(tag) is not None:
            etree.SubElement(rest, tag).text = src.findtext(tag)
    items.insert(last + 1, rest)


def rewind_voices(bar: Bar, length: int) -> None:
    """MuseScore adds up voices that follow each other with no <backup> between (a corrupt bar, user
    2026-11-09): in a bar longer than the bar length, a voice's first note right after another voice's
    note goes back to the bar start. A <backup> past the bar start stops at it."""
    items, cur, top, seen, prev = bar.items, 0, 0, set(), None
    for el in items:
        d = int(el.findtext("duration", "0") or 0)
        cur += -d if el.tag == "backup" else d if el.tag == "forward" or (
            el.tag == "note" and el.find("chord") is None and el.find("grace") is None) else 0
        top = max(top, cur)
    cur, i = 0, 0
    while i < len(items):
        el = items[i]
        d = int(el.findtext("duration", "0") or 0)
        if el.tag == "backup":
            if d > cur:
                el.find("duration").text = str(cur)
            cur, prev = max(cur - d, 0), None
        elif el.tag == "forward":
            cur, prev = cur + d, None
        elif el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
            k = (el.findtext("staff", "1"), el.findtext("voice", "1"))
            if top > length and cur > 0 and prev is not None and k != prev and k not in seen:
                b = etree.Element("backup")
                etree.SubElement(b, "duration").text = str(cur)
                items.insert(i, b)
                i, cur = i + 1, 0
            seen.add(k)
            prev, cur = k, cur + d
        i += 1
    for el in [e for e in items if e.tag == "backup" and e.findtext("duration") == "0"]:
        items.remove(el)


def cut_long_bar(bar: Bar, length: int) -> bool:
    """A bar longer than the bar length: the voice segment (after its last <backup>) that ends last
    loses the overshoot from its last rest long enough, else from its longest note (a misread value;
    chord notes alike, <type> / <dot> dropped so MuseScore takes the duration). No note that long: the
    segment's last note goes (with its chord); the caller repeats until the bar fits. Returns True on a cut."""
    items, cur, end, last = bar.items, 0, 0, None
    for i, el in enumerate(items):
        d = int(el.findtext("duration", "0") or 0)
        if el.tag == "backup":
            cur -= d
        elif el.tag == "forward" or (el.tag == "note" and el.find("chord") is None and el.find("grace") is None):
            cur += d
            if cur >= end:
                end, last = cur, i if el.tag == "note" else None
    over = end - length
    if last is None or length <= 0 or over <= 0:
        return False
    first = last
    while first > 0 and items[first - 1].tag != "backup":
        first -= 1
    seg = [i for i in range(first, last + 1) if items[i].tag == "note" and items[i].find("chord") is None
           and items[i].find("grace") is None]
    dur = {i: int(items[i].findtext("duration", "0") or 0) for i in seg}
    if any(items[i].tag == "forward" for i in range(first, last + 1)):
        return False
    rests = [i for i in seg if items[i].find("rest") is not None and dur[i] > over]
    k = rests[-1] if rests else max(reversed(seg), key=lambda i: dur[i])
    if dur[k] <= over:
        if len(seg) < 2:
            return False
        k = seg[-1]
        over = dur[k]
    while last + 1 < len(items) and items[last + 1].tag == "note" and items[last + 1].find("chord") is not None:
        last += 1
    nxt = next((e for e in items[last + 1:] if e.tag in ("note", "backup", "forward")), None)
    if nxt is not None:
        back = int(nxt.findtext("duration", "0") or 0) - over
        if nxt.tag != "backup" or back < 0:
            return False
        nxt.find("duration").text = str(back)
    j = k
    while j < len(items) and (j == k or (items[j].tag == "note" and items[j].find("chord") is not None)):
        if over == dur[k]:
            del items[j]
            continue
        if (d := items[j].find("duration")) is not None:
            d.text = str(dur[k] - over)
        for t in items[j].findall("type") + items[j].findall("dot"):
            items[j].remove(t)
        j += 1
    return True


VALUES = {Fraction(b) * k: (t, d) for b, t in ((4, "whole"), (2, "half"), (1, "quarter"), (Fraction(1, 2), "eighth"),
                                               (Fraction(1, 4), "16th"), (Fraction(1, 8), "32nd"), (Fraction(1, 16), "64th"))
          for d, k in enumerate((1, Fraction(3, 2)))}
_BASE = {t: v for v, (t, d) in VALUES.items() if not d}


def _ratio(n: etree._Element) -> Fraction:
    tm = n.find("time-modification")
    return Fraction(1) if tm is None else Fraction(int(tm.findtext("normal-notes")), int(tm.findtext("actual-notes")))


def _written(n: etree._Element) -> Fraction | None:
    """The length in quarters a note's <type>, dots and tuplet stand for."""
    base = _BASE.get(n.findtext("type", ""))
    return None if base is None else base * (2 - Fraction(1, 2 ** len(n.findall("dot")))) * _ratio(n)


def _set_value(n: etree._Element, dur: int, D: int, triplet: bool = False) -> None:
    """Duration, <type> and dots of a note; without `triplet` it leaves its tuplet."""
    n.find("duration").text = str(dur)
    for old in n.findall("type") + n.findall("dot") + n.findall("time-modification"):
        n.remove(old)
    for old in n.findall("notations/tuplet"):
        old.getparent().remove(old)
    typ, dots = VALUES[Fraction(dur, D) * (Fraction(3, 2) if triplet else 1)]
    i = max(k for k, e in enumerate(n) if e.tag in ("duration", "tie", "voice", "instrument")) + 1
    new = [etree.Element("type")] + [etree.Element("dot") for _ in range(dots)]
    new[0].text = typ
    for k, e in enumerate(new):
        n.insert(i + k, e)
    if triplet:
        tm = etree.Element("time-modification")
        etree.SubElement(tm, "actual-notes").text = "3"
        etree.SubElement(tm, "normal-notes").text = "2"
        i += len(new)
        n.insert(i + (i < len(n) and n[i].tag == "accidental"), tm)


def _broken_tuplets(evs: list[dict], D: int) -> list[dict]:
    """The events of tuplets that miss a note: a run whose rest never adds up to a note value."""
    out, run, acc, end = [], [], Fraction(0), None
    for e in evs + [None]:
        if run and (e is None or e["on"] != end or _ratio(e["main"]) == 1):
            out, run, acc = out + run, [], Fraction(0)
        if e is None or _ratio(e["main"]) == 1:
            continue
        run, acc, end = run + [e], acc + Fraction(e["dur"], D), e["on"] + e["dur"]
        # a triplet fills two of its notes, never a dotted value (Anastasia 16: a sixteenth and two quarters)
        if len(run) > 1 and acc in VALUES and (_ratio(e["main"]) != Fraction(2, 3) or not acc.numerator & acc.numerator - 1):
            run, acc = [], Fraction(0)
    return out


def _same_pitch(a: etree._Element, b: etree._Element) -> bool:
    def key(n):
        return [(x.tag, x.text) for x in n.iterfind("*/*") if x.tag in ("step", "alter", "octave", "display-step",
                                                                        "display-octave")]
    return key(a) == key(b)


def settle_voices(bar: Bar, length: int | None, D: int) -> bool:
    """Last check before writing. MuseScore calls a score corrupt (or crashes, Anastasia 12 bar 220) and
    stretches the bar in every staff when, in one voice, notes overlap or stand out of time order, run past
    the bar end, have a length no note value has, or form an incomplete tuplet. Only such a bar is laid out
    again: notes keep their onsets where they fit, move left where they run past the bar end and give way to
    the next note; notes on one onset are a chord; rests fill what is left. True when the bar was changed."""
    if not length:
        return False
    voices: dict[tuple[int, str], list[dict]] = {}
    head, mids, dirs = [], [], [(on, el) for on, el in onsets(bar) if el.tag == "direction"]
    cur, last, jumps, joined, graces, bad = 0, None, 0, False, [], False
    for el in bar.items:
        if el.tag in ("backup", "forward"):
            cur += int(el.findtext("duration", "0") or 0) * (1 if el.tag == "forward" else -1)
            jumps, joined = jumps + 1, False
        elif el.tag == "note":
            if el.find("grace") is not None:
                graces.append(el)
            elif el.find("chord") is not None and joined and not graces:
                last["chord"].append(el)
            else:
                e = {"on": cur, "dur": int(el.findtext("duration", "0") or 0), "main": el, "chord": [],
                     "graces": graces, "rest": el.find("rest") is not None, "jumps": jumps}
                graces = []
                if e["rest"] and e["dur"] == length and el.find("rest").get("measure") == "yes":
                    for old in el.findall("type") + el.findall("dot") + el.findall("time-modification"):
                        el.remove(old)             # MuseScore believes a <type> more than the bar
                    for old in el.findall("notations/tuplet"):
                        old.getparent().remove(old)
                voices.setdefault((_staff_of(el), el.findtext("voice", "1")), []).append(e)
                if el.find("chord") is not None:   # a chord note with no note before it: a note of its own
                    el.remove(el.find("chord"))
                    bad = True
                else:
                    last, joined = e, True
                    cur += e["dur"]
        elif el.tag != "direction":
            (mids if voices else head).append((cur, el))
    if not voices:
        return False
    if last is not None:
        last["tail"] = graces                      # graces at the end of the bar
    top = max(e["on"] + e["dur"] for evs in voices.values() for e in evs)
    for evs in voices.values():
        bad |= any(b["on"] < a["on"] + a["dur"] for a, b in zip(evs, evs[1:])) or bool(_broken_tuplets(evs, D))
        # a tuplet another voice interrupts
        bad |= any(a["jumps"] != b["jumps"] and _ratio(a["main"]) != 1 != _ratio(b["main"]) for a, b in zip(evs, evs[1:]))
        for e in evs:
            full = e["rest"] and e["on"] == 0 and e["dur"] == length
            typed = _written(e["main"])
            bad |= e["on"] < 0 or e["on"] + e["dur"] > length or not full and (
                Fraction(e["dur"], D) != typed if typed is not None else Fraction(e["dur"], D) not in VALUES)
    if not bad:
        return False

    out, pos = [el for _, el in head], 0

    def move(to: int) -> None:
        nonlocal pos
        if to != pos:
            m = etree.Element("backup" if to < pos else "forward")
            etree.SubElement(m, "duration").text = str(abs(to - pos))
            out.append(m)
            pos = to
    first_of: dict[int, str] = {}
    for (staff, voice), evs in sorted(voices.items(), key=lambda kv: (kv[0][0], int(kv[0][1]) if kv[0][1].isdigit() else 0)):
        lead = first_of.setdefault(staff, voice) == voice
        for e in _broken_tuplets(evs, D):
            base = VALUES.get(_written(e["main"]) / _ratio(e["main"])) if _written(e["main"]) else None
            if base:
                e["plain"] = True           # cut to the next note, it must not become a lone triplet again (Ghost 9)
                e["dur"] = max(1, int(_written(e["main"]) / _ratio(e["main"]) * D))
                for n in [e["main"], *e["chord"]]:
                    for t in n.findall("time-modification") + n.findall("notations/tuplet"):
                        t.getparent().remove(t)
        notes: list[dict] = []
        for e in sorted((e for e in evs if not e["rest"]), key=lambda e: e["on"]):
            if notes and notes[-1]["on"] == e["on"]:
                a = notes[-1]
                a["dur"] = max(a["dur"], e["dur"])
                a["graces"] += e["graces"]
                for n in [e["main"], *e["chord"]]:
                    if not any(_same_pitch(n, x) for x in [a["main"], *a["chord"]]):
                        if n.find("chord") is None:
                            n.insert(0, etree.Element("chord"))
                        a["chord"].append(n)
            else:
                notes.append(e)
        limit = length
        for e in reversed(notes):
            limit = e["on"] = max(0, min(e["on"], limit - e["dur"]))
        for e, nxt in zip(notes, [n["on"] for n in notes[1:]] + [length]):
            e["dur"] = min(e["dur"], nxt - e["on"])
        notes = [e for e in notes if e["dur"] > 0]
        tuplet = any(_ratio(e["main"]) != 1 for e in notes)
        for e in notes:
            if _written(e["main"]) != Fraction(e["dur"], D):
                q = Fraction(e["dur"], D)
                triplet = q not in VALUES and tuplet and not e.get("plain") and q * Fraction(3, 2) in VALUES
                if not triplet:
                    e["dur"] = max((int(v * D) for v in VALUES if v <= q and (v * D).denominator == 1), default=0)
                for n in [e["main"], *e["chord"]] if e["dur"] else ():
                    _set_value(n, e["dur"], D, triplet)
            for n in [e["main"], *e["chord"]]:
                n.find("duration").text = str(e["dur"])
        notes = [e for e in notes if e["dur"]]
        # a rest stays where its place is still free, the lead voice of the staff gets rests in its other gaps
        busy = [(e["on"], e["on"] + e["dur"]) for e in notes]
        for e in evs:
            q = Fraction(e["dur"], D)
            if e["rest"] and e["on"] >= 0 and e["on"] + e["dur"] <= length and all(
                    b <= e["on"] or a >= e["on"] + e["dur"] for a, b in busy) and (
                    _written(e["main"]) == q or q in VALUES or e["dur"] == length):
                e["main"].find("duration").text = str(e["dur"])
                notes.append(e)
                busy.append((e["on"], e["on"] + e["dur"]))
        notes.sort(key=lambda e: e["on"])
        end = min(length, top) if lead else 0
        ref = evs[0]["main"]

        def rests(to: int) -> None:
            nonlocal pos
            while lead and pos < to:
                d = max((int(v * D) for v in VALUES if v * D <= to - pos and (v * D).denominator == 1), default=0)
                if not d:
                    break
                r = etree.Element("note")
                etree.SubElement(r, "rest")
                etree.SubElement(r, "duration").text = str(d)
                for tag in ("voice", "staff"):
                    if ref.find(tag) is not None:
                        etree.SubElement(r, tag).text = ref.findtext(tag)
                _set_value(r, d, D)
                out.append(r)
                pos += d
        move(0)
        for e in notes:
            rests(e["on"])
            move(e["on"])
            while lead and mids and mids[0][0] <= e["on"]:
                out.append(mids.pop(0)[1])
            out += [*e["graces"], e["main"], *e["chord"], *e.get("tail", ())]
            pos += e["dur"]
        rests(end)
    out += [el for _, el in mids]
    for el in out:
        for b in el.findall("beam"):               # the caller beams the bar again
            el.remove(b)
    bar.items[:] = out
    for on, el in dirs:
        st = el.findtext("staff")
        add_direction(bar, el, max(0, min(on, length)), int(st) if st and st.isdigit() else None)
    return True


SIM = re.compile(r"^\(?sim(ile)?\.?\)?$", re.I)


TECHNICAL = ("up-bow", "down-bow", "stopped", "open")       # <technical>; every other mark is an <articulations>


def put_marks(note: etree._Element, marks: list[str]) -> None:
    """Write marks ("accent", "stopped", ...) onto a note; bowings / hi-hat marks replace the ones there."""
    nt = note.find("notations")
    if nt is None:
        nt = etree.SubElement(note, "notations")
    for tag, mine in (("technical", [m for m in marks if m in TECHNICAL]),
                      ("articulations", [m for m in marks if m not in TECHNICAL])):
        if mine:
            for old in nt.findall(tag) if tag == "technical" else ():
                nt.remove(old)
            etree.SubElement(nt, tag).extend(etree.Element(m) for m in mine)


def _marks(n: etree._Element) -> list[etree._Element]:
    """The <articulations> and the bowing / hi-hat <technical> elements of a note."""
    return n.findall("notations/articulations") + [t for t in n.findall("notations/technical")
                                                   if any(x.tag in TECHNICAL for x in t)]


def _marked(bar: Bar) -> list[etree._Element]:
    return [n for n in bar.notes() if _marks(n)]


def _own_slurs(bar: Bar) -> bool:
    """The bar has slurs and each of them ends in it."""
    t = [s.get("type") for n in bar.notes() for s in n.findall("notations/slur")]
    return bool(t) and t.count("start") == t.count("stop")


def _rhythm(bar: Bar) -> list[tuple]:
    return [(n.find("rest") is not None, n.find("chord") is not None, n.findtext("duration"))
            for n in bar.notes() if n.find("grace") is None]


def _is_sim(bar: Bar) -> bool:
    return any(SIM.match((w.text or "").strip()) for d in bar.items if d.tag == "direction" for w in d.iter("words"))


GROOVE_END = re.compile(r"\b(ride|open|cym|crash|bell)", re.I)


def _sim_hihat(bars: list[Bar]) -> int:
    """Open / closed hi-hat marks go on over every bar with a hi-hat hit on that beat, over a "Fill" too
    (user 2026-12-23), until a text names another sound ("ride (bell)", "Open H.H.")."""
    pattern: dict[int, list[str]] = {}
    changed = 0
    for b in bars:
        hits: dict[int, list] = {}
        for on, n in onsets(b):
            if n.tag == "note" and n.find("unpitched") is not None:
                hits.setdefault(on, []).append(n)
        own = {on: [x.tag for t in ns[0].findall("notations/technical") for x in t if x.tag in ("stopped", "open")]
               for on, ns in hits.items()}
        if any(own.values()):
            pattern = own
            continue
        if any(GROOVE_END.search(w.text or "") for d in b.items if d.tag == "direction" for w in d.iter("words")):
            pattern = {}
        todo = [on for on in hits if pattern.get(on)
                and any(n.findtext("unpitched/display-step") == "G" for n in hits[on])]
        for on in todo:
            put_marks(hits[on][0], pattern[on])
        changed += bool(todo)
    return changed


def _sim_staves(bars: list[Bar]) -> int:
    """`apply_sim` for two-staff bars: each staff on its own, so a rest in the other hand does not end it."""
    def played(b, staff):
        return [(on, n) for on, n in onsets(b) if n.tag == "note" and n.find("rest") is None and n.find("grace") is None
                and n.find("chord") is None and int(n.findtext("staff", "1") or 1) == staff]

    def rhythm(notes):
        return [(on, n.findtext("duration")) for on, n in notes]
    changed = 0
    for g, bar in enumerate(bars):
        if not _is_sim(bar):
            continue
        for staff in (1, 2):
            marked = lambda b: any(_marks(n) for _, n in played(b, staff))      # noqa: E731
            src = g if marked(bar) or g == 0 else g - 1
            if not marked(bars[src]):
                continue
            pat = played(bars[src], staff)
            alike = len({(n.findtext("duration"), tuple(m.tag for t in _marks(n) for m in t)) for _, n in pat}) == 1
            for b in bars[src + 1:]:
                mine = played(b, staff)
                if not mine or marked(b):
                    break
                if rhythm(mine) == rhythm(pat):
                    pairs = [(a, n) for (_, a), (_, n) in zip(pat, mine)]
                elif alike and {n.findtext("duration") for _, n in mine} == {pat[0][1].findtext("duration")}:
                    pairs = [(pat[0][1], n) for _, n in mine]
                else:
                    break
                for a, n in pairs:
                    put_marks(n, [m.tag for t in _marks(a) for m in t])
                changed += 1
    return changed


def apply_sim(bars: list[Bar]) -> int:
    """After "sim." the pattern bar's articulations (and slurs inside it) go onto the following bars with the same
    rhythm and no marks of their own (the truths write them out, user 2026-10-16). Pattern = the
    bar before the "sim." bar, or the "sim." bar itself when it is marked. Returns bars changed."""
    if any(b.staves > 1 for b in bars):
        return _sim_staves(bars)
    changed = _sim_hihat(bars)
    for g, bar in enumerate(bars):
        if not _is_sim(bar):
            continue
        src = g if _marked(bar) or g == 0 else g - 1
        pat = bars[src]
        slurs = _own_slurs(pat)
        if not _marked(pat) and not slurs:
            continue
        # every note of the pattern alike (one value, one set of marks): goes on over bars of only
        # that value, whatever their count (Ghost 5 Bass: 2/4 -> 4/4 under one "sim.")
        played = [x for x in pat.notes() if x.find("grace") is None and x.find("rest") is None]
        sig = {(x.findtext("duration"), etree.tostring(x.find("notations/articulations"))
                if x.find("notations/articulations") is not None else b"") for x in played if x.find("chord") is None}
        for h in range(src + 1, len(bars)):
            b = bars[h]
            if b is None or _marked(b):
                break
            if _rhythm(b) != _rhythm(pat):
                mine = [x for x in b.notes() if x.find("grace") is None and x.find("chord") is None]
                dur, marks = next(iter(sig)) if len(sig) == 1 else (None, b"")
                if not marks or not mine or any(x.find("rest") is not None or x.findtext("duration") != dur
                                                for x in mine):
                    break
                for n in mine:
                    nt = n.find("notations")
                    (nt if nt is not None else etree.SubElement(n, "notations")).append(etree.fromstring(marks))
                changed += 1
                continue
            own = slurs and not _own_slurs(b) and not any(n.find("notations/slur") is not None for n in b.notes())
            for a, n in zip([x for x in pat.notes() if x.find("grace") is None],
                            [x for x in b.notes() if x.find("grace") is None]):
                marks = _marks(a) + (a.findall("notations/slur") if own else [])
                if not marks or n.find("rest") is not None:
                    continue
                nt = n.find("notations")
                if nt is None:
                    nt = etree.SubElement(n, "notations")
                nt.extend(copy.deepcopy(m) for m in marks)
            changed += 1
    return changed


DROP_WORDS = re.compile(r"^\(?(sim(ile)?|fill)\.?\)?$", re.I)   # not in the truths (user, 2026-10-16)


def drop_words(bar: Bar) -> None:
    """Directions that are only "sim." / "fill" are left out (after apply_sim used them)."""
    bar.items = [e for e in bar.items if not (e.tag == "direction" and (ws := list(e.iter("words")))
                                              and all(DROP_WORDS.match((w.text or "").strip()) for w in ws)
                                              and len(ws) == len(list(e.iter("direction-type"))))]


def onsets(bar: Bar) -> list[tuple[int, etree._Element]]:
    """(onset, element) for every note/direction, in document order."""
    out, cur, last = [], 0, 0
    for el in bar.items:
        if el.tag == "note":
            is_chord = el.find("chord") is not None
            on = last if is_chord else cur
            out.append((on, el))
            if not is_chord and el.find("grace") is None:
                last = cur
                cur += int(el.findtext("duration", "0") or 0)
        elif el.tag == "backup":
            cur -= int(el.findtext("duration", "0") or 0)
        elif el.tag == "forward":
            cur += int(el.findtext("duration", "0") or 0)
        elif el.tag == "direction":
            off = el.findtext("offset")
            out.append((cur + (int(off) if off and off.strip().lstrip("-").isdigit() else 0), el))
    return out


def _note_key(on: int, n: etree._Element) -> tuple | None:
    p = n.find("pitch")
    if p is None:
        return None
    return (on, n.findtext("staff") or "1", p.findtext("step"), p.findtext("alter") or "0", p.findtext("octave"))


MARKS_COPIED = ("accent", "strong-accent", "tenuto")   # Audiveris staccatos: dots it makes up


def copy_marks(bar: Bar, src: Bar) -> int:
    """Articulations of `src` (Audiveris' reading of the same bar) onto the notes of `bar` with the
    same onset, staff and pitch that have none (homr misses marks below the staff). Returns notes marked."""
    arts = {k: n.find("notations/articulations") for on, n in onsets(src)
            if n.tag == "note" and (k := _note_key(on, n)) and n.find("notations/articulations") is not None}
    added = 0
    for on, n in onsets(bar):
        if n.tag != "note" or n.find("notations/articulations") is not None \
                or (a := arts.get(_note_key(on, n))) is None:
            continue
        a = copy.deepcopy(a)
        for m in [m for m in a if m.tag not in MARKS_COPIED]:
            a.remove(m)
        if len(a):
            (n.find("notations") if n.find("notations") is not None else etree.SubElement(n, "notations")).append(a)
            added += 1
    return added


def copy_ties(bar: Bar, src: Bar) -> int:
    """Ties of `src` (Audiveris' reading of the same bar) onto the notes of `bar` with the same
    onset, staff and pitch that have none (homr only has the ties it read as slurs between equal
    pitches inside one crop). Returns the ties added."""
    ties: dict[tuple, list[str]] = {}
    for on, n in onsets(src):
        if n.tag == "note" and (k := _note_key(on, n)) and n.find("tie") is not None:
            ties[k] = [t.get("type") for t in n.findall("tie")]
    # onsets differ (a misread rhythm): a tie stop on the first and a tie start on the last note
    # of a pitch carry over by pitch alone (a tie joins the bar's edge notes)
    def edges(b: Bar) -> dict[tuple, tuple]:
        out: dict[tuple, list] = {}
        for on, n in onsets(b):
            if n.tag == "note" and (k := _note_key(on, n)) and n.find("grace") is None:
                out.setdefault(k[1:], []).append(n)
        return {k: (v[0], v[-1]) for k, v in out.items()}
    mine, theirs = edges(bar), edges(src)
    by_pitch: dict[int, list[str]] = {}
    for k, (first, last) in theirs.items():
        if k in mine:
            if first.find("tie[@type='stop']") is not None:
                by_pitch.setdefault(id(mine[k][0]), []).append("stop")
            if last.find("tie[@type='start']") is not None:
                by_pitch.setdefault(id(mine[k][1]), []).append("start")
    added = 0
    for on, n in onsets(bar):
        if n.tag != "note" or n.find("tie") is not None:
            continue
        kinds = ties.get(_note_key(on, n)) or by_pitch.get(id(n))
        if not kinds:
            continue
        idx = max(i for i, c in enumerate(n) if c.tag in ("duration", "pitch", "chord", "grace")) + 1
        nt = n.find("notations")
        if nt is None:
            nt = etree.SubElement(n, "notations")
        for kind in sorted(kinds, key=lambda t: t != "stop"):
            n.insert(idx, etree.Element("tie", type=kind))
            idx += 1
            etree.SubElement(nt, "tied", type=kind)
            added += 1
    return added


def signature(bar: Bar) -> Counter:
    """The sounding notes of a bar as a multiset of (staff, onset, pitch, duration)."""
    out: Counter = Counter()
    for on, el in onsets(bar):
        if el.tag != "note" or el.find("rest") is not None or el.find("grace") is not None:
            continue
        p = el.find("pitch")
        pitch = (p.findtext("step"), p.findtext("alter", "0"), p.findtext("octave")) if p is not None else None
        out[(el.findtext("staff", "1"), on, pitch, el.findtext("duration"))] += 1
    return out


def similarity(a: Counter, b: Counter) -> float:
    """Dice overlap of two bar signatures; two empty bars agree."""
    n = sum(a.values()) + sum(b.values())
    return 2 * sum((a & b).values()) / n if n else 1.0


def rest_bar(staves: int, length: int | None, D: int) -> Bar:
    items = []
    for s in range(1, staves + 1):
        if s > 1 and length:
            b = etree.Element("backup")
            etree.SubElement(b, "duration").text = str(length)
            items.append(b)
        n = etree.Element("note")
        etree.SubElement(n, "rest", measure="yes")
        etree.SubElement(n, "duration").text = str(length or 4 * D)
        etree.SubElement(n, "voice").text = str(1 + 4 * (s - 1))
        if staves > 1:
            etree.SubElement(n, "staff").text = str(s)
        items.append(n)
    return Bar(items, "rest", staves)


def add_direction(bar: Bar, direction: etree._Element, onset: int,
                  staff: int | None) -> etree._Element:
    """Insert a direction at `onset` (divisions from bar start) via <offset>, after the
    directions at the front of the bar."""
    d = copy.deepcopy(direction)
    for old in d.findall("offset"):
        d.remove(old)
    for old in d.findall("staff"):
        d.remove(old)
    if onset:
        off = etree.Element("offset")
        off.text = str(onset)
        # <offset> goes after direction-type(s), before staff/sound
        idx = max(i for i, c in enumerate(d) if c.tag == "direction-type") + 1
        d.insert(idx, off)
    if staff and bar.staves > 1:
        st = etree.Element("staff")
        st.text = str(staff)
        idx = max(i for i, c in enumerate(d) if c.tag in ("direction-type", "offset")) + 1
        d.insert(idx, st)
    # after the directions already at the front: copies keep their order (a hairpin
    # start before its stop in the same bar, else limit_wedges drops both)
    i = 0
    while i < len(bar.items) and bar.items[i].tag == "direction":
        i += 1
    bar.items.insert(i, d)
    return d


def _wedge_slot(items: list, onset: int, staff: int, stop: bool, starts: set) -> int | None:
    """Index in `items` of the note (or rest) of `staff` nearest to `onset`, for a hairpin start /
    stop; a stop may also go after the last note, and one on a start's onset moves to the next note.
    None when the staff has no notes."""
    cur, slots, ends = 0, [], []         # (onset, index to insert at)
    for i, el in enumerate(items):
        if el.tag == "note":
            if el.find("chord") is not None or el.find("grace") is not None:
                continue
            dur = int(el.findtext("duration", "0") or 0)
            if int(el.findtext("staff", "1") or 1) == staff:
                j = i
                while j and items[j - 1].tag == "note" and items[j - 1].find("grace") is not None:
                    j -= 1               # before the note's graces, after directions already there
                slots.append((cur, j))
                k = i + 1
                while k < len(items) and items[k].tag == "note" and items[k].find("chord") is not None:
                    k += 1
                ends.append((cur + dur, k))
            cur += dur
        elif el.tag == "backup":
            cur -= int(el.findtext("duration", "0") or 0)
        elif el.tag == "forward":
            cur += int(el.findtext("duration", "0") or 0)
    if not slots:
        return None
    if stop:
        ons = {on for on, _ in slots}
        slots = sorted(slots + [e for e in ends if e[0] not in ons], key=lambda s: s[0])
        best = min(slots, key=lambda s: abs(s[0] - onset))
        if best[0] in starts:
            later = [s for s in slots if s[0] > best[0]]
            if later:
                return later[0][1]
        return best[1]
    return min(slots, key=lambda s: (abs(s[0] - onset), s[0]))[1]


def attach_wedges(bar: Bar) -> None:
    """Hairpin starts / stops go right before the note (or rest) of their staff nearest to their
    onset, without <offset> (U4): MuseScore puts an offset one where there may be no note."""
    starts: set[tuple[int, int]] = set()
    for on, el in onsets(bar):
        w = el.find("direction-type/wedge") if el.tag == "direction" else None
        if w is None or len(el.findall("direction-type")) > 1:
            continue
        staff = int(el.findtext("staff", "1") or 1)
        stop = w.get("type") == "stop"
        i = bar.items.index(el)
        del bar.items[i]
        at = _wedge_slot(bar.items, on, staff, stop, {o for o, s in starts if s == staff})
        if at is None:
            bar.items.insert(i, el)
            continue
        for off in el.findall("offset"):
            el.remove(off)
        bar.items.insert(at, el)
        if not stop:
            starts.add((next(o for o, e in onsets(bar) if e is el), staff))


# staff steps from a pitch read in this clef to the treble-clef name of the same line, which is what a percussion
# staff counts in (middle line: D3 in the bass clef, C4 in the alto clef, B4)
CLEF_STEPS = {("F", "4"): 12, ("C", "1"): 2, ("C", "2"): 4, ("C", "3"): 6, ("C", "4"): 8}


def to_unpitched(bar: Bar) -> Bar:
    """homr has no percussion support: keep its rhythm, turn pitches into staff positions. It takes the percussion
    clef for one it knows, mostly the bass clef; the pitches are in that clef."""
    b = copy.deepcopy(bar)
    for n in b.notes():
        p = n.find("pitch")
        if p is None:
            continue
        clef = bar.clefs.get(int(n.findtext("staff") or 1), ("", ""))[:2]
        at = "CDEFGAB".index(p.findtext("step", "C")) + 7 * int(p.findtext("octave", "4")) + CLEF_STEPS.get(clef, 0)
        u = etree.Element("unpitched")
        etree.SubElement(u, "display-step").text = "CDEFGAB"[at % 7]
        etree.SubElement(u, "display-octave").text = str(at // 7)
        n.replace(p, u)
    b.clefs = {s: ("percussion", "", "") for s in (b.clefs or {1: None})}
    b.key = "0"
    return b


def words_direction(text: str, placement: str) -> etree._Element:
    d = etree.Element("direction", placement=placement)
    dt = etree.SubElement(d, "direction-type")
    etree.SubElement(dt, "words").text = text
    return d


def metronome_direction(per_minute: str, unit: str = "quarter") -> etree._Element:
    d = etree.Element("direction", placement="above")
    mm = etree.SubElement(etree.SubElement(d, "direction-type"), "metronome")
    etree.SubElement(mm, "beat-unit").text = unit
    etree.SubElement(mm, "per-minute").text = per_minute
    etree.SubElement(d, "sound", tempo=per_minute)
    return d


# elements a <note> may have before <staff> (MusicXML order)
_BEFORE_STAFF = {"grace", "cue", "chord", "pitch", "unpitched", "rest", "duration", "tie",
                 "instrument", "footnote", "level", "voice", "type", "dot", "accidental",
                 "time-modification", "stem", "notehead", "notehead-text"}


def _set_staff(note: etree._Element, staff: int | None) -> None:
    for old in note.findall("staff"):
        note.remove(old)
    if staff is None:
        return
    st = etree.Element("staff")
    st.text = str(staff)
    idx = max((i for i, c in enumerate(note) if c.tag in _BEFORE_STAFF), default=-1) + 1
    note.insert(idx, st)


def restaff(sources: list[tuple[Bar, list[int]]]) -> Bar:
    """One bar from staves of other bars: [(bar, [staff numbers to keep])...], renumbered
    1..n in that order (voices renumbered per staff). Directions keep their onset."""
    voices: dict[tuple[int, str], list[tuple[int, etree._Element]]] = {}
    extras: list[tuple[int, int, etree._Element]] = []   # onset, new staff, direction/attributes
    clefs: dict[int, Clef] = {}
    new_no = 0
    src_name = sources[0][0].source if sources else "rest"
    key = time = None
    for bi, (bar, keep) in enumerate(sources):
        mapping = {}
        for s in keep:
            new_no += 1
            mapping[s] = new_no
            if s in bar.clefs:
                clefs[new_no] = bar.clefs[s]
        key = key if key is not None else bar.key
        time = time or bar.time
        cur = last = 0
        for el in bar.items:
            if el.tag == "note":
                s = int(el.findtext("staff", "1") or 1)
                is_chord = el.find("chord") is not None
                on = last if is_chord else cur
                if not is_chord and el.find("grace") is None:
                    last = cur
                    cur += int(el.findtext("duration", "0") or 0)
                if s in mapping:
                    voices.setdefault((mapping[s], f"{bi}.{el.findtext('voice', '1')}"), []).append((on, el))
            elif el.tag == "backup":
                cur -= int(el.findtext("duration", "0") or 0)
            elif el.tag == "forward":
                cur += int(el.findtext("duration", "0") or 0)
            elif el.tag == "direction":
                st = el.findtext("staff")
                # no <staff>: staff 1 of its part (MusicXML default), not every group
                s = int(st) if st and st.isdigit() else 1
                if s in mapping:
                    off = el.findtext("offset")
                    extras.append((cur + (int(off) if off and off.strip().lstrip("-").isdigit() else 0),
                                   mapping[s], el))
            elif el.tag == "attributes":
                a = etree.Element("attributes")
                for c in el.findall("clef"):
                    s = int(c.get("number", "1"))
                    if s in mapping:
                        c2 = copy.deepcopy(c)
                        c2.set("number", str(mapping[s]))
                        a.append(c2)
                if len(a):
                    extras.append((cur, int(a[0].get("number")), a))   # number already mapped above
    n = new_no
    out = Bar([], src_name, max(n, 1), clefs, key, time,
              max((b.multirest for b, _ in sources), default=0),
              barlines=frozenset().union(*(b.barlines for b, _ in sources)), low=any(b.low for b, _ in sources))
    per_staff: dict[int, int] = {}
    pos_total = 0
    for (staff, _), evs in sorted(voices.items(), key=lambda kv: kv[0][0]):
        per_staff[staff] = per_staff.get(staff, 0) + 1
        voice = str(per_staff[staff] + 4 * (staff - 1))
        if pos_total:
            b = etree.Element("backup")
            etree.SubElement(b, "duration").text = str(pos_total)
            out.items.append(b)
        pos = 0
        clef_changes = sorted((on, a) for on, s, a in extras if a.tag == "attributes" and s == staff)
        for on, el in evs:
            is_chord = el.find("chord") is not None
            if not is_chord and on > pos:
                f = etree.Element("forward")
                etree.SubElement(f, "duration").text = str(on - pos)
                etree.SubElement(f, "voice").text = voice
                if n > 1:
                    etree.SubElement(f, "staff").text = str(staff)
                out.items.append(f)
                pos = on
            while clef_changes and clef_changes[0][0] <= pos and not is_chord:
                out.items.append(copy.deepcopy(clef_changes.pop(0)[1]))
            c = copy.deepcopy(el)
            for v in c.findall("voice"):
                v.text = voice
            _set_staff(c, staff if n > 1 else None)
            out.items.append(c)
            if not is_chord and c.find("grace") is None:
                pos += int(c.findtext("duration", "0") or 0)
        pos_total = pos
    for on, staff, el in extras:
        if el.tag == "direction":
            add_direction(out, el, on, staff)
    return out


_SHARPS = "FCGDAEB"


def key_alter(fifths: int, step: str) -> int:
    if fifths > 0:
        return 1 if step in _SHARPS[:fifths] else 0
    return -1 if step in _SHARPS[::-1][:-fifths] else 0


def respell(bar: Bar, fifths: int) -> int:
    """Re-read the notes without a printed accidental in key `fifths` (an accidental
    holds for its step and octave to the end of the bar). Returns the notes changed."""
    held: dict[tuple[str, str], int] = {}
    changed = 0
    for n in bar.notes():
        p = n.find("pitch")
        if p is None:
            continue
        step, octave = p.findtext("step"), p.findtext("octave")
        acc = n.find("accidental")
        alter_el = p.find("alter")
        cur = int(float(alter_el.text)) if alter_el is not None and alter_el.text else 0
        if acc is not None:
            held[(step, octave)] = cur
            continue
        want = held.get((step, octave), key_alter(fifths, step))
        if want != cur:
            changed += 1
            if alter_el is None:
                alter_el = etree.Element("alter")
                p.insert(1, alter_el)
            alter_el.text = str(want)
            if want == 0:
                p.remove(alter_el)
    return changed


def respell_key(bar: Bar, old: int, new: int) -> int:
    """The reader spelled the notes in key `old`, the bar is in key `new` (a misread key signature):
    a note that differs from what `old` and the accidentals before it in the bar give had a printed
    accidental and keeps its pitch (held for its step, octave and staff to the end of the bar); the
    others are re-read in `new`. Returns the notes changed."""
    held: dict[tuple, int] = {}
    changed = 0
    for n in bar.notes():
        p = n.find("pitch")
        if p is None:
            continue
        step = p.findtext("step")
        k = (step, p.findtext("octave"), n.findtext("staff", "1"))
        alter_el = p.find("alter")
        cur = int(float(alter_el.text)) if alter_el is not None and alter_el.text else 0
        if n.find("accidental") is not None or cur != held.get(k, key_alter(old, step)):
            held[k] = cur
            continue
        want = held.get(k, key_alter(new, step))
        if want != cur:
            changed += 1
            if alter_el is None:
                alter_el = etree.Element("alter")
                p.insert(1, alter_el)
            alter_el.text = str(want)
            if want == 0:
                p.remove(alter_el)
    return changed


def dedupe_unison(bar: Bar) -> int:
    """Two voices of a staff on one shared notehead (choir unison) are read as two
    notes: the later voice's copy becomes a <forward>. Returns the notes removed."""
    seen: set[tuple] = set()
    drop = set()
    for on, el in onsets(bar):
        if el.tag != "note" or el.find("rest") is not None or el.find("grace") is not None \
                or el.find("pitch") is None:
            continue
        k = (on, el.findtext("staff", "1"), el.findtext("pitch/step"), el.findtext("pitch/octave"),
             el.findtext("pitch/alter", "0"), el.findtext("duration"))
        if k in seen and el.find("chord") is None:
            drop.add(id(el))
        seen.add(k)
    if not drop:
        return 0
    items = []
    for i, el in enumerate(bar.items):
        if id(el) not in drop:
            items.append(el)
            continue
        nxt = bar.items[i + 1] if i + 1 < len(bar.items) else None
        if nxt is not None and nxt.tag == "note" and nxt.find("chord") is not None:
            nxt.remove(nxt.find("chord"))      # the chord's next note takes its place
            continue
        f = etree.Element("forward")
        etree.SubElement(f, "duration").text = el.findtext("duration")
        items.append(f)
    bar.items = items
    return len(drop)


def close_voice_gaps(bar: Bar, length: int | None) -> Bar:
    """homr sometimes places a voice's notes after the other staff's ones (a <backup>
    short or missing), so the voice runs past the bar end with gaps inside it. Such a
    voice whose durations fit the bar is laid out note after note; other voices keep their
    onsets. Returns the bar unchanged when no voice needs it."""
    if not length or any(el.tag == "attributes" for el in bar.items):
        return bar          # mid-bar clef changes: left alone
    voices: dict[tuple[str, str], list[tuple[int, etree._Element]]] = {}
    for on, el in onsets(bar):
        if el.tag == "note":
            voices.setdefault((el.findtext("staff", "1"), el.findtext("voice", "1")), []).append((on, el))
    fix = set()
    for k, evs in voices.items():
        main = [(on, el) for on, el in evs if el.find("chord") is None and el.find("grace") is None]
        durs = sum(int(el.findtext("duration", "0") or 0) for _, el in main)
        end = max((on + int(el.findtext("duration", "0") or 0) for on, el in main), default=0)
        if end > length and durs <= length:
            fix.add(k)
    if not fix:
        return bar
    out = Bar([], bar.source, bar.staves, dict(bar.clefs), bar.key, bar.time, bar.multirest,
              barlines=bar.barlines, low=bar.low)
    pos_total = 0
    for k, evs in sorted(voices.items(), key=lambda kv: (int(kv[0][0] or 1), kv[0][1])):
        if pos_total:
            b = etree.Element("backup")
            etree.SubElement(b, "duration").text = str(pos_total)
            out.items.append(b)
        pos = 0
        for on, el in evs:
            is_chord = el.find("chord") is not None
            main = not is_chord and el.find("grace") is None
            if main and k not in fix and on > pos:
                f = etree.Element("forward")
                etree.SubElement(f, "duration").text = str(on - pos)
                etree.SubElement(f, "voice").text = k[1]
                if bar.staves > 1:
                    etree.SubElement(f, "staff").text = k[0]
                out.items.append(f)
                pos = on
            out.items.append(el)
            if main:
                pos += int(el.findtext("duration", "0") or 0)
        pos_total = pos
    for on, el in onsets(bar):
        if el.tag == "direction":
            st = el.findtext("staff")
            add_direction(out, el, min(on, length), int(st) if st and st.isdigit() else None)
    return out


def _staff_of(el: etree._Element) -> int:
    return int(el.findtext("staff", "1") or 1)


def sounding(bar: Bar) -> dict[int, list[tuple[int, etree._Element]]]:
    """staff -> (onset, note) of the first note of every chord (no rests, no graces)."""
    out: dict[int, list[tuple[int, etree._Element]]] = {}
    for on, el in onsets(bar):
        if el.tag == "note" and el.find("rest") is None and el.find("chord") is None \
                and el.find("grace") is None:
            out.setdefault(_staff_of(el), []).append((on, el))
    return out


def keep_span(bar: Bar, start: int, end: int | None) -> Bar:
    """Copy of the bar with only what starts in [start, end): other notes become rests
    (a staff two singers share), their directions are dropped."""
    out = copy.deepcopy(bar)
    on_of = {id(el): on for on, el in onsets(out)}
    inside = lambda el: start <= on_of.get(id(el), 0) and (end is None or on_of.get(id(el), 0) < end)
    items = []
    for el in out.items:
        if el.tag == "direction" and not inside(el):
            continue
        if el.tag == "note" and el.find("rest") is None and not inside(el):
            if el.find("chord") is not None or el.find("grace") is not None:
                continue
            r = etree.Element("note")
            etree.SubElement(r, "rest")
            for tag in ("duration", "voice", "type", "dot", "time-modification", "staff"):
                for x in el.findall(tag):
                    r.append(copy.deepcopy(x))
            items.append(r)
            continue
        items.append(el)
    out.items = items
    return out


def dedupe_chord_marks(bar: Bar) -> int:
    """Articulations / fermatas once per chord, on its first note: the engines put a
    staccato on every note of a chord, MuseScore then stacks them. Returns the number
    removed."""
    removed = 0
    seen: set[str] = set()
    for el in bar.items:
        if el.tag != "note":
            continue
        if el.find("chord") is None:
            seen = set()
        for nt in el.findall("notations"):
            for art in nt.findall("articulations"):
                for a in list(art):
                    if a.tag in seen:
                        art.remove(a)
                        removed += 1
                    else:
                        seen.add(a.tag)
                if not len(art):
                    nt.remove(art)
            for f in nt.findall("fermata"):
                if "fermata" in seen:
                    nt.remove(f)
                    removed += 1
                seen.add("fermata")
            if not len(nt):
                el.remove(nt)
    return removed


GRACE_FLAGGED = ("eighth", "16th", "32nd")


def single_tremolos(bars: list[Bar]) -> int:
    """homr writes single-note tremolos (strokes through one stem) as two-note start / stop
    pairs; the truths have practically no two-note tremolos (Anastasia: 1 of 190)."""
    n = 0
    for bar in bars:
        for t in (t for note in bar.notes() for t in note.iter("tremolo")):
            if t.get("type") in ("start", "stop"):
                t.set("type", "single")
                n += 1
    return n


def fix_graces(bars: list[Bar]) -> tuple[int, int]:
    """Grace notes are printed with flags (eighth / 16th); the engines often miss them
    and write quarter. Those get the piece's most common flagged grace type; "graces"
    of half or whole length are misreads and are dropped. Returns (retyped, dropped)."""
    graces = [n for b in bars for n in b.notes() if n.find("grace") is not None]
    flagged = [n.findtext("type") for n in graces if n.findtext("type") in GRACE_FLAGGED]
    typ = Counter(flagged).most_common(1)[0][0] if flagged else "eighth"
    retyped = dropped = 0
    for b in bars:
        keep = []
        for el in b.items:
            if el.tag == "note" and el.find("grace") is not None:
                t = el.find("type")
                if t is not None and t.text in ("half", "whole", "breve"):
                    dropped += 1
                    continue
                if t is not None and t.text not in GRACE_FLAGGED + ("64th",):
                    t.text = typ
                    retyped += 1
                for d in el.findall("dot"):
                    el.remove(d)
            keep.append(el)
        if dropped:
            # a dropped grace that started a chord: its chord notes start the chord now
            for k, el in enumerate(keep):
                if el.tag == "note" and el.find("chord") is not None and el.find("grace") is not None:
                    prev = keep[k - 1] if k else None
                    if prev is None or prev.tag != "note" or prev.find("grace") is None:
                        el.remove(el.find("chord"))
        b.items = keep
    return retyped, dropped


# ----------------------------------------------------------------------------- beams

BEAM_LEVELS = {"eighth": 1, "16th": 2, "32nd": 3, "64th": 4, "128th": 5}
_AFTER_BEAM = ("notations", "lyric", "play", "listen")


def _beat_group(time: tuple[str, str] | None, D: int) -> tuple[int, bool]:
    """(beam group length in divisions, 4/4-like: two eighth beats may join)."""
    try:
        beats, btype = int(time[0]), int(time[1])
    except (TypeError, ValueError, IndexError):
        beats, btype = 4, 4
    unit = 4 * D // btype if btype else D
    if btype == 8 and beats % 3 == 0:
        return 3 * unit, False          # 6/8, 9/8, 12/8, 3/8: dotted quarters
    return unit, beats == 4 and btype == 4


def auto_beam(bar: Bar, time: tuple[str, str] | None, D: int) -> int:
    """Beam runs of unbeamed eighths and shorter by beat (MuseScore shows notes without
    <beam> with flags). Runs end at rests, longer notes, beat boundaries and notes that
    already have beams. In 4/4 two beats of plain eighths join (beats 1-2, 3-4).
    Returns the number of notes beamed."""
    group, join_halves = _beat_group(time, D)
    voices: dict[tuple[int, str], list[dict]] = {}
    cur = last = 0
    for el in bar.items:
        if el.tag == "note":
            chord = el.find("chord") is not None
            on = last if chord else cur
            if el.find("grace") is None:
                key = (_staff_of(el), el.findtext("voice", "1"))
                evs = voices.setdefault(key, [])
                if chord and evs and evs[-1]["on"] == on:
                    evs[-1]["notes"].append(el)
                else:
                    dur = int(el.findtext("duration", "0") or 0)
                    evs.append({"on": on, "dur": dur, "notes": [el],
                                "rest": el.find("rest") is not None,
                                "level": BEAM_LEVELS.get(el.findtext("type", ""), 0)})
                if not chord:
                    last = cur
                    cur += int(el.findtext("duration", "0") or 0)
        elif el.tag == "backup":
            cur -= int(el.findtext("duration", "0") or 0)
        elif el.tag == "forward":
            cur += int(el.findtext("duration", "0") or 0)
    beamed = 0
    for evs in voices.values():
        evs.sort(key=lambda e: e["on"])
        runs: list[list[dict]] = []
        for e in evs:
            ok = (not e["rest"] and e["level"] and e["dur"] > 0
                  and not any(n.find("beam") is not None for n in e["notes"]))
            if not ok:
                runs.append([])
                continue
            prev = runs[-1][-1] if runs and runs[-1] else None
            if prev and prev["on"] + prev["dur"] == e["on"] and prev["on"] // group == e["on"] // group:
                runs[-1].append(e)
            else:
                runs.append([e])
        runs = [r for r in runs if r]
        if join_halves:
            merged: list[list[dict]] = []
            for r in runs:
                p = merged[-1] if merged else None
                plain = lambda rr: len(rr) == 2 and all(x["level"] == 1 for x in rr) \
                    and rr[0]["on"] % group == 0
                if p and plain(p) and plain(r) and p[0]["on"] % (2 * group) == 0 \
                        and r[0]["on"] == p[0]["on"] + group:
                    p.extend(r)
                else:
                    merged.append(r)
            runs = merged
        for r in runs:
            if len(r) < 2:
                continue
            for k, e in enumerate(r):
                for lvl in range(1, e["level"] + 1):
                    has_prev = k > 0 and r[k - 1]["level"] >= lvl
                    has_next = k + 1 < len(r) and r[k + 1]["level"] >= lvl
                    if has_prev and has_next:
                        kind = "continue"
                    elif has_next:
                        kind = "begin"
                    elif has_prev:
                        kind = "end"
                    else:
                        kind = "forward hook" if k == 0 else "backward hook"
                    for n in e["notes"]:
                        b = etree.Element("beam", number=str(lvl))
                        b.text = kind
                        idx = next((i for i, c in enumerate(n) if c.tag in _AFTER_BEAM), len(n))
                        n.insert(idx, b)
                beamed += 1
    return beamed


def cues_to_rests(bar: Bar, staff: int, onsets_: set[int]) -> int:
    """Turn the notes of `staff` starting at the given onsets into rests (cue notes the
    player doesn't play). Returns the number of notes removed."""
    removed = 0
    items = []
    order = {id(el): on for on, el in onsets(bar)}
    for el in bar.items:
        if el.tag != "note" or int(el.findtext("staff", "1") or 1) != staff or \
                el.find("rest") is not None or order.get(id(el)) not in onsets_:
            items.append(el)
            continue
        removed += 1
        if el.find("chord") is not None or el.find("grace") is not None:
            continue            # the chord's first note becomes the rest; graces go
        r = etree.Element("note")
        etree.SubElement(r, "rest")
        for tag in ("duration", "voice", "type", "dot", "time-modification", "staff"):
            for x in el.findall(tag):
                r.append(copy.deepcopy(x))
        items.append(r)
    bar.items = items
    return removed
