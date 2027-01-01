"""Combine Audiveris layout/directions, crop-recognizer (homr by default) staff-group
transcriptions and printed text.

Per system:
1. bar count = vote between Audiveris and the crop readings of each staff group
2. per staff group and bar: the crop reading if its bar count matches and the bar's voices fill
   the time signature, else Audiveris (and vice versa, order is configurable)
3. clef/key from the group's primary source, time signature from the crops where printed
4. Audiveris wedges/tempo and layout text are attached by bar and onset
5. multi-measure rests are expanded from printed bar ranges ("15-17"), counts printed
   above the rest, or the crops' <multiple-rest>
6. bars are lined up with the printed bar numbers and cut marks ("[to] 97"): missing
   bars (cuts, unread multi-rest counts) become rest bars, so bar n is printed bar n
Then staff tracks become parts; percussion tracks are split by instrument labels.
"""
from __future__ import annotations

import copy
import re
from collections import Counter
from fractions import Fraction
from dataclasses import dataclass, field, replace
from itertools import combinations, count

from lxml import etree

from ..musicxml import PLAY_WORDS, _add_tie, close_ties, drop_duplicate_curves, drop_long_curves, join_sextuplets, play_techniques, slash_flams, slash_style, slurs_to_ties, tie_held_chords
from .ocr import DYNAMIC
from . import bars as B
from . import chords as CH
from . import vector as SL
from . import text as T
from . import vector_place as VP
from .layout import Page, System, where


@dataclass
class SysPlan:
    system: System
    index: int
    n: int = 0
    xs: list[tuple[float, float]] = field(default_factory=list)
    chosen: dict[int, list[B.Bar]] = field(default_factory=dict)      # group -> bars
    times: list[tuple[str, str] | None] = field(default_factory=list)
    labels: dict[tuple[int, int], str] = field(default_factory=dict)  # (group, bar) -> instrument
    label_on: dict[tuple[int, int], int] = field(default_factory=dict) # (group, bar) -> onset of the label
    pending: dict[tuple[int, int], str] = field(default_factory=dict) # "to Flute": from the next played bar
    cues: set[tuple[int, int]] = field(default_factory=set)           # (group, bar) cue notes removed
    printed: dict[int, int] = field(default_factory=dict)             # bar -> printed bar number
    jumps: dict[int, tuple[int, str]] = field(default_factory=dict)   # bar -> "[to] 97C" there
    lettered: dict[int, tuple[int, str]] = field(default_factory=dict) # bar -> printed "131A"
    mr: dict[int, tuple[str, int, int]] = field(default_factory=dict) # bar -> multi-rest evidence
    evidence: list[tuple[float, str, int, int]] = field(default_factory=list)  # x, kind, a, b
    aud: list[B.Bar] | None = None       # Audiveris bars of the system, if their count is n
    counts: tuple | None = None     # (bars planned, the counts the readers gave)
    beats: dict[tuple[int, int], list[tuple[float, int]]] = field(default_factory=dict)  # (group, bar) -> [(x, onset)]
    # vocal score: (group, bar) -> [(onset, singer)] from "DMITRY:" labels; bar -> text
    # of the voices not on a vocal staff (dialogue, stage directions)
    singers: dict[tuple[int, int], list[tuple[int, str]]] = field(default_factory=dict)
    voice_text: dict[int, list[etree._Element]] = field(default_factory=dict)
    drawn: bool = False     # the bar count is that of the drawn barlines (vector pages)


@dataclass
class Stats:
    bars: Counter = field(default_factory=Counter)      # chosen source per staff-group bar
    systems: Counter = field(default_factory=Counter)   # how the bar count was decided
    multirest_bars_added: int = 0
    alignment_bars_added: int = 0
    keys_respelled: int = 0
    crops_failed: int = 0
    cue_notes_removed: int = 0
    chord_symbols: int = 0
    slash_bars: int = 0
    octave_bars: int = 0
    repeat_bars: int = 0
    ties_copied: int = 0
    ties_curves: int = 0           # tie starts added from the vector curves
    words_dropped: int = 0
    times_set: int = 0
    pickup: bool = False
    letters: list = field(default_factory=list)   # lettered bars (n, "A") found by align_bars
    words: int = 0
    notes: list[str] = field(default_factory=list)
    failed_crops: list = field(default_factory=list)   # (system, group, staves, image, reasons)
    crops_expected: int = 0                    # of the failed: rests only, nothing to read
    lyrics: int = 0                # syllables attached to notes (vocal score)
    lyrics_unplaced: int = 0       # syllables with no note under them
    singer_labels: int = 0
    spoken: int = 0                # dialogue blocks found (kept as text or dropped)
    beamed: int = 0                # notes beamed by auto_beam
    dynamics: int = 0              # placed from the layout (vocal score)
    wedges: int = 0
    marks_unplaced: int = 0
    arts_by_x: int = 0             # .omr articulations placed on homr notes by image x (imgpos)
    chord_marks_deduped: int = 0   # repeated staccatos etc. on the notes of one chord
    dynamics_text: int = 0         # dynamics read as text (OCR) written as <dynamics>
    tremolos: int = 0              # three strokes found across a stem of a scanned page
    vector_pitches: int = 0        # pitches corrected from the head glyphs (vector pages)
    vector_bars: int = 0           # staff bars rebuilt from the drawing (vector pages, two staves)
    slurs: int = 0                 # slurs from the drawn curves (vector pages)
    slurs_to_ties: int = 0         # slurs between two equal pitches written as ties
    chord_ties: int = 0            # ties added to the other notes of a tied, held chord
    graces_retyped: int = 0        # flagless graces given the piece's grace type
    graces_dropped: int = 0        # half/whole "graces" (misreads)
    wedges_dropped: int = 0        # hairpins longer than max_wedge_bars / unpaired
    surplus: list | None = None    # (first system, last system, bars read too many (too few: negative) between two printed numbers)

    def to_dict(self) -> dict:
        return {"bars": dict(self.bars), "systems": dict(self.systems),
                "multirest_bars_added": self.multirest_bars_added,
                "alignment_bars_added": self.alignment_bars_added,
                "crops_failed": self.crops_failed, "words": self.words,
                "cue_notes_removed": self.cue_notes_removed,
                "crops_failed_rest_only": self.crops_expected,
                "lyrics": self.lyrics, "lyrics_unplaced": self.lyrics_unplaced,
                "singer_labels": self.singer_labels,
                "spoken": self.spoken, "beamed": self.beamed, "dynamics": self.dynamics,
                "wedges": self.wedges, "marks_unplaced": self.marks_unplaced,
                "chord_marks_deduped": self.chord_marks_deduped,
                "slurs_to_ties": self.slurs_to_ties, "slurs": self.slurs, "vector_pitches": self.vector_pitches, "vector_bars": self.vector_bars, "tremolos": self.tremolos, "ties_curves": self.ties_curves, "chord_ties": self.chord_ties, "dynamics_text": self.dynamics_text,
                "graces_retyped": self.graces_retyped, "graces_dropped": self.graces_dropped,
                "wedges_dropped": self.wedges_dropped,
                "notes": self.notes}


def _split_systems(part: etree._Element) -> list[int]:
    counts, cur = [], 0
    for m in part.findall("measure"):
        pr = m.find("print")
        if pr is not None and (pr.get("new-system") == "yes" or pr.get("new-page") == "yes") and cur:
            counts.append(cur)
            cur = 0
        cur += 1
    if cur:
        counts.append(cur)
    return counts


def audiveris_bars(books: list[etree._Element], systems: list[System], D: int
                   ) -> dict[tuple[int, int], list[B.Bar]]:
    """(global system index, logical part id) -> Audiveris bars of that system."""
    out: dict[tuple[int, int], list[B.Bar]] = {}
    for bi, root in enumerate(books):
        if root is None:
            continue                # this sheet's export failed: homr only there
        idx = [k for k, sy in enumerate(systems) if sy.book == bi and sy.stacks]
        parts = root.findall("part")
        if not parts or not idx:
            continue
        counts = _split_systems(parts[0])
        if len(counts) != len(idx):
            counts = [len(systems[k].stacks) for k in idx]
        for pi, part in enumerate(parts):
            bs = B.part_bars(part, D, "audiveris")
            pos = 0
            for k, c in zip(idx, counts):
                seg = bs[pos:pos + c]
                col = _fold_multirests(seg)
                # Audiveris writes a multi-rest as the count bar + count-1 empty bars; one bar
                # per stack lets its count meet homr's (the printed count expands it later)
                out[(k, pi + 1)] = col if len(col) == len(systems[k].stacks) != len(seg) else seg
                pos += c
    return out


def _fold_multirests(bars: list[B.Bar]) -> list[B.Bar]:
    out, skip = [], 0
    for b in bars:
        if skip and b.rest_only:
            skip -= 1
            continue
        skip = max(b.multirest - 1, 0)
        out.append(b)
    return out


def group_bars(aud: dict, systems: list[System]) -> dict[tuple[int, int], list[B.Bar] | None]:
    """(system, group) -> Audiveris bars of that staff group. Regrouped systems take
    their staves out of the Audiveris parts (and join them if they span several)."""
    out: dict[tuple[int, int], list[B.Bar] | None] = {}
    for k, sy in enumerate(systems):
        for gi, g in enumerate(sy.groups()):
            if not sy.regrouped:
                out[(k, gi)] = aud.get((k, sy.alogical[gi]))
                continue
            srcs: list[tuple[list[B.Bar] | None, list[int]]] = []
            for st in g:
                bars = aud.get((k, sy.alogical[st.apart])) if st.apart < len(sy.alogical) else None
                if srcs and srcs[-1][0] is bars:
                    srcs[-1][1].append(st.pstaff)
                else:
                    srcs.append((bars, [st.pstaff]))
            if any(not b for b, _ in srcs) or len({len(b) for b, _ in srcs}) != 1:
                out[(k, gi)] = None
            elif len(srcs) == 1 and srcs[0][1] == list(range(1, srcs[0][0][0].staves + 1)):
                out[(k, gi)] = srcs[0][0]
            else:
                out[(k, gi)] = [B.restaff([(b[i], keep) for b, keep in srcs])
                                for i in range(len(srcs[0][0]))]
    return out


def _clef_changed(bars: list[B.Bar], i: int) -> bool:
    """The clef in force at bar i differs (sign/line, any staff) from the system's first."""
    first, cur = bars[0].clefs, bars[i].clefs
    return any(first.get(s, c)[:2] != c[:2] for s, c in cur.items())


def _vote(a: int | None, crop_counts: list[int]) -> tuple[int, str]:
    votes = Counter(crop_counts)
    if a:
        votes[a] += 1
    if not votes:
        return 0, "none"
    best = max(votes.items(), key=lambda kv: (kv[1], kv[0] in crop_counts, kv[0]))[0]
    how = "agree" if len(votes) == 1 else ("crop" if best in crop_counts and best != a else "audiveris")
    return best, how


def _bar_at(plan: SysPlan, x: float) -> int:
    for i, (l, r) in enumerate(plan.xs):
        if x < r:
            return i
    return max(plan.n - 1, 0)


def _numbered_stacks(sy: System, labels: list[T.Placed]) -> int:
    """Audiveris stacks whose left barline has a bar number printed below it."""
    il = sy.staves[0].interline
    return sum(1 for st in sy.stacks
               if any(abs((pl.line.x + pl.line.right) / 2 - st.left) <= 2 * il for pl in labels))


def _counted(k: int, starts: list[tuple[int, bool] | None], letters: list | None) -> int | None:
    """Bars of system k by the numbers printed at its first bar and at the next system's (53 and 57: four bars).
    None: a number was not read, or a cut in the system skips bars."""
    if k + 1 >= len(starts) or starts[k] is None or starts[k + 1] is None or starts[k][1]:
        return None
    a, b = starts[k][0], starts[k + 1][0]
    return b - a + sum(1 for n, _ in letters or () if a <= n < b)


def _number_bar(plan: SysPlan, pl: T.Placed) -> int:
    """The bar a printed bar number belongs to: the one whose barline is within 3 staff spaces of its centre (98 % of
    the numbers in the part books; some end left of it, which made them collide with the bar before), else by x."""
    c = (pl.line.x + pl.line.right) / 2
    i = min(range(plan.n), key=lambda i: abs(plan.xs[i][0] - c))
    return i if abs(plan.xs[i][0] - c) <= 3 * pl.staff.interline else _bar_at(plan, _number_x(pl.line))


def _number_x(line: T.Line) -> float:
    """x that falls into the bar a printed bar number belongs to: numbers start at the
    barline or are centred on it ("244" under the barline, its left half in the bar before)."""
    return max(line.x + line.h, (line.x + line.right) / 2 + 0.3 * line.h)


def _onset_at(plan: SysPlan, bar: B.Bar, i: int, x: float, length: int | None) -> int:
    l, r = plan.xs[i]
    if not length or r <= l:
        return 0
    raw = max(0.0, min(1.0, (x - l) / (r - l))) * length
    ons = sorted({o for o, el in B.onsets(bar) if el.tag == "note"})
    if not ons:
        return 0
    return min(ons, key=lambda o: abs(o - raw))


def _main_time(song_time: list[tuple[int, str, str]], song_bars: int | None = None) -> tuple[str, str]:
    """The time signature that covers most bars of the song (entries in bar order; the last one up to the song's end)."""
    span: Counter = Counter()
    for (n, _, v), nxt in zip(song_time, song_time[1:] + [((song_bars or song_time[-1][0]) + 1, "", "")]):
        span[v] += max(nxt[0] - n, 1)
    return tuple(span.most_common(1)[0][0].split("/"))


def song_positions(spec: list[tuple[int, str, str]], letters: list, pickup: bool, n: int) -> list[str | None]:
    """The song setting in force at each of the n output bars (after align_bars: output bar j is
    printed position j + 1, or j with a pickup bar; lettered bars take positions of their own)."""
    def position(num: int, letter: str) -> int:
        # like align_bars: only lettered bars that exist count ("[to] 132C" skips 132A and 132B)
        return num + sum(1 for m, c in letters if m < num or (m == num and c <= letter))
    marks = sorted((position(num, letter), v) for num, letter, v in spec)
    out, cur, k = [], marks[0][1] if marks else None, 0
    for j in range(n):
        pos = j if pickup else j + 1
        while k < len(marks) and marks[k][0] <= pos:
            cur = marks[k][1]
            k += 1
        out.append(cur)
    return out


def apply_song_time(plans: list[SysPlan], spec: list[tuple[int, str, str]], D: int, stats: Stats) -> None:
    """The time signatures of the song's `time` row onto the aligned bars; rest bars planned
    in a misread time get the right length."""
    flat = [(p, i) for p in plans for i in range(p.n)]
    for (p, i), v in zip(flat, song_positions(spec, stats.letters, stats.pickup, len(flat))):
        t = tuple(v.split("/")) if v else None
        if t and p.times[i] != t:
            p.times[i] = t
            stats.times_set += 1
            length = B.bar_length(t, D)
            for gi, bars in p.chosen.items():
                old = bars[i]
                if old.rest_only and B.voice_lengths(old) and max(B.voice_lengths(old).values()) != length:
                    bars[i] = B.rest_bar(old.staves, length, D)
                    bars[i].items += [e for e in old.items if e.tag not in ("note", "backup", "forward")]
                    bars[i].clefs, bars[i].key, bars[i].source = old.clefs, old.key, old.source


def _head_count(bar: B.Bar) -> int:
    return sum(1 for n in bar.notes() if n.find("rest") is None and n.find("grace") is None)


def plan_systems(pages: list[Page], aud: dict, crop: dict, D: int, prefer: list[str],
                 stats: Stats, raw: bool = False, extra_votes: dict | None = None,
                 alts: dict | None = None, pick_mode: str = "agree",
                 weights: dict | None = None, song_time: list | None = None,
                 vector_bars: dict | None = None, perc_crop: bool = False,
                 heads: dict | None = None, letters: list | None = None,
                 recount: dict[int, int] | None = None, song_bars: int | None = None) -> list[SysPlan]:
    """raw: the crop reader's bars as read (no vote with Audiveris, no repairs); Audiveris
    bars only for groups whose crop failed. For comparing readers without homr tuning.
    extra_votes: {system index: bar count} of another layout provider (OLA), one more vote.
    alts: {reader name: crop bars like `crop`} of more crop readers (ensemble). Their bars join the
    candidates of systems where they read the planned bar count; among the candidates that fill
    their bar, the one that agrees most with all others wins (ties: crop, audiveris, alts).
    perc_crop: percussion staves take the crop reader's bars first, else Audiveris first (pipeline default
    `percussion_prefer: crop` since 2026-12-07: -102 on the 13 truth songs; R49's +180 predates the repairs).
    pick_mode "agree": score = own weight + sum of other readings' weight x agreement (weights per
    source: crop, audiveris, alt:<name>; default 1); "fallback": alts only where neither crop nor
    Audiveris fills the bar; "agree-keep": like agree, the crop reading always takes part.
    letters: the song's lettered bars (workbook row), for the bar count from the printed numbers.
    recount: {system index: bar count} that settles a system (see `recounts`).
    heads: vector.read_heads. On two-staff groups the reading with the printed number of heads goes first: a bar
    that lost notes is filled up with rests, so it adds up and would win by the reader's rank."""
    systems = [sy for p in pages for sy in p.systems]
    chords = {p.number: [c for c in p.chords if not c.small] for p in pages}
    plans: list[SysPlan] = []
    cur_time = None
    allowed = {tuple(v.split("/")) for _, _, v in song_time or ()}
    main_time = _main_time(song_time, song_bars) if song_time else None
    # the longest run of each time in the song: a misread carried past it falls back to the main time
    max_run: dict = {}
    for (n0, _, v), (n1, _, _) in zip(song_time or [], (song_time or [])[1:]):
        max_run[tuple(v.split("/"))] = max(max_run.get(tuple(v.split("/")), 0), n1 - n0)
    run = 0
    # bar numbers printed below each system (one per bar in parts that number every bar)
    labels: dict[int, list[T.Placed]] = {}
    firsts: dict[int, tuple[float, int]] = {}      # system -> (x, number) of its first bar number
    cuts: set[int] = set()
    for p in pages:
        pt = T.classify(p)
        cuts |= {id(pl.system) for pl, _ in pt.jumps}
        # below the system's start, or boxed above it (scores)
        for pl, v in [(pl, v) for pl, v in pt.numbers if not pl.above] + \
                [(pl, int(t)) for pl, t in pt.rehearsals if t.isdecimal()]:
            sy = pl.system
            if pl.line.x < pl.staff.left + 4 * pl.staff.interline:      # further right: the number of bar 2
                firsts[id(sy)] = min(firsts.get(id(sy), (float("inf"), 0)), (pl.line.x, v))
        for pl, _ in pt.numbers + pt.lettered + pt.jumps:
            if not pl.above:
                labels.setdefault(id(pl.system), []).append(pl)
    starts = [(firsts[id(sy)][1], id(sy) in cuts) if id(sy) in firsts and not sy.skip else None for sy in systems]

    def drawn_bars(sy) -> list:         # the barlines of each staff as drawn, [] unless every staff has as many
        found = [next((xs for t, xs, _ in (vector_bars or {}).get(sy.page, ()) if abs(t - st.top) < st.interline), [])
                 for st in sy.staves]
        return found if len({len(xs) for xs in found}) == 1 and found[0] else []
    # a book whose barlines are drawn in another way (Anastasia's PianoReduction: one bar per line found) shows it by
    # never agreeing with a reader; in Ghost 98 % of the systems do
    agree = [any(len(d[0]) == len(v) for gi in range(len(sy.groups())) for v in (aud.get((k, gi)), crop.get((k, gi))) if v)
             for k, sy in enumerate(systems) if not sy.skip and len(sy.staves) > 1 and (d := drawn_bars(sy))]
    trust_drawn = not raw and sum(agree) > len(agree) / 2
    for k, sy in enumerate(systems):
        plan = SysPlan(sy, k)
        if sy.skip:
            plans.append(plan)
            continue
        groups = sy.groups()
        a_bars = {gi: aud.get((k, gi)) for gi in range(len(groups))}
        a_n = max((len(v) for v in a_bars.values() if v), default=0) or None
        h_bars = {gi: crop.get((k, gi)) for gi in range(len(groups))}
        il = sy.staves[0].interline
        gap = (max(s.right for s in sy.staves) - sy.stacks[-1].right) / il if sy.stacks else 0
        if not raw and 2 <= gap < 8:
            # homr reads the courtesy key/time signature after the last barline as a rest
            # bar of its own; Audiveris leaves that space out of its stacks
            for gi, v in h_bars.items():
                if v and len(v) == len(sy.stacks) + 1 and v[-1].rest_only:
                    h_bars[gi] = v[:-1]
        tails = [v for v in h_bars.values() if v and len(v) == len(sy.stacks) + 1 >= 3]
        # the copy carries the courtesy key / time homr read there, or repeats a rhythm; a held
        # note repeated (tied whole notes, Ghost 13 Cello 55-56) is no copy
        copies = [v for v in tails if _note_seq(v[-1]) and _note_seq(v[-1]) == _note_seq(v[-2]) and (any(
            el.tag == "attributes" and (el.find("key") is not None or el.find("time") is not None)
            for el in v[-1].items) or len({on for on, el in B.onsets(v[-1]) if el.tag == "note"
                                           and el.find("rest") is None}) >= 2)]
        if not raw and 2 <= gap < 16 and copies and all(any(v is c for c in copies) or v[-1].rest_only for v in tails):
            # a wide courtesy key change (cancelling naturals + new key + time) that homr
            # fills with a copy of the bar before (Ghost 1a piano bar 8)
            for gi, v in h_bars.items():
                if any(v is t for t in tails):
                    h_bars[gi] = v[:-1]
        h_ns = [len(v) for v in h_bars.values() if v]
        if recount and k in recount and recount[k] not in (a_n, *h_ns):     # the narrow last bar (recounts)
            for d in (a_bars, h_bars):
                for gi, v in d.items():
                    d[gi] = v and v[:recount[k]]
            sy.stacks = sy.stacks[:recount[k]]
            a_n, h_ns = a_n and recount[k], [min(n, recount[k]) for n in h_ns]
        if raw:
            n, how = (Counter(h_ns).most_common(1)[0][0], "crop") if h_ns else (a_n or 0, "audiveris")
        else:
            n, how = _vote(a_n, h_ns + ([extra_votes[k]] if extra_votes and extra_votes.get(k) else []))
            if (c := _counted(k, starts, letters)) and c != n and c in {a_n, *h_ns} \
                    and not any(st.special == "MULTI_REST" for st in sy.stacks):
                n, how = c, "numbers"       # the readers differ: the printed bar numbers decide
        sy_labels = labels.get(id(sy), [])
        if not raw and a_n and how == "crop" and Counter(h_ns)[n] == 1 and a_n not in h_ns \
                and a_n == len(sy.stacks) >= 2 and len(sy_labels) <= a_n \
                and _numbered_stacks(sy, sy_labels) >= max(a_n - 1, 2):
            # one homr reading against Audiveris is a tie: parts that number every bar
            # decide it (homr splits bars at dashed barlines / long notes); more numbers
            # than stacks means Audiveris missed a barline
            n, how = a_n, "audiveris"
        if not raw and a_n and how == "crop" and Counter(h_ns)[n] == 1 and a_n not in h_ns \
                and a_n == len(sy.stacks) and any(st.special == "MULTI_REST" for st in sy.stacks) \
                and max(st.right for st in sy.staves) - sy.stacks[-1].right < 8 * il:
            # homr splits systems with multi-measure rests (at the key changes between them,
            # or the count read as a note): Audiveris' stacks are the better count there,
            # unless they stop short of the staff end (a missed barline)
            n, how = a_n, "audiveris"
        if n == 0 and sy.staves:
            # neither engine found a bar: a staff of multi-measure rests ("5" over "5-9").
            # One rest bar; expand_multirests / resegment_rest_systems count it out
            n, how = 1, "empty"
            for gi, group in enumerate(groups):
                bar = B.rest_bar(len(group), B.bar_length(cur_time, D), D)
                h_bars[gi] = [bar]
        vx, vt, v_times = None, [], False
        if not raw and vector_bars and sy.staves:
            # born-digital part: the printed barlines are the bar count and the bar x ranges
            # (multi-staff systems: piano and vocal staves are barred apart, only the times are taken, from the
            # staff with most of them: small digits are not read)
            vx, vt = max(((xs, ts) for t, xs, ts in vector_bars.get(sy.page, ()) if any(abs(t - s.top) < il for s in sy.staves)),
                         key=lambda v: len(v[1]), default=(None, []))
            # the page's time signatures are read from its glyphs; the one behind the last barline announces the next line's
            v_times = bool(vx) and any(ts for *_, ts in vector_bars.get(sy.page, ()))
            # one between two barlines ("|2/4|:") belongs to the bar behind them
            vt = [(max(x, a), t) for x, t in vt for a in [next((a for a, b in vx or () if x < b), None)] if a is not None]
            if vx and len(sy.staves) == 1:
                n, how = len(vx), "vector"
            else:
                vx = None
        drawn = drawn_bars(sy) if trust_drawn else []
        if vx is None and drawn:
            n, how = len(drawn[0]), "vector"
        stats.systems[how] += 1
        if recount and k in recount:
            n, how = recount[k], "recount"
            h_bars = {gi: _without_surplus(v, n) for gi, v in h_bars.items()}
        plan.drawn = how == "vector"
        plan.n, plan.counts = n, None if vx else (n, frozenset(c for c in (a_n, *h_ns) if c))
        if n == 0:
            plans.append(plan)
            continue
        # x-range per bar: Audiveris stacks if they match, else an even split
        staff_right = max(s.right for s in sy.staves) if sy.staves else 0
        if vx:
            plan.xs = vx
        elif drawn and all(len(xs) == n for xs in drawn):       # Audiveris may miss one barline and see one too many
            plan.xs = drawn[0]
        elif len(sy.stacks) == n:
            plan.xs = [(s.left, s.right) for s in sy.stacks]
        elif sy.stacks and len(sy.stacks) < n and staff_right - sy.stacks[-1].right >= 8 * il:
            # Audiveris missed the last barline(s): its stacks for the bars they cover, the
            # rest of the staff split among the bars it missed
            left, extra = sy.stacks[-1].right, n - len(sy.stacks)
            w = (staff_right - left) / extra
            plan.xs = [(s.left, s.right) for s in sy.stacks] + \
                [(left + i * w, left + (i + 1) * w) for i in range(extra)]
        else:
            left = sy.stacks[0].left if sy.stacks else min(s.left for s in sy.staves)
            right = sy.stacks[-1].right if sy.stacks else max(s.right for s in sy.staves)
            w = (right - left) / n
            plan.xs = [(left + i * w, left + (i + 1) * w) for i in range(n)]
        # time signature per bar: homr where printed, else carried, else Audiveris
        h_src = next((v for v in h_bars.values() if v and len(v) == n), None)
        a_src = next((v for v in a_bars.values() if v and len(v) == n), None)
        plan.aud = a_src
        for i in range(n):
            t = h_src[i].time if h_src and h_src[i].time else None
            # born-digital: the time signature printed in the bar (homr and Audiveris miss
            # some changes, Ghost 5 2/4 -> 4/4, and the bars of the missed time win the vote)
            printed_t = next((tt for x, tt in vt if plan.xs[i][0] <= x < plan.xs[i][1]), None)
            if v_times and cur_time:
                t = None        # homr's Bar.time is the time it carries, not one printed here
            t = printed_t or t
            if t is None:
                t = cur_time or (a_src[i].time if a_src else None)
            if allowed and t not in allowed:
                t = main_time       # the song never has this time: a misread
            run = run + 1 if t == cur_time and not (h_src and h_src[i].time) and not printed_t else 1
            if allowed and t != main_time and t in max_run and run > max_run[t]:
                t = main_time
            plan.times.append(t)
            cur_time = t
        for gi, group in enumerate(groups):
            if raw:
                src, s = (h_bars.get(gi), "crop") if h_bars.get(gi) else (a_bars.get(gi), "audiveris")
                chosen = []
                for i in range(n):
                    if src and i < len(src):
                        bar = copy.deepcopy(src[i])
                    else:
                        s = "rest"
                        bar = B.rest_bar(len(group), B.bar_length(plan.times[i], D), D)
                    stats.bars[s] += 1
                    bar.staves = max(bar.staves, len(group))
                    chosen.append(bar)
                plan.chosen[gi] = chosen
                continue
            hb = h_bars.get(gi) if h_bars.get(gi) and len(h_bars[gi]) == n else None
            ab = a_bars.get(gi) if a_bars.get(gi) and len(a_bars[gi]) == n else None
            order = prefer
            perc = all(st.clef == "PERCUSSION_CLEF" for st in group)
            if perc:
                # homr reads percussion staves as pitched (often with a C clef): its bars only
                # where Audiveris lacks the system's bar count (Ghost 20 Drums: 1180 vs 695 notes;
                # homr 0.7.1, two voices: homr first +180, homr as second candidate +60)
                order = ["crop", "audiveris"] if perc_crop else ["audiveris", "crop"]
                hb = None if ab and not perc_crop else hb and [B.to_unpitched(b) for b in hb]
            options = {"crop": hb, "audiveris": ab}
            alt_opts = {f"alt:{name}": [B.to_unpitched(b) for b in v] if perc else v
                        for name, d in (alts or {}).items() if (v := d.get((k, gi))) and len(v) == n}
            primary = next((options[s] for s in order if options.get(s)), None)
            chosen = []
            for i in range(n):
                length = B.bar_length(plan.times[i], D)
                bar_order, clef_src = order, primary
                seen = [s for s in order if options.get(s) and _clef_changed(options[s], i)]
                if len(seen) == 1 and len([s for s in order if options.get(s)]) == 2:
                    # a clef change inside the system that only one engine saw: the other
                    # one's pitches are read in the old clef there
                    bar_order = seen + [s for s in order if s != seen[0]]
                    clef_src = options[seen[0]]
                cands = [(s, B.close_voice_gaps(options[s][i], length) if s == "crop" else options[s][i])
                         for s in bar_order if options.get(s)]
                cands += [(s, B.close_voice_gaps(v[i], length)) for s, v in alt_opts.items()]
                l, r = plan.xs[i]
                ids = {st.id for st in group}
                printed = any(c.staff in ids and l <= c.x + c.w / 2 < r for c in chords.get(sy.page, ()))
                if printed:
                    # noteheads are printed: a rest-only reading lost a voice whose rhythm
                    # didn't add up (Audiveris), the other engine's notes are better
                    with_notes = [(s, b) for s, b in cands if not b.rest_only]
                    cands = with_notes + [c for c in cands if c not in with_notes]
                ok = [(s, b) for s, b in cands if B.bar_ok(b, length, side_voices=s == "crop")]
                ranked = ok[0][1] if ok else None       # the choice by the reader's rank alone
                if len(ok) > 1 and len(group) == 2 and not perc and (heads or {}).get(sy.page):
                    want = sum(1 for x, y in heads[sy.page] if l <= x < r and any(
                        min(sy.staves, key=lambda t: max(t.top - y, y - t.bottom, 0)) is t for t in group))
                    ok.sort(key=lambda c: abs(_head_count(c[1]) - want))
                st_i = sy.stacks[i] if i < len(sy.stacks) else None
                if vx:      # printed bars: the Audiveris stack in this bar
                    st_i = next((st for st in sy.stacks if l <= (st.left + st.right) / 2 < r), None)
                multirest = st_i is not None and st_i.special == "MULTI_REST" and \
                    (vx is not None or plan.xs[i] == (st_i.left, st_i.right))
                if multirest:
                    # Audiveris' multi-rest (its stack kept for this bar): homr reads the printed
                    # count above it as notes. Its rest bar, else a rest bar of the right length
                    ab_i = options["audiveris"][i] if options.get("audiveris") else None
                    ok = [("audiveris", ab_i)] if ab_i is not None and ab_i.rest_only else \
                        [("rest", B.rest_bar(len(group), length, D))]
                if pick_mode == "fallback" and any(not s.startswith("alt:") for s, _ in ok):
                    ok = [c for c in ok if not c[0].startswith("alt:")]
                if pick_mode == "agree-keep" and not multirest:
                    # homr's reading stays a candidate even when its voices don't fill the bar
                    ok += [c for c in cands if c[0] == "crop" and not c[1].empty and c not in ok]
                if alt_opts and pick_mode.startswith("agree") and len(ok) >= 2:
                    # ensemble: the full bar that agrees most with every other reading
                    if printed:
                        ok = [c for c in ok if not c[1].rest_only] or ok
                    sigs = [B.signature(b) for _, b in cands]
                    w = [(weights or {}).get(s, 1.0) for s, _ in cands]
                    score = {id(b): w[j] + sum(w[m] * B.similarity(sigs[j], sigs[m])
                                               for m in range(len(cands)) if m != j)
                             for j, (_, b) in enumerate(cands)}
                    pick = max(ok, key=lambda c: (round(score[id(c[1])], 6), -ok.index(c)))
                else:
                    pick = (ok[0] if ok else None) or next(((s, b) for s, b in cands if not b.empty), None)
                if pick is None:
                    # neither source has this system's bar count: best effort by position
                    loose = [v for v in ((a_bars.get(gi), h_bars.get(gi)) if perc else (h_bars.get(gi), a_bars.get(gi))) if v]
                    src = next((v for v in loose if i < len(v)), None)
                    if src:
                        pick = ("fallback", B.to_unpitched(src[i]) if perc and src is h_bars.get(gi) else src[i])
                    else:
                        pick = ("rest", B.rest_bar(len(group), length, D))
                s, bar = pick
                stats.bars[s] += 1
                bar = copy.deepcopy(bar)
                bar.ranked_rest = heads is not None and len(group) == 2 and ranked is not None and ranked.rest_only
                bar.staves = max(bar.staves, len(group))
                bar.low = any(b.low for b in a_bars.get(gi) or ())      # homr does not read the 8
                if clef_src is not None:
                    bar.clefs = dict(clef_src[i].clefs) or bar.clefs
                    bar.key = clef_src[i].key if clef_src[i].key is not None else bar.key
                a_key = ab[i].key if ab else None
                h_key = hb[i].key if hb else None
                if s == "crop" and str(a_key) == "0" and h_key not in (None, "0"):
                    # homr reads a key of naturals only (a change to C) as sharps, where
                    # Audiveris reads no key: homr's notes are re-read in C (elsewhere
                    # homr's key is the better one: Audiveris drops faint flats)
                    B.respell(bar, int(a_key))
                    bar.key = bar.read_key = a_key
                    stats.keys_respelled += 1
                # Audiveris directions (wedges, tempo; R58: no dynamics) onto non-Audiveris bars
                if s != "audiveris" and bar.source != "audiveris" and a_n:   # a fallback bar may be Audiveris'
                    src = a_bars.get(gi)
                    if src:
                        j = i if len(src) == n else min(len(src) - 1, round(i * len(src) / n))
                        for on, el in B.onsets(src[j]):
                            # no Audiveris dynamics: homr's reading stands where it has one (writing both
                            # +370), and where it has none they are two thirds made up (R58: 160 of 237 on
                            # `r56-b`, -127 without them); the `.omr` ones (R54) fill those bars instead
                            if el.tag == "direction" and el.find("direction-type/dynamics") is not None:
                                continue
                            if el.tag == "direction":
                                st = el.findtext("staff")
                                B.add_direction(bar, el, on, int(st) if st and st.isdigit() else None)
                        if len(src) == n:
                            stats.ties_copied += B.copy_ties(bar, src[i])
                            if vector_bars is None:     # scans: homr misses marks below the staff
                                B.copy_marks(bar, src[i])
                chosen.append(bar)
            plan.chosen[gi] = chosen
        plans.append(plan)
    return plans


ART_TAG = {"ACCENT": "accent", "TENUTO": "tenuto", "MARCATO": "strong-accent",
           "MARCATO_BELOW": "strong-accent", "STACCATO": "staccato"}
STACCATO_GRADE = 0.8    # Audiveris makes up dots: below this ctx-grade +37 more (r51-b vs r51-d)
IMGPOS = re.compile(r"imgpos:\s*(-?\d+(?:\.\d+)?),")


def _imgpos_x(note: etree._Element) -> float | None:
    for c in note:
        if c.tag is etree.Comment and (m := IMGPOS.search(c.text or "")):
            return float(m.group(1))
    return None


def place_arts(plans: list[SysPlan], pages: list[Page], stats: Stats,
               kinds: tuple[str, ...] = ("accent", "strong-accent", "tenuto", "staccato")) -> None:
    """R51: the `.omr` articulations onto homr's notes by image x (homr's `imgpos` comment, crop
    pixels, plus the crop's left edge as `_crop_jobs` cuts it) on the same staff, where that onset
    has no such mark yet; staccatos only from ctx-grade STACCATO_GRADE up. Onset + pitch matching (`copy_marks`) misses them where homr splits
    voices / chords differently from Audiveris."""
    by_page = {p.number: p for p in pages}
    for plan in plans:
        page = by_page.get(plan.system.page)
        if page is None or not plan.chosen or plan.system.skip:
            continue
        for gi, g in enumerate(plan.system.groups()):
            if gi not in plan.chosen:
                continue
            il = g[0].interline
            # shortcut: page and 300 dpi image pixels taken as equal (Audiveris reads the same raster)
            left = max(0, int(min(s.left for s in g) - 3 * il))
            sid = {st.id: si for si, st in enumerate(g, start=1)}
            notes = []      # (page x, staff, onset, note, bar)
            for bar in plan.chosen[gi]:
                for on, n in B.onsets(bar):
                    if n.tag == "note" and n.find("rest") is None and n.find("grace") is None \
                            and (x := _imgpos_x(n)) is not None:
                        notes.append((left + x, int(n.findtext("staff", "1") or 1), on, n, bar))
            if not notes:
                continue
            for a in page.arts:
                tag = ART_TAG.get(a.shape)
                if tag not in kinds or a.staff not in sid:
                    continue
                if tag == "staccato" and a.grade < STACCATO_GRADE:
                    continue
                cx = a.x + a.w / 2
                cand = [t for t in notes if t[1] == sid[a.staff]]
                if not cand:
                    continue
                x, staff, on, n, bar = min(cand, key=lambda t: abs(t[0] - cx))
                if abs(x - cx) > 0.8 * il:
                    continue
                same = [m for o, m in B.onsets(bar) if o == on and m.tag == "note"
                        and int(m.findtext("staff", "1") or 1) == staff]
                if any(m.find(f"notations/articulations/{tag}") is not None for m in same):
                    continue
                nt = n.find("notations")
                if nt is None:
                    nt = etree.SubElement(n, "notations")
                arts = nt.find("articulations")
                if arts is None:
                    arts = etree.SubElement(nt, "articulations")
                etree.SubElement(arts, tag)
                stats.arts_by_x += 1


DYN_GRADE = 0.8    # R54: all grades +1 (r54-a), from 0.6 -11, from 0.8 / 0.9 -19 (r54-c / r54-d)


def place_dynamics(plans: list[SysPlan], pages: list[Page], stats: Stats) -> None:
    """R54: the `.omr` dynamics Audiveris drops at its export, onto the homr note of their staff
    nearest in image x (`imgpos`) inside the bar the glyph's x lies in, only where that staff of
    the bar has no dynamic yet (homr's and the exported ones win, R40 / R49)."""
    from . import vocal as V
    on_page: dict[int, list] = {}
    for p in plans:
        if p.n and p.chosen and not p.system.skip:
            on_page.setdefault(p.system.page, []).append(p)
    for page in pages:
        for mk in page.marks:
            if mk.kind != "dynamics" or mk.grade < DYN_GRADE:
                continue
            plan = V._system_of(page, on_page.get(page.number, []), mk.cy)
            if plan is None:
                continue
            sy = plan.system
            gi, staff, placement = V._owner(sy, mk.cy)
            i = V._bar_index(plan, mk.x + mk.w / 2)
            if gi not in plan.chosen or i is None or i >= len(plan.chosen[gi]):
                continue
            g = sy.groups()[gi]
            bar = plan.chosen[gi][i]
            if any(e.tag == "direction" and e.find("direction-type/dynamics") is not None
                   and int(e.findtext("staff", "1") or 1) == staff for e in bar.items):
                continue
            if _put_dynamic(bar, g, staff, placement, mk.x + mk.w / 2, mk.shape):
                stats.dynamics += 1


def _put_dynamic(bar: B.Bar, g, staff: int, placement: str, x: float, shape: str) -> bool:
    """A dynamic onto the homr note of `staff` nearest to image x (`imgpos`); False: no such note."""
    from . import vocal as V
    left = max(0, int(min(s.left for s in g) - 3 * g[0].interline))
    cand = [(left + nx, on) for on, n in B.onsets(bar)
            if n.tag == "note" and n.find("rest") is None and n.find("grace") is None
            and int(n.findtext("staff", "1") or 1) == staff and (nx := _imgpos_x(n)) is not None]
    if not cand:
        return False
    on = min(cand, key=lambda t: abs(t[0] - x))[1]
    B.add_direction(bar, V._dynamics_el(shape, placement), on, staff)
    return True


TEXT_DYNAMIC = re.compile(r"p{1,4}|mp|mf|f{1,4}|sfz|sffz|sf|fp|sfp|fz|rfz")


def place_text_dynamics(plans: list[SysPlan], pages: list[Page], stats: Stats) -> int:
    """D12: Audiveris often files a bold italic `mf` / `f` under the staff as a lyric text atom; no
    other step turns a one-letter text into a dynamic. Such an atom becomes a dynamic (placed like
    R54) where its bar has none of that token. Returns the number added."""
    from . import vocal as V
    on_page: dict[int, list] = {}
    for p in plans:
        if p.n and p.chosen and not p.system.skip:
            on_page.setdefault(p.system.page, []).append(p)
    n = 0
    for page in pages:
        for t in page.texts:
            tok = t.value.strip()
            if t.font == "ocr" or not TEXT_DYNAMIC.fullmatch(tok):
                continue
            cx, cy = t.x + t.w / 2, t.y + t.h / 2
            plan = V._system_of(page, on_page.get(page.number, []), cy)
            if plan is None:
                continue
            gi, staff, placement = V._owner(plan.system, cy)
            i = V._bar_index(plan, cx)
            if gi not in plan.chosen or i is None or i >= len(plan.chosen[gi]):
                continue
            bar = plan.chosen[gi][i]
            if any(e.tag == "direction" and e.find(f"direction-type/dynamics/{tok}") is not None for e in bar.items):
                continue
            if _put_dynamic(bar, plan.system.groups()[gi], staff, placement, cx, "DYNAMICS_" + tok.upper()):
                n += 1
    stats.dynamics += n
    return n


READ_ATTR, AGREE_ATTR = "omrbench-read", "omrbench-agree"   # internal; transcribe.share_marks removes them


def tag_read_dynamics(plans: list[SysPlan]) -> None:
    """D9: mark the dynamics the bar's reader (homr crop / Audiveris export) wrote."""
    for p in plans:
        for g in p.chosen.values():
            for bar in g:
                if bar.source in ("crop", "audiveris"):
                    for el in bar.items:
                        if el.tag == "direction" and el.find("direction-type/dynamics") is not None:
                            el.set(READ_ATTR, "1")


def reader_agreement(plans: list[SysPlan], pages: list[Page]) -> int:
    """D9: a dynamic that two of homr / the Audiveris export, an `.omr` glyph (any grade) and a
    Tesseract word (any confidence) read in its bar gets AGREE_ATTR: R42 (`drop_lone_marks`) keeps it
    even when no other book has it (simulated 51 right : 15 wrong, alone 28 : 72). Returns the count."""
    from . import ocr, vocal as V
    seen: dict[tuple[int, int, int], set] = {}     # (plan id, group, bar) -> {(reader, token)}
    on_page: dict[int, list] = {}
    for p in plans:
        if p.n and p.chosen and not p.system.skip:
            on_page.setdefault(p.system.page, []).append(p)

    def note(page, x, cy, reader, tok):
        p = V._system_of(page, on_page.get(page.number, []), cy)
        if p is None:
            return
        gi = V._owner(p.system, cy)[0]
        i = V._bar_index(p, x)
        if gi in p.chosen and i is not None:
            seen.setdefault((id(p), gi, i), set()).add((reader, tok))
    for page in pages:
        for mk in page.marks:
            if mk.kind == "dynamics" and "_" in mk.shape:
                note(page, mk.x + mk.w / 2, mk.cy, "omr", mk.shape.split("_", 1)[1].lower())
        for wd in page.ocr_words:
            t = ocr._EDGE.sub("", wd["text"].strip())
            if ocr.DYNAMIC.fullmatch(t):
                note(page, wd["x"] + wd["w"] / 2, wd["y"] + wd["h"] / 2, "ocr", t)
    n = 0
    for p in plans:
        for gi, g in p.chosen.items():
            for i, bar in enumerate(g):
                got = seen.get((id(p), gi, i), set())
                for el in bar.items:
                    d = el.find("direction-type/dynamics") if el.tag == "direction" else None
                    if d is None or not len(d):
                        continue
                    tok = d[0].tag
                    if (el.get(READ_ATTR) is not None) + (("omr", tok) in got) + (("ocr", tok) in got) >= 2:
                        el.set(AGREE_ATTR, "1")
                        n += 1
    return n


def _rested_cues(bar: B.Bar, staff: int, length: int | None) -> set[int]:
    """Onsets of the notes on `staff` when another voice there rests the whole bar: the
    player rests, the notes above the rest are a cue (printed full size in these parts)."""
    voices: dict[str, list] = {}
    for on, el in B.onsets(bar):
        if el.tag == "note" and int(el.findtext("staff", "1") or 1) == staff \
                and el.find("chord") is None and el.find("grace") is None:
            voices.setdefault(el.findtext("voice", "1"), []).append(el)
    if len(voices) < 2:
        return set()
    def whole_rest(els) -> bool:
        return len(els) == 1 and els[0].find("rest") is not None and (
            els[0].find("rest").get("measure") == "yes" or els[0].findtext("type") == "whole"
            or (length is not None and int(els[0].findtext("duration", "0") or 0) == length))
    rest_voices = {v for v, els in voices.items() if whole_rest(els)}
    if not rest_voices or len(rest_voices) == len(voices):
        return set()
    return {on for on, el in B.onsets(bar) if el.tag == "note" and el.find("rest") is None
            and int(el.findtext("staff", "1") or 1) == staff
            and el.findtext("voice", "1") not in rest_voices}


def drop_cues(plans: list[SysPlan], pages: list[Page], D: int, stats: Stats) -> None:
    """Cue notes (small heads, Audiveris small-chord) become rests: they show what another
    instrument plays, the player doesn't play them. Bars with only cue chords on a staff
    lose all its notes; in mixed bars the chords are matched to note onsets by x order."""
    by_page = {p.number: p for p in pages}
    for plan in plans:
        if not plan.n or not plan.chosen:
            continue
        page = by_page.get(plan.system.page)
        if page is None:
            continue
        for gi, g in enumerate(plan.system.groups()):
            if gi not in plan.chosen:
                continue
            for si, st in enumerate(g, start=1):
                il = st.interline
                chords = [c for c in page.chords if c.staff == st.id
                          and c.x > st.header + 2.5 * il and (not c.small or c.grade >= 0.7)]
                for i in range(plan.n):
                    l, r = plan.xs[i]
                    rested = _rested_cues(plan.chosen[gi][i], si, B.bar_length(plan.times[i], D))
                    if rested:
                        removed = B.cues_to_rests(plan.chosen[gi][i], si, rested)
                        stats.cue_notes_removed += removed
                        plan.cues.add((gi, i))
                        continue
                    here = sorted((c for c in chords if l <= c.x + c.w / 2 < r), key=lambda c: c.x)
                    normal = [c for c in here if not c.small]
                    # a small chord right before a normal one is a grace note, not a cue
                    small = [c for c in here if c.small and not any(
                        0 <= n.x - (c.x + c.w) <= 4 * il for n in normal)]
                    if not small:
                        continue
                    bar = plan.chosen[gi][i]
                    ons = sorted({on for on, el in B.onsets(bar) if el.tag == "note"
                                  and el.find("rest") is None and el.find("grace") is None
                                  and int(el.findtext("staff", "1") or 1) == si})
                    if not ons:
                        continue
                    if not normal:
                        # Audiveris may miss the real notes too (and read a rest as a
                        # small chord): the cue chords must account for the bar's notes
                        if len(small) != len(ons) and not (len(small) >= 2 and 2 * len(small) >= len(ons)):
                            continue
                        drop = set(ons)
                    else:
                        events: list[tuple[float, bool]] = []
                        for c in here:
                            if events and abs(c.x - events[-1][0]) < 0.8 * il:
                                continue    # same chord
                            events.append((c.x, c in small))
                        # only when every chord pairs with a note onset; a guess by x
                        # would turn played notes into rests
                        if len(events) != len(ons):
                            continue
                        drop = {on for on, (_, sm) in zip(ons, events) if sm}
                    removed = B.cues_to_rests(bar, si, drop)
                    if removed:
                        stats.cue_notes_removed += removed
                        plan.cues.add((gi, i))


PLAY = re.compile(r"^\[?play\]?\.?$", re.I)
MAX_CUE_BARS = 16
# another part's name printed over full-size cue notes ("Cl.", "Pno.", "Cond.")
CUE_LABEL = re.compile(r"^\(?(?:cl|clar|fl|ob|bsn|hn|tpt|tbn|pno|kbd|gtr|vln|vc|vla|util|cond|sax|"
                       r"perc|str|voc)\.?\)?$", re.I)
PLAY_OR_LABEL = re.compile(f"{PLAY.pattern}|{CUE_LABEL.pattern}", re.I)


def drop_play_cues(plans: list[SysPlan], pages: list[Page], stats: Stats,
                   lines: list[tuple[int, float, float, str]] | None = None) -> None:
    """Full-size cue notes: from another part's label ("Cl.") up to the word "Play" the notes
    belong to that part and become rests (user 2026-10-18). Without a "Play" within MAX_CUE_BARS
    nothing changes. `lines`: (page, x, y, text) from the PDF text layer of vector pages, used there
    instead of Audiveris' text (which places "Play" by its left edge, often in the bar before)."""
    by_sys = {id(p.system): p for p in plans}
    order = {id(p): k for k, p in enumerate(plans)}
    running = T.running_headers(pages)
    events: list[tuple[int, int, int, bool]] = []    # (plan, bar, group, is_play)
    for page in pages if lines is None else ():
        for pl in T.classify(page, False, running).words:
            plan = by_sys.get(id(pl.system))
            text = pl.line.text.strip()
            if plan and plan.n and (PLAY.match(text) or CUE_LABEL.match(text)):
                gi, _ = _group_of(pl.system, pl.staff.id)
                events.append((order[id(plan)], _bar_at(plan, pl.line.x + 1), gi, bool(PLAY.match(text))))
    by_page = {p.number: p for p in pages}
    for pn, x, y, text in lines or ():
        hit = T._staff_below(by_page[pn].systems, y) if pn in by_page else None
        plan = by_sys.get(id(hit[0])) if hit else None
        if plan and plan.n:
            gi, _ = _group_of(hit[0], hit[1].id)
            events.append((order[id(plan)], _bar_at(plan, x + 1), gi, bool(PLAY.match(text))))
    events.sort()
    for gi in {e[2] for e in events}:
        start = None
        for k, i, _, play in [e for e in events if e[2] == gi]:
            if not play:
                start = start or (k, i)
                continue
            if start is None or sum(p.n for p in plans[start[0]:k]) - start[1] + i > MAX_CUE_BARS:
                start = None
                continue
            for pk in range(start[0], k + 1):
                plan = plans[pk]
                if gi not in plan.chosen:
                    continue
                lo = start[1] if pk == start[0] else 0
                hi = i if pk == k else plan.n
                for bi in range(lo, hi):
                    bar = plan.chosen[gi][bi]
                    for si in {int(el.findtext("staff", "1") or 1) for el in bar.items if el.tag == "note"}:
                        ons = {on for on, el in B.onsets(bar) if el.tag == "note" and el.find("rest") is None
                               and int(el.findtext("staff", "1") or 1) == si}
                        stats.cue_notes_removed += B.cues_to_rests(bar, si, ons)
                    plan.cues.add((gi, bi))
            start = None


TYPES = {Fraction(6): ("whole", 1), Fraction(4): ("whole", 0), Fraction(3): ("half", 1), Fraction(2): ("half", 0),
         Fraction(3, 2): ("quarter", 1), Fraction(1): ("quarter", 0), Fraction(3, 4): ("eighth", 1),
         Fraction(1, 2): ("eighth", 0), Fraction(1, 4): ("16th", 0)}


def slash_bar(sb: SL.SlashBar, old: B.Bar, D: int) -> B.Bar | None:
    """The bar of a slash reading: slashes on the middle line (B4), the old bar's directions kept.
    Drum events (`pos`) give unpitched chords in voice 1 (stems up) / 2 (down) after a <backup>."""
    items = [e for e in old.items if e.tag in ("direction", "harmony")]
    voice, on = 1, 0
    perc = old.clefs.get(1, ("",))[0] == "percussion"       # a pitch would switch the drum legend off (Ghost 12)
    for ev in sb.events:
        if ev.dur not in TYPES:
            return None
        if ev.voice != voice:
            items.append(etree.Element("backup"))
            etree.SubElement(items[-1], "duration").text = str(on)
            voice, on = ev.voice, 0
        on += int(ev.dur * D)
        typ, dots = TYPES[ev.dur]
        for k, pos in enumerate(ev.pos or ("B4",)):
            n = etree.Element("note")
            if k:
                etree.SubElement(n, "chord")
            if ev.kind == "rest":
                etree.SubElement(n, "rest")
            else:
                un = bool(ev.pos) or perc
                pitch = etree.SubElement(n, "unpitched" if un else "pitch")
                etree.SubElement(pitch, "display-step" if un else "step").text = pos[0]
                etree.SubElement(pitch, "display-octave" if un else "octave").text = pos[1:]
            etree.SubElement(n, "duration").text = str(int(ev.dur * D))
            for kind, on_ in (("stop", ev.tie_stop), ("start", ev.tie_start)):
                if on_:
                    etree.SubElement(n, "tie", type=kind)
            etree.SubElement(n, "voice").text = str(ev.voice)
            etree.SubElement(n, "type").text = typ
            for _ in range(dots):
                etree.SubElement(n, "dot")
            if ev.kind != "rest":
                etree.SubElement(n, "stem").text = "up" if ev.pos and ev.voice == 1 else "down"
                if not ev.pos:
                    etree.SubElement(n, "notehead").text = "diamond" if ev.hollow else "slash"      # as in the truths
                if ev.tie_start or ev.tie_stop or (ev.marks and not k):
                    nt = etree.SubElement(n, "notations")
                    for kind, on_ in (("stop", ev.tie_stop), ("start", ev.tie_start)):
                        if on_:
                            etree.SubElement(nt, "tied", type=kind)
                    if ev.marks and not k:
                        B.put_marks(n, list(dict.fromkeys(ev.marks)))
            items.append(n)
    return B.Bar(items, "drums" if any(e.pos for e in sb.events) else "slash", old.staves, dict(old.clefs),
                 old.key, old.time)


def _kit_pos(step: int) -> str:
    """Audiveris head pitch (0 = middle line, B4 on a percussion staff; up is negative) -> "C5"."""
    n = 34 - step          # 7 * 4 + 6 = B4
    return f"{'CDEFGAB'[n % 7]}{n // 7}"


def _rests(gap: Fraction) -> list[Fraction]:
    out = []
    while gap > 0:
        d = max((t for t in TYPES if t <= gap), default=None)
        if d is None:
            return []
        out.append(d)
        gap -= d
    return out


def kit_events(chords: list, rests: list, L: Fraction, right: float, il: float) -> list[SL.Event] | None:
    """R45f: a scanned kit bar rebuilt from Audiveris' head chords (stems up = voice 1, down = voice 2)
    when its own rhythm is broken. Onsets: walk the x-columns of chords and rests, each one as long as
    its shortest member; if that does not add up to the bar (an unread rest), a voice whose notes alone
    fill the bar gives the onsets and the others are placed by x between them. None: nothing that fits."""
    cs = [c for c in chords if not c.small and c.stem and c.steps and c.dur]
    if not cs or len(cs) < len([c for c in chords if not c.small]):
        return None
    evs = sorted(cs + [r for r in rests if r.dur], key=lambda c: c.x + c.w / 2)
    cols: list[list] = []
    for c in evs:
        cx = c.x + c.w / 2
        if cols and cx - (cols[-1][0].x + cols[-1][0].w / 2) < 0.6 * il:
            cols[-1].append(c)
        else:
            cols.append([c])
    xs = [col[0].x + col[0].w / 2 for col in cols]
    on, ons = Fraction(0), []
    for col in cols:
        ons.append(on)
        on += min(c.dur for c in col)
    if on != L:
        ons = None
        for stem in ("down", "up"):
            v = [k for k, col in enumerate(cols) if any(c in cs and c.stem == stem for c in col)]
            durs = [min(c.dur for c in cols[k] if c in cs and c.stem == stem) for k in v]
            if v and v[0] == 0 and sum(durs) == L:
                pts = [(xs[k], sum(durs[:j])) for j, k in enumerate(v)] + [(right, L)]
                grid = max(min(c.dur for c in cs), Fraction(1, 4))
                ons = []
                for x in xs:
                    (x0, o0), (x1, o1) = next((a, b) for a, b in zip(pts, pts[1:]) if x < b[0] or b is pts[-1])
                    t = o0 + (o1 - o0) * Fraction(max(0.0, min(1.0, (x - x0) / (x1 - x0 or 1)))).limit_denominator(64)
                    ons.append(round(t / grid) * grid)
                break
        if ons is None:
            return None
    out: list[SL.Event] = []
    for voice, stem in ((1, "up"), (2, "down")):
        notes = sorted(((ons[k], col) for k, col in enumerate(cols) if any(c in cs and c.stem == stem for c in col)),
                       key=lambda t: t[0])
        if voice == 2 and not notes:
            break
        t = Fraction(0)
        for o, col in notes:
            mine = [c for c in col if c in cs and c.stem == stem]
            if o < t:
                return None
            out += [SL.Event(0, "rest", d, voice=voice) for d in _rests(o - t)]
            d = min(c.dur for c in mine)
            out.append(SL.Event(mine[0].x + mine[0].w / 2, "drum", d, voice=voice,
                                pos=tuple(dict.fromkeys(_kit_pos(s) for c in mine for s in c.steps))))
            t = o + d
        if t > L:
            return None
        out += [SL.Event(0, "rest", d, voice=voice) for d in _rests(L - t)]
    return out


def kit_bars(plans: list[SysPlan], pages: list[Page], D: int, stats: Stats) -> None:
    """R45f: kit bars of a scanned drum book whose reading does not fill the bar (or has fewer hits)
    are rebuilt from the `.omr` head chords (`kit_events`)."""
    by_page = {p.number: p for p in pages}
    for plan in plans:
        page = by_page.get(plan.system.page)
        if page is None:
            continue
        for gi, g in plan.chosen.items():
            staves = plan.system.groups()[gi]
            if len(staves) != 1 or "PERCUSSION" not in staves[0].clef:
                continue
            st, il = staves[0], staves[0].interline
            for i, bar in enumerate(g):
                length = B.bar_length(plan.times[i], D)
                if not length or i >= len(plan.xs) or any(e.find("pitch") is not None for e in bar.notes()):
                    continue
                l, r = plan.xs[i]
                inside = lambda c: c.staff == st.id and l <= c.x + c.w / 2 < r   # noqa: E731
                evs = kit_events([c for c in page.chords if inside(c)], [c for c in page.rests if inside(c)],
                                 Fraction(length, D), r, il)
                if not evs:
                    continue
                played = [e for e in evs if e.kind != "rest"]
                for a in page.arts:     # R51: the kit chords' accents by x (the old bar's onsets are off)
                    tag = ART_TAG.get(a.shape)
                    if tag in ("accent", "strong-accent") and inside(a) and played:
                        e = min(played, key=lambda e: abs(e.x - (a.x + a.w / 2)))
                        if abs(e.x - (a.x + a.w / 2)) <= 0.8 * il and tag not in e.marks:
                            e.marks.append(tag)
                hits = lambda b: sum(1 for n in b.notes() if n.find("rest") is None and n.find("grace") is None)  # noqa: E731
                new = slash_bar(SL.SlashBar(page.number, l, r, st.top, st.bottom, evs), bar, D)
                if new is not None and (not B.bar_ok(bar, length) or hits(new) > hits(bar)):
                    g[i] = new
                    stats.notes.append(f"kit bar rebuilt from the .omr chords: system {plan.index + 1} bar {i + 1}")


def ends_double(plans: list[SysPlan], pages: list[Page]) -> bool:
    """The song ends with two thin barlines ("Attacca"), not with a final barline."""
    last = next((p.system for p in reversed(plans) if p.n and not p.system.skip), None)
    thin = {(p.number, s) for p in pages for s in p.thin_ends}
    return last is not None and any((last.page, st.id) in thin for st in last.staves)


def repeat_dots(plans: list[SysPlan], pages: list[Page]) -> None:
    """R47: repeat signs from the `.omr` repeat dots (Audiveris exports far fewer than it detects),
    added to the bar's read marks of every group of the system before the song vote."""
    by_page = {p.number: p for p in pages}
    for plan in plans:
        page = by_page.get(plan.system.page)
        ids = {st.id for st in plan.system.staves}
        for staff, x, mark in page.repeats if page and plan.xs else ():
            if staff in ids:
                i = _bar_at(plan, x)
                for g in plan.chosen.values():
                    if i < len(g):
                        g[i].barlines = g[i].barlines | {mark}


def _scan_slash(bar: B.Bar) -> bool:
    """R29: a slash bar of a scanned drum book (no slash reader there): the readers found nothing at all
    (Audiveris: no note, no rest) or homr read the slashes as rests (4 rests, never a whole-bar rest)."""
    rests = [e for e in bar.items if e.tag == "note" and e.find("rest") is not None]
    return bar.source in ("audiveris", "crop") and bar.rest_only and (
        not rests or (bar.source == "crop" and len(rests) >= 4))


def continue_patterns(plans: list[SysPlan], D: int, stats: Stats, scan: bool = False) -> None:
    """Slash bars after a written-out pattern ("cont. in same style ... still fingerpicking", Ghost 4
    guitar) repeat the last written bar while the slashes last; the slash bar's chord symbols and
    text stay (user 2026-10-18). scan: drum book scans, slash bars by `_scan_slash`; a pitched bar
    (Xylophone on the drum staff) ends the pattern."""
    last: dict[int, tuple[B.Bar, int]] = {}      # track -> (pattern bar, its length)
    for p in plans:
        for gi, g in p.chosen.items():
            L = p.system.logical[gi]
            for i, bar in enumerate(g):
                length = B.bar_length(p.times[i], D)
                if scan and (any(e.find("pitch") is not None for e in bar.items if e.tag == "note")
                             or (bar.rest_only and not _scan_slash(bar))):
                    last.pop(L, None)       # a printed rest or a pitched bar ends the groove
                    continue
                if not (_scan_slash(bar) if scan else bar.source == "slash"):
                    # a pattern has a rhythm; a held note (Ghost 4 guitar 39-40) is none, and neither is a
                    # bar that does not add up (homr >= 0.7.1 reads slashes as notes on the middle line)
                    # scans: Audiveris' drum voices rarely fill the bar; a partial groove beats an empty bar
                    if (scan or B.bar_ok(bar, length)) and len({on for on, el in B.onsets(bar)
                                                      if el.tag == "note" and el.find("rest") is None}) >= 2:
                        last[L] = (bar, length)
                    continue
                if not scan and any(n.findtext("notehead") == "diamond" for n in bar.notes()):
                    continue        # hollow slashes: a held chord, no strumming (Ghost 4 guitar 39-40)
                pat = last.get(L)
                if pat is None or not length or length % pat[1]:
                    continue
                keep = [e for e in bar.items if e.tag in ("direction", "harmony")]
                # a 2/4 pattern twice over a 4/4 slash bar (Ghost 5 drums 8 -> 14-22)
                notes = [copy.deepcopy(e) for _ in range(length // pat[1])
                         for e in pat[0].items if e.tag not in ("direction", "harmony")]
                g[i] = B.Bar(keep + notes, "pattern", bar.staves, dict(bar.clefs), bar.key, bar.time)
                stats.notes.append(f"pattern bar written over the slashes of system {plans.index(p) + 1} bar {i + 1}")


def place_slashes(plans: list[SysPlan], slash_bars: list[SL.SlashBar], D: int, stats: Stats) -> None:
    """Bars read from the slash glyphs replace the readers' bars on single-staff parts."""
    for sb in slash_bars:
        for plan in plans:
            if plan.system.page != sb.page or not plan.n:
                continue
            st = next((st for st in plan.system.staves if abs(st.top - sb.top) < st.interline), None)
            if st is None:
                continue
            gi, _ = _group_of(plan.system, st.id)
            if gi not in plan.chosen or len(plan.system.groups()[gi]) != 1:
                break
            i = _bar_at(plan, (sb.x0 + sb.x1) / 2)
            if plan.times[i] == ("2", "2") and sb.length == 2 and all(e.kind == "slash" and e.dur == 1 for e in sb.events):
                sb = replace(sb, events=[replace(e, dur=e.dur * 2) for e in sb.events])       # halves in 2/2 (9 Guitar 112)
            if sb.length * D != B.bar_length(plan.times[i], D):
                # a bar the readers left without notes in a misread time (Ghost 5 drums 14-21: 4/4 slashes
                # planned 2/4): the printed slashes give the length
                if not plan.chosen[gi][i].rest_only or sb.length.denominator != 1:
                    break
                plan.times[i] = (str(sb.length), "4")
            bar = slash_bar(sb, plan.chosen[gi][i], D)
            if bar is not None:
                plan.chosen[gi][i] = bar
                stats.slash_bars += 1
                on = 0
                # where each beat is printed (voice 1): chord symbols line up with it
                for ev in (e for e in sb.events if e.voice == 1):
                    plan.beats.setdefault((gi, i), []).append((ev.x, int(on * D)))
                    on += ev.dur
            break


def place_slash_marks(plans: list[SysPlan], slash_bars: list[SL.SlashBar]) -> int:
    """Ties and articulations of the slashes on two-staff parts, whose bars `place_notes` writes; the readers' articulations
    go (Ghost 22 PianoReduction 23: accents nobody printed). Returns the number of bars."""
    done = 0
    for sb in slash_bars:
        for plan in plans:
            st = next((st for st in plan.system.staves if plan.system.page == sb.page and abs(st.top - sb.top) < st.interline), None)
            if st is None or not plan.n:
                continue
            gi, si = _group_of(plan.system, st.id)
            if gi in plan.chosen and len(plan.system.groups()[gi]) == 2:
                cols: dict[int, list] = {}
                for on, n in B.onsets(plan.chosen[gi][_bar_at(plan, (sb.x0 + sb.x1) / 2)]):
                    if n.tag == "note" and n.findtext("staff", "1") == str(si) and n.findtext("notehead") in ("slash", "diamond"):
                        cols.setdefault(on, []).append(n)
                evs = [e for e in sb.events if e.kind == "slash"]
                if len(evs) == len(cols):
                    done += 1
                    for ev, on in zip(evs, sorted(cols)):
                        for n in cols[on]:
                            for art in n.findall("notations/articulations"):
                                art.getparent().remove(art)
                        B.put_marks(cols[on][0], list(dict.fromkeys(ev.marks)))
                        for kind, there in (("stop", ev.tie_stop), ("start", ev.tie_start)):
                            if there and cols[on][0].find(f"tie[@type='{kind}']") is None:
                                _add_tie(cols[on][0], kind)
                            for slur in cols[on][0].findall(f"notations/slur[@type='{kind}']") if there else ():
                                slur.getparent().remove(slur)       # the same curve, read as a slur
            break
    return done


def _side(notes: list, over: bool):
    """The first note of the chord a mark over / under these notes of one onset belongs to: with two voices the outer one."""
    n = (max if over else min)(notes, key=_staff_step)
    return next(m for m in notes if m.findtext("voice", "1") == n.findtext("voice", "1"))


def place_marks(plans: list[SysPlan], mark_bars: list[SL.SlashBar], pages: list[Page], stats: Stats,
                only: set | None = None) -> dict[tuple, list]:
    """Articulations read from the vector glyphs replace the readers' ones: onset k <-> head column k in a
    bar whose staff has as many note onsets as the page has head columns there, else by x.
    `only`: just these bars, (plan index, group, bar). Returns (page, staff top, column x) -> its notes."""
    columns: dict[tuple, list] = {}         # (page, staff top, column x) -> its notes
    for mb in mark_bars:
        for k, plan in enumerate(plans):
            if plan.system.page != mb.page or not plan.n:
                continue
            st = next((st for st in plan.system.staves if abs(st.top - mb.top) < st.interline), None)
            if st is None:
                continue
            gi, si = _group_of(plan.system, st.id)
            if gi not in plan.chosen:
                break
            i = _bar_at(plan, (mb.x0 + mb.x1) / 2)
            if only is not None and (k, gi, i) not in only:
                break
            bar = plan.chosen[gi][i]
            cols: dict[int, list] = {}
            for on, n in B.onsets(bar):
                if n.tag == "note" and n.find("rest") is None and n.find("grace") is None \
                        and int(n.findtext("staff", "1") or 1) == si:
                    cols.setdefault(on, []).append(n)
            pairs = list(zip(mb.events, sorted(cols)))
            if len(cols) != len(mb.events):
                pairs = VP.match_columns(plan, gi, i, si, mb.events, cols, next(p for p in pages if p.number == mb.page))
            for ev, on in pairs:
                columns[(mb.page, mb.top, ev.x)] = cols[on]
                for n in cols[on]:
                    for art in n.findall("notations/articulations"):
                        art.getparent().remove(art)
                high, low = _side(cols[on], True), _side(cols[on], False)
                if high is low:
                    B.put_marks(high, [*ev.marks, *(m for m in ev.under if m not in ev.marks)])
                else:               # two voices: the marks over the notes are the upper one's
                    B.put_marks(high, ev.marks)
                    B.put_marks(low, ev.under)
                if ev.ties and len(cols[on]) == ev.heads:   # tie curves: head k from the top = k-th highest note
                    high = sorted(cols[on], key=_staff_step, reverse=True)
                    k = next(k for k, e in enumerate(mb.events) if e is ev) + 1
                    later = min((o for o in cols if o > on), default=None)
                    for h in ev.ties:
                        if k < len(mb.events) and any(_staff_step(m) == _staff_step(high[h]) and m.findtext("pitch/alter", "0")
                                                      != high[h].findtext("pitch/alter", "0") for m in cols.get(later, ())):
                            ev.slurs.append((mb.events[k].x, True))         # from G# to G: no tie (16 Reed 94)
                            continue
                        stats.ties_curves += high[h].find("notations/tied[@type='start']") is None
                        _add_tie(high[h], "start")
            break
    return columns


def place_slurs(plans: list[SysPlan], mark_bars: list[SL.SlashBar], columns: dict[tuple, list]) -> int:
    """S6: on vector pages the drawn curves are the slurs: in every bar whose columns are known they replace the
    readers' ones. A slur over a system break goes from the last system's open end to the next one's. Returns the count."""
    lines: dict[tuple, list] = {}
    for mb in mark_bars:
        lines.setdefault((mb.page, mb.top), []).extend(mb.events)
    pairs, open_ = [], {}
    for plan in plans:
        for gi, group in enumerate(plan.system.groups()):
            for si, st in enumerate(group, 1):
                top = next((t for p, t in lines if p == plan.system.page and abs(t - st.top) < st.interline), None)
                if top is None or gi not in plan.chosen:
                    continue
                page, waiting = plan.system.page, open_.pop((plan.system.logical[gi], si), [])
                for ev in lines[page, top]:
                    at = (page, top, ev.x)
                    for over in ev.slurs_in:
                        if waiting:
                            pairs.append((*waiting.pop(0), at, over, si))
                    for x, over in ev.slurs:
                        if x is None:
                            open_.setdefault((plan.system.logical[gi], si), []).append((at, over))
                        else:
                            pairs.append((at, over, (page, top, x), over, si))
    pairs = [p for p in pairs if columns.get(p[0]) and columns.get(p[2])]
    drawn = {("start", n) for a, *_ in pairs for n in columns[a]} | {("stop", n) for _, _, b, *_ in pairs for n in columns[b]}
    # a slur with an end outside the known columns (a grace note, a bar not read) stays the reader's
    known, keep = {n for notes in columns.values() for n in notes}, set()
    for gi in {gi for plan in plans for gi in plan.chosen}:
        begun: dict = {}
        for n in (n for plan in plans for bar in plan.chosen.get(gi, ()) for n in bar.notes()):
            for sl in n.findall("notations/slur"):
                if sl.get("type") == "start":
                    begun[sl.get("number", "1")] = n, sl
                elif (first := begun.pop(sl.get("number", "1"), None)) and not (
                        n in known and first[0] in known or ("stop", n) in drawn or ("start", first[0]) in drawn):
                    keep |= {sl, first[1]}
    for n in known:
        for sl in n.findall("notations/slur"):
            if sl not in keep:
                sl.getparent().remove(sl)
    for i, (a, over, b, over_b, si) in enumerate(pairs):
        number = str(i % 3 + (1 if si == 1 else 4))
        VP._notations(_side(columns[a], over)).append(etree.Element("slur", type="start", number=number))
        VP._notations(_side(columns[b], over_b)).append(etree.Element("slur", type="stop", number=number))
    return len(pairs)


def place_vector_dynamics(plans: list[SysPlan], pages: list[Page], dyns: dict[int, list], D: int,
                          stats: Stats) -> int:
    """D1: on vector pages the dynamics glyphs are exact: they replace the readers' dynamics, each on
    the note of its staff nearest in x (owner staff by height, like the `.omr` marks). Returns the count."""
    from . import vocal as V
    on_page: dict[int, list] = {}
    for p in plans:
        if p.n and p.chosen and not p.system.skip and p.system.page in dyns:
            on_page.setdefault(p.system.page, []).append(p)
            for g in p.chosen.values():
                for bar in g:
                    V.strip_marks(bar, ("dynamics",))
    n = 0
    for page in pages:
        for x, y, tok in dyns.get(page.number, []):
            plan = V._system_of(page, on_page.get(page.number, []), y)
            if plan is None:
                continue
            gi, staff, placement = V._owner(plan.system, y)
            i = V._bar_index(plan, x)
            if gi not in plan.chosen or i is None or i >= len(plan.chosen[gi]):
                continue
            g = plan.system.groups()[gi]
            pos = V._positions(plan, gi, i, g, page, D, staff)
            on = V._nearest_onset(pos, x, g[0].interline) or 0
            B.add_direction(plan.chosen[gi][i], V._dynamics_el("DYNAMICS_" + tok, placement), on, staff)
            n += 1
    stats.dynamics += n
    return n


def piano_cue_dynamics(plans: list[SysPlan], page: Page, dyns: list[tuple]) -> list[tuple]:
    """The cue-size dynamics of a piano reduction that stand at the piano itself, in a bar it plays (Ghost 1 bar 1: the harp)."""
    from . import vocal as V
    out = []
    for x, y, tok in dyns:
        plan = V._system_of(page, [p for p in plans if p.system.page == page.number and p.n and p.chosen], y)
        if plan is None or plan.system.piano_group not in plan.chosen:
            continue
        st = min(plan.system.all_staves, key=lambda s: max(s.top - y, y - s.bottom, 0))
        if st in plan.system.groups()[plan.system.piano_group] and V._bar_index(plan, x) is not None:
            out.append((x, y, tok))
    return out


def _staff_step(n) -> int:
    return int(n.findtext("pitch/octave") or 4) * 7 + "CDEFGAB".index((n.findtext("pitch/step") or "C").strip())


def place_sim(plans: list[SysPlan], lines: list[tuple]) -> None:
    """ "sim." of the PDF text layer (Audiveris misses the small italic word) as a direction at the
    start of the bar it is printed in, for `bars.apply_sim`; the staff right above it."""
    for page, x, y, text in lines:
        for plan in plans:
            if plan.system.page != page or not plan.n:
                continue
            # y is the text's top: Ghost 5 Guitar bar 10 "sim." starts 4.002 interlines below its staff
            st = min((s for s in plan.system.staves if s.top - 2 * s.interline <= y <= s.bottom + 5 * s.interline),
                     key=lambda s: abs(y - s.bottom), default=None)
            if st is None:
                continue
            gi, si = _group_of(plan.system, st.id)
            if gi in plan.chosen:
                bar = plan.chosen[gi][_bar_at(plan, x)]
                if not any(B.SIM.match((w.text or "").strip()) for d in bar.items if d.tag == "direction"
                           for w in d.iter("words")):
                    d = etree.Element("direction", placement="below")
                    etree.SubElement(etree.SubElement(d, "direction-type"), "words").text = text
                    B.add_direction(bar, d, 0, si)
            break


# "STR. ENS. (loco & 8va)", "STR. ENS. (8vb)": a patch an octave up / down; "+Vc. (8va)", "Vc. (loco), Util: (8va)":
# only who plays along
OTTAVA_ON = re.compile(r"^[^+,:]*(?:\((?:loco *& *|sounding )|ENS\.? *\()8v([ab])\.?\)", re.I)
OTTAVA_OFF = re.compile(r"\(loco\)", re.I)
# what to do at the end of a bar, dialogue: not for the bar that follows
THIS_BAR = re.compile(r"\bto\b|segue|vamp|hold|[\"“”:+]", re.I)
PATCH = re.compile(r"(?!SFX|GUN ?SHOT|REVERSE|TRIANGLE|TACET|VAMP|FILL|CUE|CUT OFF|POINT)[A-Z][A-Z.&/ ]{2,}(\(.*\)|on cue)?")     # "VIBES", no effect


def _octave_shift(kind: str, below: bool = False) -> etree._Element:
    d = etree.Element("direction", placement="below" if below else "above")
    etree.SubElement(etree.SubElement(d, "direction-type"), "octave-shift", type=kind, size="8")
    return d


def set_letters(plans: list[SysPlan], letters: dict[int, str] | None) -> None:
    """The rehearsal letters of the full score, {output bar from 1: letter}, instead of the ones read in the part."""
    if not letters:
        return
    bars = [plan.chosen[min(plan.chosen)][i] for plan in plans if plan.chosen for i in range(plan.n)]
    for bar in (b for plan in plans for g in plan.chosen.values() for b in g):
        bar.items = [e for e in bar.items if e.tag != "direction" or e.find("direction-type/rehearsal") is None]
    for n, letter in letters.items():
        if n <= len(bars):
            d = etree.Element("direction", placement="above")
            etree.SubElement(etree.SubElement(d, "direction-type"), "rehearsal").text = letter
            B.add_direction(bars[n - 1], d, 0, 1)


def low_octaves(plans: list[SysPlan], mark_bars: list[SL.SlashBar], columns: dict[tuple, list]) -> None:
    """The notes over a drawn "8vb" line sound an octave lower than written; one line per run of them."""
    low = {n for mb in mark_bars for ev in mb.events if ev.low for n in columns.get((mb.page, mb.top, ev.x), ())}
    known = {n for notes in columns.values() for n in notes}
    if not low:
        return
    for gi in {gi for plan in plans for gi in plan.chosen}:
        for si in (1, 2):
            runs, inside = [], False
            for bar in (bar for plan in plans for bar in plan.chosen.get(gi, ())):
                for on, n in sorted(((on, n) for on, n in B.onsets(bar) if n.tag == "note" and n.find("rest") is None
                                     and int(n.findtext("staff", "1") or 1) == si), key=lambda x: x[0]):
                    was, inside = inside, n in low if n in known else inside
                    end = bar, on + int(n.findtext("duration", "0"))
                    if inside:
                        o = n.find("pitch/octave")
                        if o is not None:
                            o.text = str(int(o.text) - 1)
                        runs[-1:] = [(*runs[-1][:2], *end)] if was else [*runs[-1:], (bar, on, *end)]
            for first, a, last, z in runs:
                B.add_direction(first, _octave_shift("up", below=True), a, si)
                B.add_direction(last, _octave_shift("stop", below=True), z, si)


def patch_octaves(plans: list[SysPlan], stats: Stats) -> None:
    """Keyboard patch labels "(loco & 8va)" / "(loco & 8vb)": the staff they stand over an octave up / down with an 8va /
    8vb line (the truths' convention, user 2026-10-15), from its next note to the next patch name over that staff."""
    now: dict[tuple[int, int], int] = {}        # what the last label says
    drawn: dict[tuple[int, int], int] = {}      # the line that is open
    last: dict[tuple[int, int], B.Bar] = {}     # its last bar with notes
    for plan in plans:
        for gi, bars in plan.chosen.items():
            for bar in bars:
                for si in range(1, bar.staves + 1):
                    texts = [(w.text or "").strip() for d in bar.items if d.tag == "direction"
                             and int(d.findtext("staff") or 1) == si for w in d.iter("words")]
                    key = gi, si
                    if label := next(filter(None, map(OTTAVA_ON.search, texts)), None):
                        now[key] = 1 if label[1] in "aA" else -1
                    elif any(OTTAVA_OFF.search(t) or PATCH.fullmatch(t) for t in texts):
                        now[key] = 0
                    notes = [o for n in bar.notes() if int(n.findtext("staff") or 1) == si and (o := n.find("pitch/octave")) is not None]
                    by, was = now.get(key, 0), drawn.get(key, 0)
                    if by != was and (notes or not by):
                        if was:
                            B.add_direction(bar, _octave_shift("stop", below=was < 0), 0, si)
                        if by:
                            B.add_direction(bar, _octave_shift("down" if by > 0 else "up", below=by < 0), 0, si)
                        drawn[key] = by
                    if not by:
                        continue
                    stats.octave_bars += 1
                    if notes:
                        last[key] = bar
                    for o in notes:
                        o.text = str(int(o.text) + by)
    for (gi, si), was in drawn.items():         # no other patch follows: the line ends with the last note
        if was:
            bar = last[gi, si]
            end = max(on + int(n.findtext("duration", "0")) for on, n in B.onsets(bar) if n.tag == "note"
                      and int(n.findtext("staff") or 1) == si and n.find("pitch") is not None)
            B.add_direction(bar, _octave_shift("stop", below=was < 0), end, si)


def apply_repeats(plans: list[SysPlan], repeats: list[SL.Repeat], stats: Stats) -> None:
    """Measure-repeat signs: the bar(s) get the notes of the bar(s) before them (the truths write
    them out). Placed by printed bar number after align_bars (output bar j = printed position
    j + 1); in bar order, so a repeat of a repeated bar copies the copy."""
    track: dict[int, list[tuple[SysPlan, int]]] = {}
    for plan in plans:
        for gi in plan.chosen:
            track.setdefault(gi, []).extend((plan, i) for i in range(plan.n))
    pos_of = {}
    for r in repeats:
        if r.number:
            for k in range(r.bars):
                num = r.number + k
                pos_of[num] = (num + sum(1 for m, _ in stats.letters if m < num) - (0 if stats.pickup else 1), r.bars)
    by_pos: dict[int, dict[int, int]] = {}      # unnumbered system: placed by its page and x
    for r in repeats:
        if r.number:
            continue
        for plan in plans:
            st = next((st for st in plan.system.staves if abs(st.top - r.top) < st.interline), None)
            if plan.system.page != r.page or not plan.n or st is None:
                continue
            gi, _ = _group_of(plan.system, st.id)
            if gi in track:
                i = r.index if plan.n == r.count else _bar_at(plan, r.x)
                j = track[gi].index((plan, i))
                for k in range(r.bars):
                    by_pos.setdefault(gi, {})[j + k] = r.bars
            break
    for gi, bars in track.items():
        for j, n in sorted(set(pos_of.values()) | set(by_pos.get(gi, {}).items())):
            if not (0 <= j - n and j < len(bars)):
                continue
            (dp, di), (sp, si) = bars[j], bars[j - n]
            old, src = dp.chosen[gi][di], sp.chosen[gi][si]
            if src.rest_only:
                continue
            bar = copy.deepcopy(src)
            bar.items = [e for e in bar.items if e.tag not in ("direction", "harmony")] + \
                [e for e in old.items if e.tag in ("direction", "harmony")]
            bar.barlines = old.barlines
            dp.chosen[gi][di] = bar
            stats.repeat_bars += 1


def place_chords(plans: list[SysPlan], pages: list[Page], symbols: list[CH.Symbol], D: int,
                 stats: Stats, piano_only: bool = False) -> None:
    """Chord symbols onto the bar and beat under them: the staff right below (within 5 staff
    spaces), the beat by x. Bars that get one lose any chords Audiveris read there."""
    lyrics = {p.number: [t for t in p.texts if t.role == "Lyrics" or t.kind == "syllable"] for p in pages}
    cleared: set = set()
    for sym in symbols:
        if any(CH.overlaps(sym, t.x, t.y, t.w, t.h) for t in lyrics.get(sym.page, ())):
            continue
        bottom = sym.y + sym.h
        best = None
        for plan in plans:
            if plan.system.page != sym.page or not plan.n:
                continue
            for st in plan.system.staves:
                gap = st.top - bottom
                if -st.interline <= gap <= 5 * st.interline and st.left - st.interline <= sym.x <= st.right \
                        and (best is None or gap < best[0]):
                    best = (gap, plan, st)
        if best is None:
            continue
        _, plan, st = best
        gi, staff_no = _group_of(plan.system, st.id)
        if gi not in plan.chosen or (piano_only and len(plan.system.groups()[gi]) != 2):
            continue
        # a symbol over the first beat starts left of the barline (measured: 1.0 to 3.0 staff spaces do the same)
        i = _bar_at(plan, sym.x + 1.5 * st.interline)
        bar = plan.chosen[gi][i]
        if id(bar) not in cleared:
            bar.items = [e for e in bar.items if e.tag != "harmony"]
            cleared.add(id(bar))
        h = CH.harmony(sym)
        # chord symbols sit over slashes / rests more than notes: beat by x on an eighth grid
        length = B.bar_length(plan.times[i], D) or 4 * D
        l, r = plan.xs[i]
        step = max(D // 2, 1)
        on = min(round(max(0.0, (sym.x - l) / (r - l)) * length / step) * step, length - step) if r > l else 0
        if plan.beats.get((gi, i)):     # a slash bar: the slash / rest the symbol stands over
            on = min(plan.beats[(gi, i)], key=lambda b: abs(b[0] - sym.x))[1]
        else:
            at = VP.chord_onset(plan, gi, i, staff_no, sym.x, next(p for p in pages if p.number == sym.page), D)
            on = on if at is None else at
        if on:
            etree.SubElement(h, "offset").text = str(on)
        if bar.staves > 1:
            etree.SubElement(h, "staff").text = str(staff_no)
        bar.items.insert(0, h)
        stats.chord_symbols += 1


def _group_of(sy: System, staff_id: int) -> tuple[int, int]:
    for gi, g in enumerate(sy.groups()):
        for si, st in enumerate(g):
            if st.id == staff_id:
                return gi, si + 1
    return 0, 1


SPOKEN_TEXT = ("drop", "text")


def _label_onset(plan: SysPlan, page: Page, staff_id: int, x: float, D: int) -> tuple[int, int]:
    """(bar, onset) a singer label printed at x refers to: the first chord at or right of
    it (labels are left-aligned with their first note). Chords are matched to the bar's
    note onsets by order when their counts agree, else by position."""
    i = _bar_at(plan, x + 1)
    sy = plan.system
    il = next((s.interline for s in sy.staves if s.id == staff_id), 20.0)
    gi, staff_no = _group_of(sy, staff_id)
    bar = plan.chosen[gi][i]
    length = B.bar_length(plan.times[i], D)
    l, r = plan.xs[i]
    chords = sorted((c for c in page.chords if c.staff == staff_id and l <= c.x + c.w / 2 < r),
                    key=lambda c: c.x)
    xs: list[float] = []
    for c in chords:
        if not xs or c.x - xs[-1] >= 0.8 * il:
            xs.append(c.x)
    ons = sorted({on for on, el in B.onsets(bar) if el.tag == "note" and el.find("rest") is None
                  and el.find("grace") is None and int(el.findtext("staff", "1") or 1) == staff_no})
    after = [k for k, cx in enumerate(xs) if cx >= x - 1.5 * il]
    if xs and not after:
        return i, 10 ** 9           # right of the bar's last note: from the next bar on
    if len(xs) == len(ons) and after:
        return i, ons[after[0]]
    on = _onset_at(plan, bar, i, x, length) if ons else 0
    if after and after[0] == 0 and len(ons) == 1:
        on = 0                      # left of the bar's only chord ("(MEN:)" Anastasia 23 bar 210)
    return i, on


def _place_vocal_text(classified: list[T.PageText], pages: list[Page], by_sys: dict, D: int,
                      stats: Stats, meta: dict, vector_lines=()) -> None:
    """Singer labels -> SysPlan.singers; dialogue (meta spoken_text: text) and stage
    directions -> SysPlan.voice_text. vector_lines: (page, left x, top y, text) of the PDF
    text layer (vector pages), for the labels Audiveris missed."""
    mode = str(meta.get("spoken_text", "drop")).lower()
    if mode not in SPOKEN_TEXT:
        raise ValueError(f"spoken_text: '{mode}' (use {' or '.join(SPOKEN_TEXT)})")
    for page, pt in zip(pages, classified):
        found = [(pl.system, pl.staff, pl.line.x, label) for pl, label in pt.singers]
        seen = [pl.line for pl, _ in pt.singers + pt.spoken]
        systems = [s for s in page.systems if s.staves]
        il = systems[0].staves[0].interline if systems else 0
        for x, y, name in T.missed_labels(vector_lines, page.number, seen, il) if systems else ():
            sy, st = T._staff_below(systems, y) or (None, None)
            if sy is None or sy.skip:
                continue
            found.append((sy, st if st in sy.staves else sy.staves[0], x, name))
        for system, staff, x, label in found:
            plan = by_sys.get(id(system))
            if not plan or not plan.n:
                continue
            gi, _ = _group_of(system, staff.id)
            if gi == system.piano_group or gi not in plan.chosen:
                continue            # no vocal staff below the label
            i, on = _label_onset(plan, page, staff.id, x, D)
            plan.singers.setdefault((gi, i), []).append((on, label))
            stats.singer_labels += 1
        texts = [(pl, t, True) for pl, t in pt.spoken] + [(pl, pl.line.text, False) for pl in pt.stage]
        for pl, t, spoken in texts:
            stats.spoken += spoken
            plan = by_sys.get(id(pl.system))
            if not plan or not plan.n or (spoken and mode == "drop"):
                continue
            i = _bar_at(plan, pl.line.x + 1)
            plan.voice_text.setdefault(i, []).append(B.words_direction(t, "above"))


SINGER_LABEL = re.compile(r"^[A-Z][A-Z0-9 .#'&+-]*:")              # "DMITRY:", "BLACK MARKETEER #3:"
SHOW_FLOW = re.compile(r"\b(attacca|segue|applause|safety|jump on cue)\b", re.I)    # stage-management notes
ORCH_CUE = re.compile(r"^(\+\s*\w|w/)|\b[A-Z][a-z]{0,3}\.? ?\d? ?/ ?[A-Z][a-z]{1,3}\b")   # "+ Kbd", "w/ Hn", "Cl 2/Bsn"


def _cue_text(text: str, pl: T.Placed) -> bool:
    """Text of an instrument part that the truths leave out: the part name left of every system
    ("Util."), the show's cue lines (singer labels, spoken dialogue, "+ Kbd" / "w/ Hn"
    orchestration cues), stage-management notes ("attacca", "Safety (jump on cue)") and cut
    marks ("[to] 29")."""
    if OTTAVA_ON.search(text) or OTTAVA_OFF.search(text):
        return False        # keyboard patch labels drive patch_octaves
    return (pl.line.right <= pl.staff.left or SINGER_LABEL.match(text) is not None
            or len(text.split()) >= 6 or ORCH_CUE.search(text) is not None
            or text.lower().startswith("[to]") or SHOW_FLOW.search(text) is not None)


def place_text(plans: list[SysPlan], pages: list[Page], D: int, stats: Stats,
               meta: dict, split: bool, estimate_onset: bool = False,
               symbols: list[CH.Symbol] = (), vector_lines=(), exact: bool = False) -> tuple[list[T.Line], list[dict]]:
    by_sys = {id(p.system): p for p in plans}
    vocal = any(p.system.piano_group is not None for p in plans)
    running = T.running_headers(pages)
    classified = [T.classify(page, vocal, running) for page in pages]
    if vocal:
        _place_vocal_text(classified, pages, by_sys, D, stats, meta, vector_lines)
    credits = [ln for pt in classified for ln in pt.credits]
    words = [pl.line.text for pt in classified for pl in pt.words]
    instruments = instruments_from(meta, credits, words) if split or meta.get("doubling") else []
    # without "(Vln)"-style aliases, parenthesized text is never an instrument label
    paren_aliases = any(a.startswith("(") for i in instruments for a in i["aliases"])
    muted = False
    for pt in classified:
        for pl in pt.words:
            plan = by_sys.get(id(pl.system))
            if not plan or not plan.n:
                continue
            if symbols:
                # chord symbols placed from the text layer: Audiveris' OCR of them ("Bl? F") goes
                atoms = [a for a in pl.line.atoms if not any(
                    sy.page == a.page and CH.overlaps(sy, a.x, a.y, a.w, a.h) for sy in symbols)]
                if not atoms:
                    continue
                if len(atoms) < len(pl.line.atoms):
                    pl = T.Placed(T.Line(pl.line.page, atoms), pl.system, pl.staff, pl.above)
            gi, staff_no = _group_of(pl.system, pl.staff.id)
            if gi not in plan.chosen:
                continue
            i = _bar_at(plan, pl.line.x + 1)
            l, r = plan.xs[i]
            if i + 1 < plan.n and (pl.line.x + pl.line.right) / 2 > r and pl.line.x > l + .6 * (r - l) \
                    and exact and not THIS_BAR.search(pl.line.text):
                i += 1              # begins just before the barline (a scan's words stay: Anastasia's truths)
            bar = plan.chosen[gi][i]
            if DYNAMIC.fullmatch(pl.line.text.strip()):
                # a dynamic read as text (OCR, or Audiveris' text): a real dynamic at its beat
                tok = pl.line.text.strip()
                if not any(e.find(f"direction-type/dynamics/{tok}") is not None for e in bar.items):
                    d = etree.Element("direction", placement="below")
                    etree.SubElement(etree.SubElement(etree.SubElement(d, "direction-type"), "dynamics"), tok)
                    B.add_direction(bar, d, _onset_at(plan, bar, i, pl.line.x, B.bar_length(plan.times[i], D)),
                                    staff_no)
                    stats.dynamics_text += 1
                continue
            mm = re.search(r"[=♩]\s*(\d{2,3})\s*\)?\s*$", pl.line.text)
            if mm and not any(e.find("direction-type/metronome") is not None
                              for g in plan.chosen.values() for e in g[i].items):
                # "Maestoso ♩ = 92" where Audiveris found no metronome (unit assumed quarter)
                B.add_direction(bar, B.metronome_direction(mm.group(1)), 0, staff_no)
            text, muted = T.playing_words(T.clean_words(pl.line.text), muted)
            if re.fullmatch(r"[Il|]{2,4}", text):
                continue            # a boxed bar number read as letters ("111" -> "III")
            if not T.is_words(text):
                continue
            if (gi, i) in plan.cues and (text.startswith("(") or CUE_LABEL.match(text)):
                continue            # "(Clar)", "Cl.": the label of cue notes that were removed
            name = match_instrument(text, instruments) if instruments else None
            if name and text.startswith("(") and not paren_aliases:
                name = None         # "(Clar)" names cue notes, "(still Oboe)" changes nothing
            if not name and not vocal and _cue_text(text, pl):
                stats.words_dropped += 1
                continue
            top = split or (pl.above and pl.staff is min(pl.system.staves, key=lambda s: s.top))
            if top and not name and not vocal and _loose_text(text) and not (bar.staves == 2 and PATCH.fullmatch(text)):
                stats.words_dropped += 1
                continue            # "Regal, ghostly", "kbd (cel)": not in the truths
            on = _onset_at(plan, bar, i, pl.line.x, B.bar_length(plan.times[i], D)) \
                if estimate_onset else 0
            d = B.add_direction(bar, B.words_direction(text, "above" if pl.above else "below"),
                                on, staff_no)
            stats.words += 1
            if name and TO_LABEL.match(text):
                plan.pending[(gi, i)] = name
            elif name:
                plan.labels[(gi, i)] = name
                plan.label_on[(gi, i)] = _onset_at(plan, bar, i, pl.line.x, B.bar_length(plan.times[i], D))
            elif top and is_system_text(text):
                d.set("system-text", "yes")   # moved to the top part when writing
        for pl, value in pt.rehearsals:
            plan = by_sys.get(id(pl.system))
            if not plan or not plan.n or 0 not in plan.chosen:
                continue
            if value.isdecimal():
                # a bar number printed (or boxed) at the system start: evidence for the bar
                # count; the truth scores keep letter rehearsal marks only
                plan.printed.setdefault(_number_bar(plan, pl), int(value))
                continue
            i = _bar_at(plan, pl.line.x + 1)
            d = etree.Element("direction", placement="above")
            etree.SubElement(etree.SubElement(d, "direction-type"), "rehearsal").text = value
            B.add_direction(plan.chosen[0][i], d, 0, 1)
        for pl, n in pt.numbers:
            plan = by_sys.get(id(pl.system))
            if not plan or not plan.n:
                continue
            i = _number_bar(plan, pl)
            il = pl.staff.interline
            if not pl.above:
                # bar numbers are printed below the start of their bar (parts)
                plan.printed.setdefault(i, n)
            elif vocal and pl.staff is pl.system.staves[0] and abs(pl.line.x - plan.xs[i][0]) <= 3 * il:
                # vocal scores print them above the bar, at its barline (a centred number
                # there is a multi-rest count)
                plan.printed.setdefault(i, n)
        for pl, n in pt.jumps:
            plan = by_sys.get(id(pl.system))
            if plan and plan.n:
                # "[to] 97" starts just left of the barline where bar 97 begins; at the
                # system end it names the first bar of the next system (index n)
                edges = [l for l, _ in plan.xs] + [plan.xs[-1][1]]
                i = min(range(len(edges)), key=lambda e: abs(edges[e] - pl.line.x))
                plan.jumps[i] = n
        for pl, n in pt.lettered:
            plan = by_sys.get(id(pl.system))
            if plan and plan.n:
                plan.lettered.setdefault(_number_bar(plan, pl), n)
        _multirest_evidence(pt, by_sys)
    return credits, instruments


def _multirest_evidence(pt: T.PageText, by_sys: dict) -> None:
    for pl, a, b in pt.ranges:
        plan = by_sys.get(id(pl.system))
        if plan:
            plan.evidence.append(((pl.line.x + pl.line.right) / 2, "range", a, b))
    for pl, n in pt.numbers:
        plan = by_sys.get(id(pl.system))
        if plan:
            kind = "count" if pl.above else "number"
            if kind == "count" and not 2 <= n <= MAX_GAP:
                continue    # a boxed rehearsal number ("238") above a rest is no count
            x = (pl.line.x + pl.line.right) / 2 if pl.above else pl.line.x
            plan.evidence.append((x, kind, n, n))
    for pl, a, b in pt.ranges:
        plan = by_sys.get(id(pl.system))
        if plan and plan.n:
            i = _bar_at(plan, (pl.line.x + pl.line.right) / 2)
            plan.mr[i] = ("range", a, b)
    for pl, n in pt.numbers:
        plan = by_sys.get(id(pl.system))
        if plan and plan.n and pl.above and 2 <= n <= 99:
            cx = (pl.line.x + pl.line.right) / 2
            i = _bar_at(plan, cx)
            l, r = plan.xs[i]
            if l + 0.2 * (r - l) <= cx <= r - 0.2 * (r - l):
                old = plan.mr.setdefault(i, ("count", n, n))
                if old[0] == "range" and old[2] - old[1] + 1 != n and old[2] >= n:
                    # "81-84" read as "1-84" (OCR lost a digit): the count wins, the end stays
                    plan.mr[i] = ("range", old[2] - n + 1, old[2])


def exact_counts(plans: list[SysPlan], counts: dict[int, list], D: int) -> None:
    """Vector pages: the counts over multi-bar rests as drawn (vector.read_counts) replace the OCR's
    ("16" read as "10" put Ghost 13 Trumpet 14 bars too early). A page without a drawn count keeps the OCR's (another music
    font: Anastasia's PianoReduction); beside drawn ones a "3" is a triplet's (Ghost 16 Violin 38)."""
    for plan in plans:
        sy = plan.system
        drawn = [(x, n) for top, x, n, _ in counts.get(sy.page, ()) if any(abs(top - st.top) < st.interline for st in sy.staves)]
        if not counts.get(sy.page) or not plan.n:
            continue
        plan.evidence = [e for e in plan.evidence if e[1] != "count"]
        plan.mr = {i: v for i, v in plan.mr.items() if v[0] != "count"}
        for x, n in drawn:
            i = _bar_at(plan, x)
            l, r = plan.xs[i]
            for gi, g in plan.chosen.items():
                # the thick line on every staff of the group: what a reader saw there are no notes (7 Utility, 1 Trumpet)
                if not g[i].rest_only and all(any(thick and abs(top - st.top) < st.interline and abs(x - q) < st.interline
                                                  for top, q, _, thick in counts[sy.page]) for st in sy.groups()[gi]):
                    rest = B.rest_bar(g[i].staves, B.bar_length(plan.times[i], D), D)
                    rest.items[0:0] = [e for e in g[i].items if e.tag == "direction"]
                    rest.clefs, rest.key, rest.barlines = g[i].clefs, g[i].key, g[i].barlines
                    g[i] = rest
            if l + 0.2 * (r - l) <= x <= r - 0.2 * (r - l):     # "2" over a barline: a two-bar repeat
                plan.evidence.append((x, "count", n, n))
                plan.mr.setdefault(i, ("count", n, n))


def _multirest_counts(plans: list[SysPlan], crop: dict, stats: Stats) -> dict[tuple[int, int], int]:
    """(system, bar) -> number of bars a multi-measure rest stands for.

    Evidence, strongest first: the count printed above the rest; a printed range
    ("15-17", checked against the next bar number); the gap in printed bar numbers
    around a bar that is a multi-rest (Audiveris MULTI_REST stack or homr
    <multiple-rest>, whose own counts are unreliable); homr's count if all its crops agree.
    """
    glob: list[tuple[int, int]] = [(k, i) for k, p in enumerate(plans) for i in range(p.n)]
    rest_only = {(k, i): all(g[i].rest_only for g in p.chosen.values()) if p.chosen else False
                 for k, p in enumerate(plans) for i in range(p.n)}
    printed = {(k, i): v for k, p in enumerate(plans) for i, v in p.printed.items()}
    for k, p in enumerate(plans):
        for i, (kind, a, _) in p.mr.items():
            if kind == "range":
                printed.setdefault((k, i), a)     # "15-17": that bar is bar 15
    known: dict[tuple[int, int], int] = {}
    unknown: set[tuple[int, int]] = set()
    crop_count: dict[tuple[int, int], int] = {}
    for k, p in enumerate(plans):
        for i, (kind, a, b) in p.mr.items():
            if not rest_only.get((k, i)):
                continue
            if kind == "count":
                known[(k, i)] = a
            elif (k, i) not in known:
                count = b - a + 1
                if count > MAX_GAP:
                    # "149-1488": an OCR'd range that long is a misread, not a rest
                    stats.notes.append(f"system {k + 1}: range {a}-{b} ignored (over {MAX_GAP} bars)")
                    continue
                nxt = printed.get((k, i + 1)) or (printed.get((k + 1, 0)) if i + 1 >= p.n else None)
                # a next number inside the range ("124-131" then "131" for 131A whose
                # letter OCR lost) contradicts it: the printed range wins
                if nxt is not None and b < nxt <= a + 99 and nxt - a != count:
                    stats.notes.append(f"system {k + 1}: range {a}-{b}, next bar number {nxt}"
                                       f" -> {nxt - a} bars")
                    count = nxt - a
                known[(k, i)] = count
        stacks_ok = len(p.system.stacks) == p.n
        for i in range(p.n):
            if not rest_only.get((k, i)) or (k, i) in known:
                continue
            counts = {hb[i].multirest for gi in range(len(p.system.groups()))
                      if (hb := crop.get((k, gi))) and len(hb) == p.n and hb[i].multirest > 1}
            flagged = stacks_ok and p.system.stacks[i].special == "MULTI_REST"
            if counts or flagged:
                unknown.add((k, i))
                if len(counts) == 1:
                    crop_count[(k, i)] = counts.pop()
    size = lambda j: known.get(glob[j], 1)

    def agrees(j: int) -> bool:
        """The printed number at j fits the nearest printed number before or after it
        (OCR drops digits: "26" read as "2" would make the next rest 27 bars long)."""
        for rng in (range(j - 1, -1, -1), range(j + 1, len(glob))):
            for i in rng:
                if glob[i] in unknown:
                    break
                if glob[i] in printed:
                    a, b = sorted((i, j))
                    if printed[glob[b]] - printed[glob[a]] == sum(size(x) for x in range(a, b)):
                        return True
                    break
        return False

    def anchor(rng) -> tuple[int, int] | None:
        """Nearest printed number in rng that agrees with its neighbours, else the nearest."""
        cands = [j for j in rng if glob[j] in printed]
        j = next((j for j in cands if agrees(j)), cands[0] if cands else None)
        return (j, printed[glob[j]]) if j is not None else None

    # bar-number gaps: number at the rest = previous printed + bars since; count = next - it
    for pos, key in enumerate(glob):
        if key not in unknown:
            continue
        prev = anchor(range(pos - 1, -1, -1))
        nxt = anchor(range(pos + 1, len(glob)))
        if prev and nxt and not any(glob[j] in unknown for j in range(prev[0] + 1, nxt[0]) if j != pos):
            here = prev[1] + sum(size(j) for j in range(prev[0], pos))
            count = nxt[1] - here - sum(size(j) for j in range(pos + 1, nxt[0]))
            if 2 <= count <= 99:
                known[key] = count
                continue
            if count <= 1:
                stats.notes.append(f"system {key[0] + 1}: bar {key[1] + 1} not a multi-rest "
                                   f"(printed {prev[1]} and {nxt[1]} leave no room)")
                continue
        elif prev is None and nxt and not any(glob[j] in unknown for j in range(0, nxt[0]) if j != pos):
            # before the first printed number the piece is taken to start at bar 1: only to
            # veto a count (the empty stack before a start repeat is no 8-bar rest)
            here = 1 + sum(size(j) for j in range(0, pos))
            if nxt[1] - here - sum(size(j) for j in range(pos + 1, nxt[0])) <= 1:
                stats.notes.append(f"system {key[0] + 1}: bar {key[1] + 1} not a multi-rest "
                                   f"(printed {nxt[1]} follows too soon)")
                continue
        if key in crop_count:
            known[key] = crop_count[key]
    return known


def _clamp_vocal(plan: SysPlan) -> None:
    """After bars at the system end were removed: labels there act from the end of the
    last bar (i.e. from the next one), text moves onto the last bar."""
    last = plan.n - 1
    singers: dict[tuple[int, int], list[tuple[int, str]]] = {}
    for (g, j), marks in plan.singers.items():
        marks = marks if j <= last else [(10 ** 9, name) for _, name in marks]
        singers.setdefault((g, min(j, last)), []).extend(marks)
    plan.singers = singers
    text: dict[int, list[etree._Element]] = {}
    for j, els in plan.voice_text.items():
        text.setdefault(min(j, last), []).extend(els)
    plan.voice_text = text


def _note_seq(bar: B.Bar) -> list[tuple]:
    return [(el.findtext("staff"), el.findtext("pitch/step"), el.findtext("pitch/octave"), el.findtext("duration"))
            for el in bar.items if el.tag == "note" and el.find("rest") is None]


def drop_courtesy_bars(plans: list[SysPlan], stats: Stats) -> None:
    """A tiny bar at the end of a system is a page-turn reminder ("3" over a short
    multi-rest, courtesy key signature), not a bar of its own."""
    for k, plan in enumerate(plans):
        if plan.n < 2 or len(plan.system.stacks) != plan.n or not plan.chosen:
            continue
        last_on_page = k + 1 == len(plans) or plans[k + 1].system.page != plan.system.page
        st = plan.system.stacks[-1]
        il = plan.system.staves[0].interline
        rests = all(g[-1].rest_only for g in plan.chosen.values()) or (
            plan.aud is not None and plan.aud[-1].rest_only)
        # both engines tend to read the courtesy key/rest glyphs there as notes, so on the
        # last system of a page the width alone decides
        if st.right - st.left < (6 if rests else 5) * il and (rests or last_on_page):
            for g in plan.chosen.values():
                g.pop()
            plan.times.pop()
            plan.xs.pop()
            plan.mr.pop(plan.n - 1, None)
            plan.printed.pop(plan.n - 1, None)
            plan.lettered.pop(plan.n - 1, None)
            plan.n -= 1
            plan.jumps = {min(j, plan.n): v for j, v in plan.jumps.items()}
            _clamp_vocal(plan)
            stats.notes.append(f"system {k + 1}: dropped {(st.right - st.left) / il:.1f}-interline"
                               " rest bar at the system end")


def resegment_rest_systems(plans: list[SysPlan], D: int, stats: Stats) -> None:
    """Rebuild systems that hold only rests from the printed numbers.

    homr finds no noteheads on such staves and Audiveris often misses the barlines
    between multi-measure rests, so "14 | 3 over 15-17" comes out as one bar. The
    printed bar number, ranges and counts tell how many bars there are.
    """
    for k, plan in enumerate(plans):
        if not plan.n or not plan.chosen or not all(b.rest_only for g in plan.chosen.values() for b in g):
            continue
        if plan.drawn:
            continue        # the barlines are drawn: nothing to rebuild
        ev = sorted(plan.evidence)
        if not ev:
            continue
        sy = plan.system
        width = (max(s.right for s in sy.staves) - min(s.left for s in sy.staves)) or 1
        segs: list[dict] = []          # one per printed bar: x, number, count
        for x, kind, a, b in ev:
            near = next((s for s in segs if abs(s["x"] - x) < 0.12 * width), None)
            if kind == "range":
                if near and (near.get("count") is None or near.get("kind") == "count"):
                    near.update(kind="range", number=a, count=b - a + 1, x=x)
                elif near and near.get("number") == a:
                    near.update(kind="range", count=b - a + 1)
                else:
                    segs.append({"x": x, "kind": "range", "number": a, "count": b - a + 1})
            elif kind == "count":
                if near and near["kind"] == "range":
                    continue
                segs.append({"x": x, "kind": "count", "number": None, "count": a})
            else:  # printed bar number at the start of a bar
                if any(s.get("number") == a for s in segs):
                    continue
                segs.append({"x": x, "kind": "number", "number": a, "count": None})
        segs.sort(key=lambda s: s["x"])
        if len(segs) <= plan.n:
            continue
        stats.notes.append(f"system {k + 1}: rest-only, {plan.n} -> {len(segs)} bars from printed numbers")
        m = len(segs)
        xs = [s["x"] for s in segs]
        bounds = [min(st.left for st in sy.staves)] + [(xs[i] + xs[i + 1]) / 2 for i in range(m - 1)] \
            + [max(st.right for st in sy.staves)]
        for gi, g in plan.chosen.items():
            proto = g[0]
            new = []
            for i in range(m):
                bar = B.rest_bar(proto.staves, B.bar_length(plan.times[0], D), D)
                bar.clefs, bar.key = proto.clefs, proto.key
                new.append(bar)
            new[0].items = [e for b in g for e in b.items if e.tag == "direction"] + new[0].items
            plan.chosen[gi] = new
        plan.times = [plan.times[0]] * m
        plan.xs = [(bounds[i], bounds[i + 1]) for i in range(m)]
        plan.jumps = {(m if j >= plan.n else j): v for j, v in plan.jumps.items()}
        plan.lettered = {}
        plan.singers = {(g, 0): v for (g, _), v in plan.singers.items()}
        plan.voice_text = {0: [e for v in plan.voice_text.values() for e in v]} if plan.voice_text else {}
        plan.n = m
        plan.mr = {i: ("range", s["number"], s["number"] + s["count"] - 1) if s["kind"] == "range"
                   else ("count", s["count"], s["count"]) for i, s in enumerate(segs) if s["count"]}
        plan.printed = {i: s["number"] for i, s in enumerate(segs) if s["number"] is not None}


def _shift(d: dict, at: int, by: int, keyed_by_group: bool = False) -> dict:
    """Re-index a per-bar dict after `by` bars were inserted before bar `at`."""
    if keyed_by_group:
        return {(g, j + (by if j >= at else 0)): v for (g, j), v in d.items()}
    return {j + (by if j >= at else 0): v for j, v in d.items()}


def _shift_set(s: set, at: int, by: int) -> set:
    return {(g, j + (by if j >= at else 0)) for g, j in s}


def expand_multirests(plans: list[SysPlan], crop: dict, D: int, stats: Stats) -> None:
    drop_courtesy_bars(plans, stats)
    resegment_rest_systems(plans, D, stats)
    counts = _multirest_counts(plans, crop, stats)
    for k, plan in enumerate(plans):
        # "15-17" over a rest: its first bar is printed bar 15
        for i, (kind, a, b) in plan.mr.items():
            if kind == "range" and i < plan.n:
                plan.printed.setdefault(i, a)
                # "124-131" then "131": that is 131A with the letter lost to OCR
                nk, ni = (k, i + 1) if i + 1 < plan.n else (k + 1, 0)
                if nk < len(plans) and plans[nk].printed.get(ni) == b and ni not in plans[nk].lettered:
                    del plans[nk].printed[ni]
                    plans[nk].lettered[ni] = (b, "A")
    for k, plan in enumerate(plans):
        for i in sorted((i for (kk, i) in counts if kk == k), reverse=True):
            count = counts[(k, i)]
            if count <= 1:
                continue
            length = B.bar_length(plan.times[i], D)
            for gi, g in plan.chosen.items():
                first = B.rest_bar(g[i].staves, length, D)
                first.items = [e for e in g[i].items if e.tag == "direction"] + first.items
                first.clefs, first.key = g[i].clefs, g[i].key
                extra = [B.rest_bar(g[i].staves, length, D) for _ in range(count - 1)]
                first.barlines = g[i].barlines & {"repeat-start"}       # the others stand at the rest's end
                extra[-1].barlines = g[i].barlines - {"repeat-start"}
                g[i:i + 1] = [first] + extra
            plan.times[i:i + 1] = [plan.times[i]] * count
            plan.xs[i:i + 1] = [plan.xs[i]] * count
            plan.labels = {(g_, j + (count - 1 if j > i else 0)): v for (g_, j), v in plan.labels.items()}
            plan.label_on = {(g_, j + (count - 1 if j > i else 0)): v for (g_, j), v in plan.label_on.items()}
            plan.pending = {(g_, j + (count - 1 if j > i else 0)): v for (g_, j), v in plan.pending.items()}
            plan.printed = _shift(plan.printed, i + 1, count - 1)
            plan.jumps = _shift(plan.jumps, i + 1, count - 1)
            plan.lettered = _shift(plan.lettered, i + 1, count - 1)
            plan.cues = _shift_set(plan.cues, i + 1, count - 1)
            plan.singers = _shift(plan.singers, i + 1, count - 1, keyed_by_group=True)
            plan.voice_text = _shift(plan.voice_text, i + 1, count - 1)
            plan.n += count - 1
            stats.multirest_bars_added += count - 1


# ------------------------------------------------------------------------ bar numbers

MAX_GAP = 99            # longest multi-rest / cut taken from printed numbers
ALIGN_PENALTY = 1.2     # a gap must be backed by more than one printed bar number ...
JUMP_WEIGHT = 1.5       # ... or by a cut mark ("[to] 97"), which is explicit
END_WEIGHT = 3.0        # the song's bar count (workbook) is known, not read
LETTER_NEAR = 12        # a lettered number ("131A") needs a plain number this close (bars, value)


@dataclass
class _Obs:
    j: int              # global bar index
    value: int          # position of that bar in the printed numbering (lettered bars count)
    weight: float
    kind: str           # number | jump
    label: str = ""     # as printed: "97", "131A"

    @property
    def offset(self) -> int:
        return self.value - (self.j + 1)


def _insert_rests(plan: SysPlan, i: int, count: int, D: int) -> None:
    """`count` rest bars before bar i of the plan (i == n: at its end)."""
    if not plan.n:
        return
    ref = min(i, plan.n - 1)
    time = plan.times[i - 1] if i > 0 else plan.times[0]
    length = B.bar_length(time, D)
    for gi, g in plan.chosen.items():
        staves = g[ref].staves
        g[i:i] = [B.rest_bar(staves, length, D) for _ in range(count)]
    plan.times[i:i] = [time] * count
    x = plan.xs[i][0] if i < plan.n else plan.xs[-1][1]
    plan.xs[i:i] = [(x, x)] * count
    plan.labels = _shift(plan.labels, i, count, keyed_by_group=True)
    plan.label_on = _shift(plan.label_on, i, count, keyed_by_group=True)
    plan.pending = _shift(plan.pending, i, count, keyed_by_group=True)
    plan.printed = _shift(plan.printed, i, count)
    plan.jumps = _shift(plan.jumps, i, count)
    plan.lettered = _shift(plan.lettered, i, count)
    plan.cues = _shift_set(plan.cues, i, count)
    plan.singers = _shift(plan.singers, i, count, keyed_by_group=True)
    plan.voice_text = _shift(plan.voice_text, i, count)
    plan.n += count


def _drop_bar(plans: list[SysPlan], k: int, i: int) -> None:
    """Remove bar i of plan k; its directions (tempo, text) move to the next bar."""
    plan = plans[k]
    nxt = (k, i + 1) if i + 1 < plan.n else next(((kk, 0) for kk in range(k + 1, len(plans))
                                                   if plans[kk].n), None)
    for gi, g in plan.chosen.items():
        dirs = [e for e in g[i].items if e.tag == "direction"]
        if dirs and nxt is not None and gi in plans[nxt[0]].chosen:
            plans[nxt[0]].chosen[gi][nxt[1]].items[0:0] = dirs   # index before the delete
        del g[i]
    del plan.times[i]
    del plan.xs[i]
    for attr in ("labels", "label_on", "pending"):
        d = getattr(plan, attr)
        setattr(plan, attr, _shift({kk: v for kk, v in d.items() if kk[1] != i}, i + 1, -1,
                                   keyed_by_group=True))
    plan.printed = _shift({j: v for j, v in plan.printed.items() if j != i}, i + 1, -1)
    plan.jumps = _shift(plan.jumps, i + 1, -1)
    plan.lettered = _shift({j: v for j, v in plan.lettered.items() if j != i}, i + 1, -1)
    plan.cues = _shift_set({c for c in plan.cues if c[1] != i}, i + 1, -1)
    # labels and text of a dropped (empty) bar act from the next one
    singers: dict = {}
    for (g, j), v in plan.singers.items():
        singers.setdefault((g, j - 1 if j > i else j), []).extend(
            [(0, name) for _, name in v] if j == i else v)
    plan.singers = singers
    text: dict = {}
    for j, v in plan.voice_text.items():
        text.setdefault(j - 1 if j > i else j, []).extend(v)
    plan.voice_text = text
    plan.n -= 1
    if plan.n:
        _clamp_vocal(plan)


def move_systems(plans: list[SysPlan], offsets: dict[int, tuple[int, int, int]], D: int, log=None) -> int:
    """Put passages that stand a bar beside their place in the full score (`full_score.offsets`) right: rest bars go in on
    one side and empty bars out on the other, so that everything else stays. Returns the number of moved systems."""
    def empty(k, i) -> bool:
        return all(n.find("rest") is not None for g in plans[k].chosen.values() for n in g[i].notes())

    def between(a, b) -> list:          # the empty bars after bar a and before bar b, (plan index, bar)
        return [(k, i) for k, plan in enumerate(plans) for i in range(plan.n) if a < (k, i) < b and empty(k, i)]
    runs, moved = [], 0
    for k in sorted(offsets):
        if runs and runs[-1][0] == offsets[k][0]:
            runs[-1][2] = k
        else:
            runs.append([offsets[k][0], k, k])
    ends = [((a, offsets[a][1]), (z, offsets[z][2])) for _, a, z in runs]
    for r in range(len(runs) - 1, -1, -1):          # from the end: the bars before keep their place
        d, a, z = runs[r]
        before = ends[r - 1][1] if r else (-1, 0)
        after = ends[r + 1][0] if r + 1 < len(runs) else (len(plans), 0)
        gap = between(ends[r][1], after) if d > 0 else between(before, ends[r][0])
        if not d or len(gap) < abs(d) or r + 1 < len(runs) and runs[r + 1][0] or r and runs[r - 1][0]:
            continue
        into = (a, 0) if d > 0 else (after[0], 0) if after[0] < len(plans) else (len(plans) - 1, plans[-1].n)
        jobs = [(q, "drop") for q in gap[-abs(d):]] + [(into, "rest")]
        for (k, i), what in sorted(jobs, reverse=True):
            _drop_bar(plans, k, i) if what == "drop" else _insert_rests(plans[k], i, abs(d), D)
        moved += z - a + 1
        if log:
            log.info(f"full score: systems #{plans[a].index + 1} to #{plans[z].index + 1} moved by {d:+d} bar(s)")
    return moved


def trim_to_song_bars(plans: list[SysPlan], bars: int, stats: Stats, log=None) -> None:
    """More bars than the song has (workbook `bars`): rest-only bars at the end go."""
    flat = [(k, i) for k, p in enumerate(plans) for i in range(p.n)]
    dropped = 0
    while len(flat) > bars:
        k, i = flat.pop()
        if not plans[k].chosen or not all(g[i].rest_only for g in plans[k].chosen.values()):
            break
        _drop_bar(plans, k, i)
        dropped += 1
    if dropped:
        msg = f"bars: dropped {dropped} rest bar(s) at the end (song has {bars} bars)"
        stats.notes.append(msg)
        if log:
            log.warning(msg)


def _without_surplus(bars: list[B.Bar] | None, n: int) -> list[B.Bar] | None:
    """A reading that has exactly as many empty bars as it has too many, without them; else as it was."""
    full = [b for b in bars or [] if not b.rest_only]
    return full if bars and len(full) == n < len(bars) else bars


def recounts(plans: list[SysPlan], surplus: list[tuple[int, int, int]]) -> dict[int, int]:
    """{system: bar count} for the surplus `align_bars` found: between two printed numbers d bars too many (negative:
    too few) were read, and exactly one system there has a reader that counted d fewer; else, for one bar, exactly one system
    ends with a narrow bar: the key / time signature that announces the next line, read as a bar by both readers."""
    def narrow(p: SysPlan) -> bool:
        w = [st.right - st.left for st in p.system.stacks]
        return len(w) == p.counts[0] >= 3 and w[-1] < 0.35 * sorted(w[:-1])[len(w) // 2 - 1]

    def missed(p: SysPlan) -> bool:
        """Audiveris' bars leave room for one more: one is far wider than the others, or they stop before the line's end."""
        w = [st.right - st.left for st in p.system.stacks]
        usual = sorted(w[1:] or w)[(len(w[1:] or w) - 1) // 2] if w else 0
        return usual > 0 and (max(w) >= 1.5 * usual
                              or max(s.right for s in p.system.staves) - p.system.stacks[-1].right >= 0.5 * usual)

    out = {}
    for first, last, d in surplus:
        open_ = [k for k in range(first, last + 1) if k not in out and plans[k].counts and (d > 0 or missed(plans[k]))]
        hits = [k for k in open_ if plans[k].counts[0] - d in plans[k].counts[1]] or \
            [k for k in open_ if d == 1 and narrow(plans[k])]
        if len(hits) == 1:
            out[hits[0]] = plans[hits[0]].counts[0] - d
    return out


def _courtesy(plan: SysPlan, i: int) -> bool:
    """The narrow last "bar" of a system: the key or time of the next one, printed after the last barline."""
    widths = [r - l for l, r in plan.xs]
    return i == plan.n - 1 > 0 and 0 < widths[i] < 0.6 * sorted(widths[:-1])[(plan.n - 1) // 2]


def align_bars(plans: list[SysPlan], D: int, stats: Stats, log=None, letters: list | None = None,
               song_end: int | None = None, pickup: bool | None = None) -> None:
    """Insert rest bars so that bar n of the output is printed bar n.

    Evidence: printed bar numbers, the first number of printed ranges ("15-17"), and
    cut marks ("[to] 97": the bar there is bar 97, the bars before it were cut).
    Lettered bars ("131A", "[to] 132C") are bars added in a revision: each takes a
    position of its own, so all parts showing them line up. OCR
    misreads some numbers, so the offset (printed - position) is chosen as the
    non-decreasing step function that agrees with the most evidence; every step costs
    ALIGN_PENALTY, so one stray number never shifts the rest of the part. `letters`: the song's
    lettered bars [(131, "A"), ...] when known (workbook row), else only those read. Bars are
    only added where no number is printed; where the numbers show the output ahead, the extra rest
    bars go. `song_end`: the position of the song's last bar (workbook `bars`, minus a pickup bar), a
    strong observation on the last output bar. `pickup`: whether the song starts with a pickup bar
    (workbook time row "0: ..."); None = unknown, then an offset of -1 at the start is taken as one.
    """
    flat = [(k, i) for k, p in enumerate(plans) for i in range(p.n)]
    if not flat:
        return
    systems = [p.system for p in plans]
    start = {}
    pos = 0
    for k, p in enumerate(plans):
        start[k] = pos
        pos += p.n
    # lettered bars ("131A": added after 131) shift every later number by one; a cut to
    # "132C" means 132A and 132B are skipped in this production and exist in no part
    # (user, 2026-10-15; a cut to a plain number keeps the bars between, as empty bars)
    # a lettered number counts only when plain numbers near it agree ("7A" is a misread
    # "72A"; taken as bar 7A it would shift every bar from 8 on)
    plain = [(start[k] + i, v) for k, p in enumerate(plans) for i, v in p.printed.items()
             if i < p.n and 0 < v <= 9999]

    def plausible(j: int, n: int) -> bool:
        near = sorted(v for jj, v in plain if abs(jj - j) <= LETTER_NEAR)
        return not near or abs(near[len(near) // 2] - n) <= LETTER_NEAR

    extra: set[tuple[int, str]] = set(letters or ())    # the song's `letters` row: known in advance
    bogus: set[tuple[int, int]] = set()
    for k, p in enumerate(plans):
        for i, (n, letter) in list(p.lettered.items()) + list(p.jumps.items()):
            # the song's lettered bars are known: another one is a misreading ("20A" for 29A, Anastasia 26)
            if letter and (not plausible(start[k] + i, n) or letters and (n, letter) not in letters):
                bogus.add((k, i))
    first = {}      # bar -> first lettered bar that exists after it ("[to] 132C" -> "C")
    for k, p in enumerate(plans):
        for i, (n, letter) in p.jumps.items():
            if letter and (k, i) not in bogus:
                first[n] = max(first.get(n, "A"), letter)
    for k, p in enumerate(plans):
        for i, (n, letter) in list(p.lettered.items()) + list(p.jumps.items()):
            if letter and (k, i) not in bogus:
                extra.update((n, chr(c)) for c in range(ord(first.get(n, "A")), ord(letter) + 1))

    def position(n: int, letter: str = "") -> int:
        return n + sum(1 for m, c in extra if m < n or (m == n and c <= letter))

    obs: list[_Obs] = []
    for k, p in enumerate(plans):
        for i, v in p.printed.items():
            if i < p.n and 0 < v <= 9999:
                obs.append(_Obs(start[k] + i, position(v), 1.0, "number", str(v)))
        for i, (n, letter) in p.lettered.items():
            if i < p.n and 0 < n <= 9999 and (k, i) not in bogus:
                obs.append(_Obs(start[k] + i, position(n, letter), 1.0, "number", f"{n}{letter}"))
        for i, (n, letter) in p.jumps.items():
            if start[k] + i < len(flat) and 0 < n <= 9999 and (k, i) not in bogus:
                obs.append(_Obs(start[k] + i, position(n, letter), JUMP_WEIGHT, "jump", f"{n}{letter}"))
    if song_end:
        obs.append(_Obs(len(flat) - 1, song_end, END_WEIGHT, "end", f"{song_end} (song end)"))
    obs.sort(key=lambda o: (o.j, o.kind != "jump"))
    if not obs:
        return

    def at(j: int) -> str:
        k, i = flat[j]
        return f"{where(systems, k)} bar {i + 1}"

    def restart(o: _Obs) -> bool:
        return o.label == "1" and o.value == 1      # not after lettered bars A-D (Anastasia 19)

    # the step function: a chain of agreeing evidence; between links the offset may
    # change (each change costs ALIGN_PENALTY)
    score = [0.0] * len(obs)
    back: list[int | None] = [None] * len(obs)
    for t, o in enumerate(obs):
        # start at offset 0, or -1: a pickup bar before bar 1 (it stays the output's bar 1)
        free = (0, -1) if pickup is None else (-1,) if pickup else (0,)
        best, arg = o.weight - (0.0 if o.offset in free else ALIGN_PENALTY), None
        if abs(o.offset) > MAX_GAP:
            best = float("-inf")
        for u in range(t):
            q = obs[u]
            if q.j == o.j and q.offset != o.offset or abs(q.offset - o.offset) > MAX_GAP:
                continue
            cand = score[u] + o.weight - (ALIGN_PENALTY if q.offset != o.offset else 0.0)
            if cand > best:
                best, arg = cand, u
        score[t], back[t] = best, arg
    end = max(range(len(obs)), key=lambda t: score[t])
    chain: list[int] = []
    if score[end] > 0:
        t = end
        while t is not None:
            chain.append(t)
            t = back[t]
        chain.reverse()
    numbers = [obs[t].offset for t in chain if obs[t].kind == "number"]
    if pickup is False and len(numbers) > 2 and set(numbers) == {-1} and obs[chain[-1]].kind == "end" and not obs[chain[-1]].offset:
        # a book that leaves the pickup bar out of its count, in a song whose other books count it (Ghost 16
        # PianoReduction): every number is one behind and the song's last bar is right
        msg = "bar numbers: the pickup bar is not counted here; every printed number is taken one higher"
        stats.notes.append(msg)
        if log:
            log.info(msg)
        for p in plans:
            p.printed = {i: v + 1 for i, v in p.printed.items()}
        return align_bars(plans, D, stats, log, letters, song_end, pickup)
    if chain and obs[chain[0]].offset < -bool(pickup) and obs[chain[0]].kind != "end":
        # more bars before the first number than it allows: empty ones are no music (a
        # stack before a start repeat, a misread rest count); a pickup bar has notes
        n_extra = -obs[chain[0]].offset - bool(pickup)
        lead = flat[:n_extra]
        if len(lead) == n_extra and all(all(g[i].rest_only for g in plans[k].chosen.values())
                                      for k, i in lead):
            msg = (f"bar numbers: dropped {n_extra} empty bar(s) at {at(0)} before printed bar "
                   f"{obs[chain[0]].label} at {at(obs[chain[0]].j)}")
            stats.notes.append(msg)
            if log:
                log.warning(msg)
            for k, i in reversed(lead):
                _drop_bar(plans, k, i)
            return align_bars(plans, D, stats, log, letters, song_end, pickup)
    # offset before the first anchor: 0, or -1 when bar 1 is preceded by a pickup bar
    base = -1 if pickup or (pickup is None and chain and obs[chain[0]].offset == -1) else 0
    stats.pickup, stats.letters = base == -1, sorted(extra)
    # numbers inside a step whose offsets lie between its two sides split it: the total
    # padding stays, part of it moves to where the evidence puts it (a cut mark whose
    # "[to]" OCR lost leaves only the number)
    refined: list[int] = []
    prev_off, prev_j = base, -1
    for t in chain + [None]:
        nxt_off = obs[t].offset if t is not None else None
        nxt_j = obs[t].j if t is not None else len(flat)
        if nxt_off is not None and nxt_off != prev_off:
            lo, hi = sorted((prev_off, nxt_off))
            up = nxt_off > prev_off
            mids = [u for u in range(len(obs)) if prev_j < obs[u].j < nxt_j
                    and lo < obs[u].offset < hi]
            # longest run of them that is monotone in the step's direction
            best: dict[int, list[int]] = {}
            for u in mids:
                cands = [best[v] for v in best if obs[v].j < obs[u].j and
                         (obs[v].offset <= obs[u].offset if up else obs[v].offset >= obs[u].offset)]
                best[u] = max(cands, key=len, default=[]) + [u]
            refined += max(best.values(), key=len, default=[])
        if t is not None:
            refined.append(t)
            prev_off, prev_j = nxt_off, nxt_j
    chain = refined
    on_chain = set(chain)

    # a line with more or fewer bars than Audiveris has barlines only guesses where its bars are: its numbers do not
    # count when they contradict the lines before and after it by the same amount (Anastasia 17 Trombone 37-40)
    for k, p in enumerate(plans):
        own = [t for t in chain if flat[min(obs[t].j, len(flat) - 1)][0] == k and obs[t].kind != "end"]
        i = chain.index(own[0]) if own else 0
        after = chain[i + len(own):i + len(own) + 1]
        if own and after and p.counts and p.counts[0] != len(p.system.stacks) and len({obs[t].offset for t in own}) == 1 \
                and obs[own[0]].offset != (obs[chain[i - 1]].offset if i else base) == obs[after[0]].offset:
            chain = [t for t in chain if t not in own]
    steps = []          # (anchor obs, previous offset, previous anchor j)
    prev_off, prev_j = base, -1
    for t in chain:
        o = obs[t]
        if o.offset != prev_off:
            steps.append((o, prev_off, prev_j))
        prev_off, prev_j = o.offset, o.j
    if stats.surplus is None:       # the first round, before rest bars are dropped
        # not where the bar too many is one only homr read at the line's end: it goes below, both readers' counts are right
        beyond = lambda o, pj: sum(_courtesy(plans[k], i) and 0 < (plans[k].counts or (0,))[0] <= i for k, i in flat[pj + 1:o.j])
        stats.surplus = [(flat[max(pj, 0)][0], flat[max(o.j - (o.kind != "end"), 0)][0], before - o.offset)
                         for o, before, pj in steps if o.offset < before and not restart(o) and beyond(o, pj) < before - o.offset
                         or o.offset > before and o.kind == "number"]

    def offset_at(j: int) -> int:
        off = base
        for t in chain:
            if obs[t].j <= j:
                off = obs[t].offset
        return off

    # numbers off the chain: the output bar there follows from the padding before it
    # (padding = the increases so far); report the ones that disagree
    def output_bar(j: int) -> int:
        pad = 0
        prev = base
        for t in chain:
            if obs[t].j > j:
                break
            if obs[t].offset > prev:
                pad += obs[t].offset - prev
            prev = obs[t].offset
        return j + 1 + pad

    rejected = 0
    for t, o in enumerate(obs):
        if t in on_chain or o.value == o.j + 1 + offset_at(o.j):
            continue
        what = "cut mark [to]" if o.kind == "jump" else "printed bar number"
        msg = (f"bar numbers: {what} {o.label} at {at(o.j)} ignored (output bar "
               f"{output_bar(o.j)}): not confirmed by the numbers around it (likely misread)")
        stats.notes.append(msg)
        rejected += 1
        if log and rejected <= 25:
            log.warning(msg)
    if log and rejected > 25:
        log.warning(f"bar numbers: {rejected - 25} more ignored numbers (see pipeline.json notes)")
    for o, before, pj in steps:
        if o.offset < before and restart(o):
            msg = (f"bar numbers: numbering restarts at 1 at {at(o.j)}: the next piece? "
                   "(check pages / skip_systems)")
            stats.notes.append(msg)
            if log:
                log.warning(msg)
        elif o.offset < before:
            # bars can only be added: from here on the output runs ahead
            ahead = output_bar(o.j) - o.value
            msg = (f"bar numbers: output is {ahead} bar(s) ahead from {at(o.j)} on (printed "
                   f"{o.label}, output bar {output_bar(o.j)}): {before - o.offset} extra bar(s) "
                   f"read since {at(pj) if pj >= 0 else 'the start'}; bars kept")
            stats.notes.append(msg)
            if log:
                log.warning(msg)

    rest_only = {j: all(g[i].rest_only or g[i].ranked_rest for g in plans[k].chosen.values())
                 if plans[k].chosen else False
                 for j, (k, i) in enumerate(flat)}
    # output ahead: the extra bars are most likely rest bars of an over-counted multi-rest; drop
    # the last rest bars before the number (user 2026-10-18: bar count and lengths must match)
    drops = []
    for o, before, pj in steps:
        d = before - o.offset
        rests = [j for j in range(pj + 1, o.j) if rest_only[j]]
        # bars past their system's Audiveris stacks (a courtesy key read as a bar by homr)
        beyond = [j for j in range(pj + 1, o.j) if 0 < len(plans[flat[j][0]].system.stacks) <= flat[j][1]]
        if d > 0 and not restart(o) and len(notice := [j for j in range(pj + 1, o.j + (o.kind == "end"))
                                                       if _courtesy(plans[flat[j][0]], flat[j][1])]) >= d:
            drops += notice[-d:]
        elif d > 0 and not restart(o) and len(rests) >= d:
            drops += rests[-d:]
        elif d > 0 and not restart(o) and len(set(rests) | set(beyond)) >= d:
            drops += (beyond + [j for j in reversed(rests) if j not in beyond])[:d]
        elif d > 0 and not restart(o) and o.kind == "number" and o.j - pj - 1 == d and pj >= 0:
            drops += range(pj + 1, o.j)     # nothing else stands between two printed numbers (Anastasia 26 Timpani)
        elif d > 0 and not restart(o) and o.kind != "end":
            # nothing to drop after the anchor: the anchor's number may only agree by chance;
            # the last rest bars before it, back to the previous change of offset (not for the
            # song end: extra bars there are trimmed at the end)
            since = max((obs[t].j for t in chain if obs[t].j < pj and obs[t].offset != before), default=-1)
            back = [j for j in range(since + 1, pj) if rest_only[j]]
            if len(back) >= d:
                drops += back[-d:]
    drops = sorted(set(drops))      # two steps may pick the same bar
    if drops:
        msg = f"bar numbers: dropped {len(drops)} extra bar(s) at " + ", ".join(at(j) for j in drops)
        stats.notes.append(msg)
        if log:
            log.warning(msg)
        for j in sorted(drops, reverse=True):
            _drop_bar(plans, *flat[j])
        return align_bars(plans, D, stats, log, letters, song_end, pickup)
    inserts = []        # (global position: insert before this bar, count, why)
    for o, before, pj in steps:
        d = o.offset - before
        if d <= 0:
            continue
        if o.kind == "jump":
            inserts.append((o.j, d, f"cut mark [to] {o.label}"))
            continue
        # no cut mark: most likely a rest whose count was not read; extend the last rest
        # bar before the number, else put the bars at the system break in the gap (U12: an
        # unread "[to] 16" cut, printed at the system end; a number at that system's start,
        # "16" read as "6", counts as in the gap), else right before the number
        rests = [j for j in range(max(pj, 0), o.j) if rest_only[j]]
        breaks = [j for j in range(max(pj, 1), o.j + 1) if flat[j][1] == 0]
        if rests:
            inserts.append((rests[-1] + 1, d, f"after the rest at {at(rests[-1])}, printed bar "
                                             f"number {o.label} at {at(o.j)}"))
        elif breaks:
            inserts.append((breaks[-1], d, f"at the system break, printed bar number {o.label} "
                                           f"at {at(o.j)}"))
        else:
            inserts.append((o.j, d, f"printed bar number {o.label}"))
    for j, d, why in sorted(inserts, key=lambda x: -x[0]):
        if j < len(flat):
            k, i = flat[j]
        else:
            k, i = flat[-1][0], plans[flat[-1][0]].n
        if i == 0 and j > 0:
            # between systems: at the end of the previous one (where the cut is printed)
            k, i = flat[j - 1][0], flat[j - 1][1] + 1
        _insert_rests(plans[k], i, d, D)
        stats.alignment_bars_added += d
        msg = f"bar numbers: {d} rest bar(s) inserted before {at(min(j, len(flat) - 1))} ({why})"
        stats.notes.append(msg)
        if log:
            log.info(msg)


# ----------------------------------------------------------------------------- parts

TEMPO_TERMS = re.compile(
    r"\b(rall|rit|ritard|riten|accel|tempo|poco|mosso|meno|pi[uù]|attacca|segue|maestoso|"
    r"lento|largo|adagio|andante|moderato|allegro|allegretto|presto|vivace|rubato|"
    r"fermata|colla|freely|slowly|broadly|driving|tacet|cresc|dim|decresc|morendo|dolce)\b", re.I)
TO_LABEL = re.compile(r"^\W*to\s", re.I)     # "to Flute - fast", "[to Drum Set]"
STAFF_TERMS = re.compile(r"\b(loco|8va|8vb|15ma|pizz|arco|div|unis|solo|tutti|rh|lh|mute|"
                         r"senza|con|sord|ped|pedal)\b", re.I)


def is_system_text(text: str) -> bool:
    """Tempo / expression marks ("Maestoso", "poco rall.", "Regal, ghostly") apply to the
    whole system; labels, dialogue and playing instructions belong to their staff."""
    t = text.strip()
    if ":" in t or t.startswith(("(", "[")) or STAFF_TERMS.search(t):
        return False
    return bool(TEMPO_TERMS.search(t))


def _loose_text(text: str) -> bool:
    """Short text above the top staff that is neither a tempo mark nor a playing instruction
    (style words, labels of the piano reduction's cue lines)."""
    t = text.strip()
    words = t.split()
    return not is_system_text(t) and not STAFF_TERMS.search(t) and not PLAY_WORDS.search(t) \
        and not re.search(r"\b(mute|open|fill|sim|subito|fade out|brushes|rods|strumming)\b", t, re.I) and len(words) <= 3 \
        and not (len(words) > 1 and t[-1] in ".?!;,")


def _norm(s: str) -> list[str]:
    return [w for w in re.split(r"[^\w]+", s.lower()) if len(w) >= 3]


def match_instrument(text: str, instruments: list[dict]) -> str | None:
    """The instrument a label names: the text starts with a name/alias ("Glock - soft
    mallets"), else it holds a 4+ letter word of exactly one instrument ("Sus Cymbal" ->
    Cymbal; "Tree" is no match when Bell Tree and Mark Tree are both listed)."""
    words = _norm(text)
    if not words:
        return None
    owners: dict[str, set[str]] = {}
    for ins in instruments:
        for alias in [ins["name"], *ins.get("aliases", [])]:
            aw = _norm(alias)
            if alias.startswith("(") and alias.lower() in text.lower():
                return ins["name"]
            if aw and words[:len(aw)] == aw:
                return ins["name"]
            for w in aw:
                if len(w) >= 4:
                    owners.setdefault(w, set()).add(ins["name"])
    hits = {next(iter(owners[w])) for w in words if len(owners.get(w, ())) == 1}
    return hits.pop() if len(hits) == 1 else None


def instruments_from(meta: dict, credits: list[T.Line], words: list[str]) -> list[dict]:
    spec = meta.get("instruments")
    if spec:
        out = []
        for it in spec:
            if isinstance(it, str):
                out.append({"name": it, "aliases": []})
            else:
                out.append({**it, "aliases": list(it.get("aliases") or [])})
        return out
    # header lines listing the instruments ("Timpani", "Sus Cymbal", ...) that also
    # appear as a label inside the music
    out = []
    for ln in credits:
        cand = {"name": ln.text, "aliases": []}
        if T.is_words(ln.text) and len(ln.text) <= 30 and \
                any(match_instrument(w, [cand]) for w in words):
            out.append(cand)
    return out


CLEF_CLASS = {"percussion": "perc", "perc": "perc", "pitched": "pitched", "treble": "pitched",
              "bass": "pitched"}


def _clef_class(bar: B.Bar) -> str:
    sign = (bar.clefs.get(1) or ("", "", ""))[0]
    return "perc" if sign == "percussion" else ("pitched" if sign else "")


TRANSPOSE_KEYS = {"C": (0, 0), "B": (-1, -1), "Bb": (-1, -2), "A": (-2, -3), "Ab": (-2, -4),
                  "G": (-3, -5), "F#": (-4, -6), "F": (-4, -7), "E": (-5, -8), "Eb": (-5, -9),
                  "D": (-6, -10), "Db": (-6, -11)}


def parse_transpose(spec) -> tuple[int, int, int]:
    """(diatonic, chromatic, octave-change) from written to sounding pitch.

    "Bb" / "F" / "Eb" / "A": the key's pitch below written C (clarinet, horn, alto sax, ...);
    "8va" / "8vb" add an octave ("Bb 8vb" tenor sax, "8vb" double bass, "8va" piccolo);
    or a dict {diatonic, chromatic, octave_change}.
    """
    if not spec:
        return 0, 0, 0
    if isinstance(spec, dict):
        return (int(spec.get("diatonic", 0)), int(spec.get("chromatic", 0)),
                int(spec.get("octave_change", spec.get("octave-change", 0))))
    d = c = o = 0
    for tok in str(spec).replace("♭", "b").replace("♯", "#").split():
        t = tok.lower()
        if t in ("8va", "8ve"):
            o += 1
        elif t == "8vb":
            o -= 1
        elif t == "15mb":
            o -= 2
        elif t == "15ma":
            o += 2
        else:
            key = next((k for k in TRANSPOSE_KEYS if k.lower() == t), None)
            if key is None:
                raise ValueError(f"transpose: unknown '{tok}' (use e.g. Bb, F, Eb, \"Bb 8vb\", 8vb)")
            d, c = TRANSPOSE_KEYS[key]
    return d, c, o


def bar_index(plans: list[SysPlan], pages: list[Page], check: set = frozenset()) -> list[dict]:
    """Where each output bar is printed: sheet (page of the book's subset PDF, 1-based), system, x range and the
    staves' y ranges as fractions of the page (review_tool render --clip takes them as they are).
    `check`: the bars the full score contradicts (full_score.place_notes)."""
    size = {p.number: (p.width or 1, p.height or 1) for p in pages}
    out, pos = [], 0
    for p in plans:
        sy = p.system
        w, h = size.get(sy.page, (1, 1))
        # vocal score: how many of the staves, counted from the top, are the singers' (not the orchestra cue, the piano)
        sung = None if sy.piano_group is None else sum(
            len(g) for gi, g in enumerate(sy.groups()[:sy.piano_group]) if gi not in sy.cue_groups)
        for i in range(p.n):
            x0, x1 = p.xs[i] if i < len(p.xs) else (None, None)
            out.append({"bar": pos + i + 1, "printed": p.printed.get(i), "sheet": sy.page, "system": sy.id,
                        "x": None if x0 is None else [round(x0 / w, 4), round(x1 / w, 4)],
                        "staves": [[round(st.top / h, 4), round(st.bottom / h, 4)] for st in sy.staves],
                        "sung": sung, "check": pos + i + 1 in check})
        pos += p.n
    return out


@dataclass
class OutPart:
    name: str
    staves: int
    bars: list[B.Bar | None]
    changes: dict[int, dict] = field(default_factory=dict)   # bar -> instrument (name, transpose)


def build_parts(plans: list[SysPlan], split: bool, instruments: list[dict],
                part_names: dict[int, str], doubling: bool = False,
                transpose=None) -> tuple[list[OutPart], list]:
    """Tracks (output track id per staff group) -> parts.

    split: single-staff tracks are cut into one part per instrument; doubling: they stay
    one part that changes instrument. The instrument of a bar: a printed label there;
    else a pending "to X" once the track plays again; else, if the clef class changes
    (percussion <-> pitched): with `clef:` given in the instruments, the one that played
    most bars of that class on this track (the main instrument), else the next unused
    one; else the current one.
    A lower track that never had one starts with the `lower_staff` instrument.
    The `kit` instrument (drum set): a label of another percussion instrument inside a kit passage
    takes only the hits of its bar from the label on; the kit goes on (user 2026-10-18).
    """
    total = sum(p.n for p in plans)
    times: list = []
    for p in plans:
        times += p.times
    switching = (split or doubling) and bool(instruments)
    tracks: dict[int, list[B.Bar | None]] = {}
    staves: dict[int, int] = {}
    owner: dict[int, list[str | None]] = {}
    pos = 0
    cur: dict[int, str | None] = {}
    pend: dict[int, str] = {}
    klass: dict[str, str] = {x["name"]: CLEF_CLASS[str(x["clef"]).lower()]
                             for x in instruments if x.get("clef")}
    declared = bool(klass)
    track_cls: dict[int, str] = {}   # clef class of the track's last bar
    used: list[str] = []             # first-use order
    played: Counter = Counter()      # (track, instrument) -> bars with notes
    lower = next((x["name"] for x in instruments if x.get("lower_staff")), None)
    kit = next((x["name"] for x in instruments if x.get("kit")), None)
    hits: dict[tuple[int, int], tuple[str, int]] = {}    # (track, bar) -> (instrument, onset)
    last_perc: str | None = None     # the percussion instrument of the last bar that had one, on any track

    def unused(cls: str | None = None) -> str | None:
        return next((x["name"] for x in instruments if x["name"] not in used
                     and (cls is None or klass.get(x["name"], cls) == cls)), None)

    # one staff group in every system: one track, whatever Audiveris' logical part says (a boxed
    # rehearsal number read as a part name split Anastasia 5 Bass bars 83-86 into a second part)
    single = all(len(p.system.groups()) == 1 for p in plans)
    for p in plans:
        for gi, g in enumerate(p.system.groups()):
            if gi not in p.chosen:
                continue
            L = 1 if single else p.system.logical[gi]
            tracks.setdefault(L, [None] * total)
            owner.setdefault(L, [None] * total)
            staves[L] = max(staves.get(L, 1), len(g))
            for i, bar in enumerate(p.chosen[gi]):
                tracks[L][pos + i] = bar
                if not (switching and len(g) == 1):
                    continue
                cls = _clef_class(bar)
                label = p.labels.get((gi, i))
                # back from a pitched instrument (Timpani) to a track that played the kit: still a kit passage
                back_to_kit = cls == "perc" and track_cls.get(L) == "pitched" and played[(L, kit)] > 0
                if label and kit and (cur.get(L) == kit or back_to_kit) and label != kit \
                        and klass.get(label) == "perc":
                    hits[(L, pos + i)] = (label, p.label_on.get((gi, i), 0))
                    if label not in used:
                        used.append(label)
                    label = None
                if label:
                    cur[L] = label
                    pend.pop(L, None)
                elif pend.get(L) and not bar.rest_only:
                    cur[L] = pend.pop(L)
                elif cls and track_cls.get(L) and cls != track_cls[L] and cur.get(L):
                    back = max((n for (t, n) in played if t == L and klass.get(n) == cls),
                               key=lambda n: played[(L, n)], default=None)
                    cur[L] = ((back or unused(cls)) if declared else unused()) \
                        or (last_perc if cls == "perc" else None) or cur[L]     # played on the other staff (26, 29)
                if cur.get(L) is None:
                    # a new percussion staff under a pitched one goes on with what the drummer just played
                    # (Triangle, Anastasia 6), else with the next percussion instrument, never with the Timpani
                    cur[L] = (lower if L > 1 else None) or (last_perc or unused(cls) if cls == "perc" else None) \
                        or unused() or instruments[0]["name"]
                if (gi, i) in p.pending:
                    pend[L] = p.pending[(gi, i)]
                name = cur[L]
                if L > 1 and kit and name == lower and name != kit and len(
                        {(u.findtext("display-step"), u.findtext("display-octave"))
                         for u in (n.find("unpitched") for n in bar.notes()) if u is not None}) >= 2:
                    name = kit      # the `lower_staff` instrument plays one line; hits on 2+ lines are the kit
                owner[L][pos + i] = name
                if name not in used:
                    used.append(name)
                if klass.get(name) == "perc":
                    last_perc = name
                if not bar.rest_only:
                    played[(L, name)] += 1
                    if cls:
                        klass.setdefault(name, cls)
                if cls:
                    track_cls[L] = cls
        pos += p.n
    ins = {x["name"]: x for x in instruments}
    parts: list[OutPart] = []
    if not split:
        for L in sorted(tracks):
            part = OutPart(part_names.get(L, f"Part {L}"), staves[L], tracks[L])
            if switching and any(owner[L]):
                prev = None
                for g, name in enumerate(owner[L]):
                    if name and name != prev:
                        part.changes[g] = ins[name]
                        prev = name
            elif transpose:
                part.changes[0] = {"transpose": transpose}
            parts.append(part)
        return parts, times
    by_name: dict[str, OutPart] = {}
    order = [i["name"] for i in instruments if i["name"] in used]
    for name in order:
        by_name[name] = OutPart(name, 1, [None] * total, {0: ins[name]})
    for L in sorted(tracks):
        if staves[L] > 1 or not any(owner[L]):
            by_name[f"__{L}"] = OutPart(part_names.get(L, f"Part {L}"), staves[L], tracks[L])
            continue
        for g, bar in enumerate(tracks[L]):
            if bar is not None and owner[L][g]:
                if (L, g) in hits:
                    name, on = hits[(L, g)]
                    ons = {o for o, el in B.onsets(bar) if el.tag == "note" and el.find("rest") is None}
                    own, bar = bar, copy.deepcopy(bar)
                    B.cues_to_rests(own, 1, {o for o in ons if o < on})
                    B.cues_to_rests(bar, 1, {o for o in ons if o >= on})
                    by_name[name].bars[g] = own
                by_name[owner[L][g]].bars[g] = bar
    return list(by_name.values()), times


def one_line_position(changes: dict) -> str | None:
    """R43: the staff position of every hit of a one-instrument percussion part (no kit), as in the
    truths: the instrument's `line`, else D4 for a wood block, else E4 (MuseScore's single line). A
    percussion instrument with no `sound` or a drum set's (not marked `kit`) keeps its positions."""
    ins = list(changes.values())
    if not ins or any(str(x.get("clef", "")).lower() != "percussion" or x.get("kit")
                      or x.get("sound") in (None, "", "drum.group.set") for x in ins):
        return None
    lines = {x.get("line") or ("D4" if x.get("sound") == "wood.wood-block" else "E4") for x in ins}
    return lines.pop() if len(lines) == 1 else None


def _canonical_singers(plans: list[SysPlan]) -> dict[str, str]:
    """OCR spellings of one label ("DMITRY", "DMlTRY") -> the most frequent one."""
    import Levenshtein

    counts = Counter(name for p in plans for v in p.singers.values() for _, name in v)
    male = re.compile(MALE_VOICES, re.I)
    out: dict[str, str] = {}
    for name, _ in counts.most_common():
        # "ALL MEN" is no spelling of "ALL WOMEN" (ratio 0.875, Anastasia 3: the men's line was lost)
        out[name] = next((c for c in out.values() if c == out.get(c) and _spelling(c, name)
                          and bool(male.search(c)) == bool(male.search(name))), name)
    for name in counts:
        # "THREE" whose second row "CHILDREN:" was not read, "THE TSARINA" beside "TSARINA" (Anastasia 20)
        longer = {out[c] for c in counts if re.fullmatch(rf"{re.escape(name)} [A-Z]+", c)} - {out[name]}
        numbered = re.fullmatch(r"\d+ (.+ \d+)", name)       # a bar number read into the label: "6 GROUP 2" (Anastasia 25)
        if name.startswith("THE ") and name[4:] in counts:
            out[name] = out[name[4:]]
        elif numbered and numbered[1] in counts:
            out[name] = out[numbered[1]]
        elif len(longer) == 1 and name in ("TWO", "THREE", "FOUR", "FIVE"):
            out[name] = longer.pop()
    return out


def _spelling(a: str, b: str) -> bool:
    """`b` is an OCR spelling of label `a`: Levenshtein ratio >= 0.85 and the same numbers
    ("DRUNK 1" is no spelling of "DRUNK 3", Anastasia 8)."""
    import Levenshtein

    return Levenshtein.ratio(a.upper(), b.upper()) >= 0.85 and re.findall(r"\d+", a) == re.findall(r"\d+", b)


MALE_VOICES = r"\b(men|male|tenors?|bass(es)?|baritones?)\b"


def male_pattern(names=()) -> re.Pattern:
    """Singer names written in treble-8vb: MALE_VOICES and the workbook's `male_voices`, as whole
    words ("Men" is not in "Women", "Tsar" not in "Tsarina")."""
    return re.compile("|".join([MALE_VOICES] + [rf"\b{re.escape(str(n))}\b" for n in names or ()]), re.I)


_DUET = re.compile(r"\s*(?:\+|&|,|\bAND\b)\s*")


def _known(name: str, known: set[str]) -> str:
    """The single label `name` is a spelling of ("DIMITRY" -> "DMITRY", Levenshtein ratio >= 0.85), else name."""
    import Levenshtein

    best = max(known, key=lambda k: Levenshtein.ratio(k.upper(), name.upper()), default=None)
    return best if best and _spelling(best, name) else name


def _singers_of(label: str, known: set[str], groups: dict | None = None) -> list[str]:
    """"DOWAGER+ANASTASIA" -> ["DOWAGER EMPRESS", "ANASTASIA"]: each name, or the one
    single label elsewhere in the score that starts with it (or is spelled like it); a single
    label -> [label]. `groups` (song meta `singer_groups`, {"Both": ["Vlad", "Dmitry"]}): a label
    that names those singers."""
    members = next((m for g, m in (groups or {}).items() if str(g).upper() == label.upper()), None)
    if members:
        return [_known(str(m), known) for m in members]
    names = [s.strip() for s in _DUET.split(label) if s.strip()]
    if len(names) < 2:
        return [label]
    out = []
    for n in names:
        longer = [k for k in known if k.startswith(n + " ")]
        out.append(longer[0] if len(longer) == 1 else _known(n, known))
    return out


def _octave_treble(part: OutPart, all_bars: bool = True) -> None:
    """A male voice printed in treble clef sounds an octave lower: treble-8vb clef with the
    pitches an octave down (the convention of the ground truths here). all_bars False: only where the
    printed clef has the 8 (Bar.low)."""
    for bar in part.bars:
        if bar is None or not (all_bars or bar.low) or bar.clefs.get(1, ("G", "2", ""))[:2] != ("G", "2") \
                or bar.clefs.get(1, ("", "", ""))[2]:
            continue
        bar.clefs = {**bar.clefs, 1: ("G", "2", "-1")}
        for n in bar.notes():
            o = n.find("pitch/octave")
            if o is not None and o.text:
                o.text = str(int(o.text) - 1)


def _match_staves(plans: list[SysPlan]) -> None:
    """A system that leaves out empty singers' staves: its staves are those of the system before with the same clefs
    (treble, treble-8), else those of the last full system (Ghost 6 bars 38-47), of several choices the one that sang
    last (Ghost 14 bar 56), the uppermost if a name is printed; the readers number them from the top."""
    full: list[tuple[int, bool]] = []
    last: tuple[list[bool], list[int]] = ([], [])
    sang: set[int] = set()
    for p in plans:
        gis = [gi for gi in p.chosen if gi != p.system.piano_group and gi not in p.system.cue_groups and p.chosen[gi]]
        if not gis:
            continue
        clefs, lines = [p.chosen[gi][0].low for gi in gis], [p.system.logical[gi] for gi in gis]
        if len(gis) >= len(full):
            full = list(zip(lines, clefs))
        elif clefs == last[0]:
            lines = last[1]
        else:
            fits = [[line for line, _ in c] for c in combinations(full, len(gis)) if [low for _, low in c] == clefs]
            named = any(p.singers.get((gi, 0)) for gi in gis)
            lines = max(fits, key=lambda c: 0 if named else len(sang & set(c)), default=lines)
        for gi, line in zip(gis, lines):
            p.system.logical[gi] = line
        last = clefs, lines
        sang = {line for gi, line in zip(gis, lines) if not p.chosen[gi][-1].rest_only}


def _sung(bar: B.Bar) -> list[tuple]:
    """(onset, staff step, duration, treble-8?) of the notes: the men an octave below the women are a line of their own."""
    return [(on, _staff_step(n), int(n.findtext("duration") or 0), bar.low) for on, n in B.onsets(bar)
            if n.tag == "note" and n.find("rest") is None]


def _joined(a: B.Bar, b: B.Bar, D: int) -> B.Bar | None:
    """One bar of two that sing one after the other (a phrase that starts on another staff: Anastasia 25 bar 7), None if
    they overlap or have several voices."""
    if _sung(b) < _sung(a):
        a, b = b, a
    end, start = max(on + d for on, _, d, _ in _sung(a)), _sung(b)[0][0]
    if end > start or any(el.tag in ("backup", "forward") for el in a.items + b.items):
        return None
    gap = _rests(Fraction(start - end, D))
    if sum(gap) != Fraction(start - end, D):
        return None
    rests = []
    for q in gap:
        rests.append(etree.Element("note"))
        etree.SubElement(rests[-1], "rest")
        etree.SubElement(rests[-1], "duration").text = str(int(q * D))
        etree.SubElement(rests[-1], "voice").text = "1"
        etree.SubElement(rests[-1], "type").text = TYPES[q][0]
        for _ in range(TYPES[q][1]):
            etree.SubElement(rests[-1], "dot")
    out = copy.deepcopy(a)
    out.items = [el for on, el in B.onsets(out) if on < end] + rests + copy.deepcopy([el for on, el in B.onsets(b) if on >= start])
    return out


def _lines_per_singer(plans: list[SysPlan], canon: dict) -> dict[tuple, int]:
    """(plan, singer, group) -> 1, 2 ... for the staves of a system on which one label ("ENS.") sings different notes at the
    same time: all but the first (with the name printed on it) become parts of their own ("Ens 2"; Ghost 6 lost 82 bars)."""
    out, cur = {}, {}
    for p in plans:
        staves: dict[str, set] = {}
        printed = {(gi, canon.get(name, name)) for (gi, _), labels in p.singers.items() for _, name in labels}
        for i in range(p.n):
            sung: dict[str, list] = {}
            for gi in p.chosen:
                if gi == p.system.piano_group or gi in p.system.cue_groups:
                    continue
                L, labels = p.system.logical[gi], sorted(p.singers.get((gi, i), []))
                if labels:
                    cur[L] = canon.get(labels[-1][1], labels[-1][1])
                bar = p.chosen[gi][i]
                if L not in cur or bar.rest_only or labels and labels[-1][0] > 0:      # a new singer within the bar
                    continue
                sung.setdefault(cur[L], []).append((gi, _sung(bar)))
            for name, lines in sung.items():
                if any(notes != lines[0][1] for _, notes in lines):
                    staves.setdefault(name, set()).update(gi for gi, _ in lines)
        out.update({(id(p), name, gi): k for name, gis in staves.items()
                    for k, gi in enumerate(sorted(gis, key=lambda gi: ((gi, name) not in printed, gi)), 1)})
    return out


def build_vocal_parts(plans: list[SysPlan], D: int, stats: Stats, male: re.Pattern | None = None,
                      groups: dict | None = None, singer_at: dict | None = None) -> tuple[list[OutPart], OutPart, list]:
    """Vocal score -> (one part per singer label, the piano, times).

    The singer of a vocal staff is the last label printed on it ("DMITRY:"), carried
    over to the staff at the same position in the next systems; a label inside a bar
    splits the bar there. Before the first label a staff is "Voice <n>". Dialogue and
    stage directions go to the top voice part. Parts whose name matches `male` are
    written in treble-8vb clef. `groups`: see _singers_of. `singer_at` (song meta, {bar: {staff: label}}, both counted
    from 1, the staff from the top of its system): who sings there from that bar on, in place of the printed labels of
    that bar; in that system the staff is no cue staff, however small.
    """
    total = sum(p.n for p in plans)
    times: list = []
    for p in plans:
        times += p.times
    _match_staves(plans)
    named: set[tuple[int, int]] = set()
    todo = {(int(b), int(s)): str(label).upper() for b, staves in (singer_at or {}).items() for s, label in staves.items()}
    pos = 0
    for p in plans:
        for (b, s), label in list(todo.items()):
            if 0 <= b - 1 - pos < p.n and s - 1 in p.chosen and s - 1 != p.system.piano_group:
                p.singers[s - 1, b - 1 - pos] = [(0, label)]
                named.add((id(p), s - 1))
                del todo[b, s]
        pos += p.n
    if todo:
        stats.notes.append(f"vocal: singer_at names no singer's staff at bar / staff {sorted(todo)}")
    canon = _canonical_singers(plans)
    known = {c for c in canon.values() if len(_DUET.split(c)) == 1}
    piano = OutPart("Piano", 2, [None] * total)
    # before its first label a staff sings for the singer of that first label (Anastasia 3: the
    # unlabelled choir staves of bars 39-65 are ALL WOMEN / ALL MEN later)
    first: dict[int, str] = {}
    for p in plans:
        for (gi, i), labels in sorted(p.singers.items(), key=lambda t: t[0][1]):
            if labels and gi in p.chosen and gi != p.system.piano_group and gi not in p.system.cue_groups:
                name = min(labels, key=lambda t: t[0])[1]
                first.setdefault(p.system.logical[gi], canon.get(name, name))
    voices: dict[tuple[str, int], OutPart] = {}
    lines = _lines_per_singer(plans, canon)
    split: set[str] = set()     # choir labels seen on a treble-8 staff
    cur: dict[int, str] = {}
    texts: dict[int, list[tuple[int, etree._Element]]] = {}      # bar -> (onset, direction) for the top voice
    clashes = cues = 0
    pos = 0
    for p in plans:
        split |= {canon.get(name, name) for (gi, _), labels in p.singers.items() for _, name in labels
                  if gi != p.system.piano_group and any(bar.low for bar in p.chosen.get(gi) or ())}
        for i, els in p.voice_text.items():
            g = pos + min(i, p.n - 1) if p.n else pos - 1     # system left empty: previous bar
            if 0 <= g < total:
                texts.setdefault(g, []).extend((0, el) for el in els)
        for gi, g in enumerate(p.system.groups()):
            if gi not in p.chosen:
                continue
            notes = [n for bar in p.chosen[gi] for n in bar.notes()]
            if gi in p.system.cue_groups and (id(p), gi) not in named or gi != p.system.piano_group and (
                    any(n.find("unpitched") is not None for n in notes)
                    or any(n.find("notehead") is not None for n in notes) and not any(n.find("lyric") is not None for n in notes)):
                # a small staff, or drums (Ghost 16; Ghost 19 in a treble clef: crosses without words): nobody sings
                # it, the truths leave it out; tempo and letters stay
                cues += sum(not bar.rest_only for bar in p.chosen[gi])
                for i, bar in enumerate(p.chosen[gi]):
                    texts.setdefault(pos + i, []).extend(
                        (on, el) for on, el in B.onsets(bar) if el.tag == "direction" and (
                            el.get("system-text") or el.find("direction-type/rehearsal") is not None
                            or el.find("direction-type/metronome") is not None))
                continue
            if gi == p.system.piano_group:
                for i, bar in enumerate(p.chosen[gi]):
                    piano.bars[pos + i] = bar
                continue
            L = p.system.logical[gi]
            for i, bar in enumerate(p.chosen[gi]):
                length = B.bar_length(p.times[i], D) or 10 ** 9
                segs: list[tuple[int, str | None]] = [(0, cur.get(L))]
                for on, name in sorted(p.singers.get((gi, i), [])):
                    name = canon.get(name, name)
                    on = min(on, length)
                    if segs[-1][0] == on:
                        segs[-1] = (on, name)
                    elif segs[-1][1] != name:
                        segs.append((on, name))
                cur[L] = segs[-1][1] if segs[-1][1] else cur.get(L)
                for k, (start, name) in enumerate(segs):
                    end = segs[k + 1][0] if k + 1 < len(segs) else None
                    if start >= length or end == start:
                        continue
                    piece = bar if (start == 0 and end is None) else B.keep_span(bar, start, end)
                    if name is None:
                        if piece.rest_only:
                            continue
                        name = first.get(L, f"Voice {L}")
                    # a duet label ("DOWAGER+ANASTASIA") puts the line into each singer's part; of two staves with
                    # different notes under one group label ("ALL:" = Women, Men) each singer gets one. A label that names
                    # its singers stands for its own staff; the one below is somebody else's (Ghost 9): one part more
                    singers, line = _singers_of(name, known, groups), lines.get((id(p), name, gi), 0)
                    choir = sorted(s.upper() for s in singers) == ["MEN", "WOMEN"] and not _DUET.search(name)
                    if choir and name in split:     # printed on a treble and a treble-8 staff: the clef says who sings
                        singers, line = [s for s in singers if (s.upper() == "MEN") == piece.low], 1    # (Ghost 3, 6, 16)
                    elif line and len(singers) > 1 and not _DUET.search(name):
                        singers, line = [singers[min(line, len(singers)) - 1]], 1
                    elif line > 1:
                        singers = singers[:1]
                    for k, single in enumerate(singers):
                        for nth in count(line or 1):
                            part = voices.setdefault((single, nth), OutPart(
                                T.singer_name(single) + (f" {nth}" if nth > 1 else ""), 1, [None] * total))
                            old = part.bars[pos + i]
                            if old is None or old.rest_only:
                                part.bars[pos + i] = piece if k == 0 else copy.deepcopy(piece)
                            elif not piece.rest_only and _sung(piece) != _sung(old):
                                if whole := _joined(old, piece, D):
                                    part.bars[pos + i] = whole
                                    break
                                clashes += 1    # another line of the same singer: it goes to the next free part
                                continue
                            break
        pos += p.n
    # a staff nobody is named on and that has no words is an orchestra cue printed full size (Ghost 4, 11, 12, 18)
    stray = [key for key, part in voices.items() if re.fullmatch(r"Voice \d+", key[0])
             and sum(n.find("lyric") is not None for bar in part.bars if bar for n in bar.notes()) <= 1]
    if len(stray) < len(voices):
        for key in stray:
            stats.notes.append(f"vocal: {voices.pop(key).name} left out (no singer, no lyrics)")
    order = list(dict.fromkeys(single for single, _ in voices))
    parts = [voices[key] for key in sorted(voices, key=lambda q: (order.index(q[0]), q[1]))] or [OutPart("Voice", 1, [None] * total)]
    for part in parts:
        for bar in part.bars:
            if bar is not None:
                B.dedupe_unison(bar)
        _octave_treble(part, all_bars=bool(male and male.search(part.name)))
    for g, els in texts.items():
        top = parts[0]
        if top.bars[g] is None:
            top.bars[g] = B.rest_bar(1, B.bar_length(times[g], D), D)
        for on, el in els:
            B.add_direction(top.bars[g], el, on, None)
    if cues:
        stats.notes.append(f"vocal: {cues} bar(s) of the small orchestra cue staff left out")
    if clashes:
        stats.notes.append(f"vocal: {clashes} bar(s) of a second line of the same singer in a part of its own")
    return parts, piano, times


def share_system_text(groups: list[list[OutPart]], times: list, D: int) -> None:
    """System-wide text and tempo onto the top part of every output score (vocal score:
    the voices and the piano file each get a copy)."""
    for g in range(len(times)):
        found = []
        for parts in groups:
            for p in parts:
                bar = p.bars[g]
                if bar is None:
                    continue
                for el in [e for e in bar.items if e.get("system-text") or
                           (e.tag == "direction" and e.find("direction-type/metronome") is not None)]:
                    bar.items.remove(el)
                    for st in el.findall("staff"):
                        el.remove(st)
                    el.set("system-text", "yes")
                    found.append(el)
        if not found:
            continue
        for parts in groups:
            if not parts:
                continue
            top = parts[0]
            if top.bars[g] is None:
                top.bars[g] = B.rest_bar(top.staves, B.bar_length(times[g], D), D)
            for el in reversed(found):
                top.bars[g].items.insert(0, copy.deepcopy(el))


def limit_wedges(parts: list[OutPart], max_bars: int, stats: Stats) -> None:
    """Drop hairpins that span more than max_bars bars (a misread pairing: Audiveris
    joins a start with a far-away stop) and starts/stops without a partner."""
    for p in parts:
        open_: dict[tuple[str, str], tuple[int, etree._Element, etree._Element]] = {}
        bad: list[tuple[int, etree._Element, etree._Element]] = []
        for g, bar in enumerate(p.bars):
            if bar is None:
                continue
            for el in bar.items:
                if el.tag != "direction":
                    continue
                for w in el.findall("direction-type/wedge"):
                    key = (w.get("number", "1"), el.findtext("staff", "1"))
                    if w.get("type") in ("crescendo", "diminuendo"):
                        if key in open_:
                            bad.append(open_.pop(key))
                        open_[key] = (g, el, w)
                    elif w.get("type") == "stop":
                        start = open_.pop(key, None)
                        if start is None:
                            bad.append((g, el, w))
                        elif g - start[0] > max_bars:
                            bad += [start, (g, el, w)]
        bad += open_.values()
        for g, el, w in bad:
            dt = w.getparent()
            dt.remove(w)
            if not len(dt):
                el.remove(dt)
            if el.find("direction-type") is None and el in p.bars[g].items:
                p.bars[g].items.remove(el)
            stats.wedges_dropped += w.get("type") != "stop"


# ----------------------------------------------------------------------------- output

def _attr_clef(a, staff: int, clef: B.Clef, staves: int) -> None:
    c = etree.SubElement(a, "clef")
    if staves > 1:
        c.set("number", str(staff))
    etree.SubElement(c, "sign").text = clef[0]
    if clef[1]:
        etree.SubElement(c, "line").text = clef[1]
    if clef[2]:
        etree.SubElement(c, "clef-octave-change").text = clef[2]


def written_key(concert: int, chromatic: int) -> int:
    """Key signature of a part whose written pitch is `chromatic` semitones above sounding."""
    shift = (-chromatic * 7) % 12
    f = concert + (shift - 12 if shift > 6 else shift)
    # a transposed part is never printed with 7 accidentals: 5 of the other kind (B major: clarinet in D flat)
    most = 6 if shift else 7
    return f - 12 if f > most else f + 12 if f < -most else f


def write_score(parts: list[OutPart], times: list, credits: list[T.Line], D: int,
                beam: bool = True, stats: Stats | None = None,
                song_key: list[str | None] | None = None, double_end: bool = False) -> etree._Element:
    """song_key: the concert key (fifths) of every bar from the song's `key` row, written into
    every pitched part in its own transposition."""
    root = etree.Element("score-partwise", version="4.0")
    ident = etree.SubElement(root, "identification")
    etree.SubElement(etree.SubElement(ident, "encoding"), "software").text = "omrbench pipeline"
    for ln in sorted(credits, key=lambda l: (l.page, l.top, l.x)):
        cr = etree.SubElement(root, "credit", page=str(ln.page))
        etree.SubElement(cr, "credit-words").text = ln.text
    pl = etree.SubElement(root, "part-list")
    for k, p in enumerate(parts, start=1):
        sp = etree.SubElement(pl, "score-part", id=f"P{k}")
        etree.SubElement(sp, "part-name").text = p.name
    for p in parts:
        p.bars = [b if b is not None else B.rest_bar(p.staves, B.bar_length(times[g] if g < len(times)
                  else None, D), D) for g, b in enumerate(p.bars)]
    # parts not printed in a system still follow its key changes
    for g in range(len(times)):
        keys = [p.bars[g].key for p in parts if p.bars[g].source != "rest" and p.bars[g].key is not None]
        if keys:
            for p in parts:
                if p.bars[g].source == "rest" and p.bars[g].key is None:
                    p.bars[g].key = Counter(keys).most_common(1)[0][0]
    # system-wide text and tempo belong to the top part (as in a full score)
    for p in parts[1:]:
        for g, bar in enumerate(p.bars):
            for el in [e for e in bar.items if e.get("system-text") or
                       (e.tag == "direction" and e.find("direction-type/metronome") is not None)]:
                bar.items.remove(el)
                for st in el.findall("staff"):
                    el.remove(st)
                parts[0].bars[g].items.insert(0, el)
    for p in parts:
        retyped, dropped = B.fix_graces(p.bars)
        B.single_tremolos(p.bars)
        B.apply_sim(p.bars)
        for bar in p.bars:
            B.drop_words(bar)
        if stats is not None:
            stats.graces_retyped += retyped
            stats.graces_dropped += dropped
        for g, bar in enumerate(p.bars):
            n = B.dedupe_chord_marks(bar)
            if stats is not None:
                stats.chord_marks_deduped += n
            if beam:
                n = B.auto_beam(bar, times[g] if g < len(times) else None, D)
                if stats is not None:
                    stats.beamed += n
            for el in bar.items:
                if "system-text" in el.attrib:
                    del el.attrib["system-text"]
                    # one copy per output file (vocal score); a merge keeps the first
                    el.set("system", "only-top")
                if el.tag == "direction" and p.staves > 1 and el.find("staff") is None:
                    etree.SubElement(el, "staff").text = "1"
    for k, p in enumerate(parts, start=1):
        part = etree.SubElement(root, "part", id=f"P{k}")
        state_key, state_time, state_clefs = None, None, {}
        state_tr = (0, 0, 0)
        first_clefs = next((b.clefs for b in p.bars if b is not None and b.clefs), {})
        perc = bool(first_clefs) and all(c and c[0] == "percussion" for c in first_clefs.values())
        for g, bar in enumerate(p.bars):
            t = times[g] if g < len(times) else None
            length = B.bar_length(t, D)
            if bar is None:
                bar = B.rest_bar(p.staves, length, D)
            m = etree.SubElement(part, "measure", number=str(g + 1))
            a = etree.Element("attributes")
            if g == 0:
                etree.SubElement(a, "divisions").text = str(D)
            key = bar.key if bar.key is not None else (state_key if g else "0")
            if song_key and g < len(song_key) and song_key[g] is not None and not perc:
                tr = parse_transpose(p.changes[g].get("transpose")) if g in p.changes else state_tr
                key = str(written_key(int(song_key[g]), tr[1]))
            if key is not None and key != state_key:
                etree.SubElement(etree.SubElement(a, "key"), "fifths").text = key
                state_key = key
            if t and t != state_time:
                tm = etree.SubElement(a, "time")
                etree.SubElement(tm, "beats").text = t[0]
                etree.SubElement(tm, "beat-type").text = t[1]
                state_time = t
            if g == 0 and p.staves > 1:
                etree.SubElement(a, "staves").text = str(p.staves)
            clefs = bar.clefs or (first_clefs if g == 0 else {})
            if g == 0 and not clefs:
                clefs = {s: ("G", "2", "") for s in range(1, p.staves + 1)}
            for s in range(1, p.staves + 1):
                c = clefs.get(s)
                if c and c != state_clefs.get(s):
                    _attr_clef(a, s, c, p.staves)
                    state_clefs[s] = c
            if g in p.changes:
                tr = parse_transpose(p.changes[g].get("transpose"))
                if tr != state_tr:
                    t_el = etree.SubElement(a, "transpose")
                    etree.SubElement(t_el, "diatonic").text = str(tr[0])
                    etree.SubElement(t_el, "chromatic").text = str(tr[1])
                    if tr[2]:
                        etree.SubElement(t_el, "octave-change").text = str(tr[2])
                    state_tr = tr
            if len(a):
                m.append(a)
            if length:
                B.fit_measure_rests(bar, length)
                if 0 < g < len(times) - 1:         # first / last bar: a pickup and its complement stay short
                    B.pad_short_bar(bar, length)
                B.rewind_voices(bar, length)
                while B.cut_long_bar(bar, length):     # each voice segment that ends past the bar
                    pass
                if B.settle_voices(bar, length, D):
                    B.settle_voices(bar, length, D)        # a cut note can leave another tuplet incomplete
                    if beam:
                        B.auto_beam(bar, t, D)
                    if stats is not None:
                        stats.notes.append(f"{p.name}: bar {g + 1} laid out again (voices overlapped or did not fit)")
            B.attach_wedges(bar)
            if bar.source == "crop" and bar.read_key is not None and key is not None and not perc \
                    and bar.read_key != key and abs(int(bar.read_key) - int(key)) < 7:
                # (7 or more apart = an enharmonic spelling of the key, e.g. Db vs C#: not a misread)
                n = B.respell_key(bar, int(bar.read_key), int(key))
                if stats is not None:
                    stats.keys_respelled += bool(n)
            for el in bar.items:
                if p.staves == 1:
                    for st in el.findall("staff"):
                        el.remove(st)
                if el.tag == "attributes":
                    for c in el.findall("clef"):
                        state_clefs[int(c.get("number", "1"))] = B._clef(c)
                m.append(el)
            if "repeat-start" in bar.barlines:
                bl = etree.Element("barline", location="left")
                etree.SubElement(bl, "bar-style").text = "heavy-light"
                etree.SubElement(bl, "repeat", direction="forward")
                m.insert(0, bl)
            if "repeat-end" in bar.barlines:
                bl = etree.SubElement(m, "barline", location="right")
                etree.SubElement(bl, "bar-style").text = "light-heavy"
                etree.SubElement(bl, "repeat", direction="backward")
            elif g == len(p.bars) - 1:
                # the end of the song as printed (MuseScore adds none on import)
                bl = etree.SubElement(m, "barline", location="right")
                etree.SubElement(bl, "bar-style").text = "light-light" if double_end else "light-heavy"
            elif "double" in bar.barlines:
                bl = etree.SubElement(m, "barline", location="right")
                etree.SubElement(bl, "bar-style").text = "light-light"
        line = one_line_position(p.changes)
        if line:
            for u in part.iter("unpitched"):
                for tag, v in (("display-step", line[0]), ("display-octave", line[1:])):
                    (u.find(tag) if u.find(tag) is not None else etree.SubElement(u, tag)).text = v
    n = slurs_to_ties(root)      # a curve between two equal pitches is a tie
    k = tie_held_chords(root)
    slash_flams(root)
    join_sextuplets(root)
    close_ties(root)             # a tie start whose stop the reader lost (system breaks, vector curves)
    slash_style(root)            # strummed slashes are silent in MuseScore, the chord symbols play
    play_techniques(root)        # pizz. / arco / gedämpft / offen play back in MuseScore
    drop_duplicate_curves(root)  # the same slur / tie twice (merged readers)
    drop_long_curves(root)       # a tie over > 2 bars, a slur over > 6 bars (user 2026-11-09)
    if stats is not None:
        stats.slurs_to_ties += n
        stats.chord_ties += k
    return root
