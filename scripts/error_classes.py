"""Why is an action left? A reader looks at the print, without knowing which version is the truth's.

python scripts/error_classes.py ask <show> <song> [...] --run RUN [--reader codex|claude] [--model M] [--effort E] [--tag T]
       [--score FILE.mscz] [--books A,B]   judge this score (a reviewed one) instead of the run's output, only these books
python scripts/error_classes.py table --run RUN [--tag T] [--second T2] [--json out.json]
       [--xlsx out.xlsx]    the "truth" actions as a list to approve, block by block or row by row

`ask` lists every action of `omrbench bench` (a pair: our version, the truth's version of one detail) and asks a reader
with the page images of scripts/review_song.py which of the two is printed, in random order. Every call also holds
control questions whose answer is known: details both versions have (against "nothing") and changed ones. `table` turns
the answers into classes:

  truth       the page shows our version, the truth has another or none
  impossible  the truth has something the page does not show, or the page cannot be read there or leaves both open
  ours        the page shows the truth's version, or neither: our reading is wrong

Actions no page question fits (bars too many, a missing part) are ours. With --second (the tag of another reader's
answers) an action is the truth's fault only if both readers say so; where they differ it is ours. Answers: results/<show>/errors/RUN[-T]/.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import random
import re
import sys
import tempfile
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import review_song as R  # noqa: E402
import review_tool as T  # noqa: E402
from error_report import detailed_notes  # noqa: E402
from omrbench import bench, config, musicxml, project, truth as truth_mod  # noqa: E402
from omrbench.metrics import edits  # noqa: E402
from omrbench.transcribe import SCORES_DIR, output_names  # noqa: E402

SYSTEM = """You check single details of printed sheet music. Use only the attached images and the text of the message.
Do not run commands and do not read or search files.

The images show the systems of one song from a part book, in playing order. The red numbers above each system are not
printed in the book, we added them: the bar number at the start of each bar ("18-19" = a multi-bar rest). The questions
use these red numbers. When a red number stands a little beside its barline, count the bars from the first one.

Each question names a staff, a bar and a place and gives two versions of one detail. Both come from transcriptions of
this page; either can be wrong. Look at that place and decide which version the PAGE SHOWS:
  1 = version 1 is printed        2 = version 2 is printed
  3 = both are printed            0 = neither: the page shows something else
  = = the same mark in both, only its start or end differs, and the page does not settle which is right
  ? = it cannot be read there (blurred, cut off, bar or staff not in the images)
Judge only what is printed at this place for this staff. Do not infer it from the music, from other bars or from other
staves. "none" is right when the page shows nothing of that kind there.

Beats are quarter notes counted from the bar start: beat 0 = the first beat, 1.5 = the second half of the second quarter.
Notes are named as written on the page (C4 = middle C); under an 8va line they are named one octave higher than drawn.
A hairpin or slur is given with its end; when one starts or ends up to a note away from the version, the version is right.
"tie" = the note is tied to the next one. "sim." does not count as printed marks.
Playing words are given in German: "gedämpft" = printed Mute / muted / con sord., "offen" = Open / senza sord. / unmuted,
"gedämpft" with a kind = Harmon, cup or straight mute. Any of these printed there makes the word right.

Answer with one line per question and nothing else: <question number> <answer>. After 0 add in a few words what is printed.
Add the letter c after the answer when the detail belongs to a cue: small notes, or notes under another instrument's name
that this player only reads along. "Solo" is no cue. Example:
12 1
13 2 c
14 0 mf instead
Answer every question. End with the line
covered | <number of questions>
"""
NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
LENGTH = {Fraction(4): "whole", Fraction(2): "half", Fraction(1): "quarter", Fraction(1, 2): "eighth",
          Fraction(1, 4): "16th", Fraction(1, 8): "32nd"}
ONLY_SCORE = {"bars", "octave", "shift", "part", "instrument", "barlen", "instruments"}     # nothing on the page to ask for
NOTES_PER_BAR = 4                 # more wrong notes in one bar and staff: one question for the whole bar


def number(x) -> str:
    return f"{float(Fraction(x)):.4g}"


def length(q) -> str:
    q = Fraction(q)
    for k, v in LENGTH.items():
        if q in (k, k * 3 / 2, k * 7 / 4):
            return ("dotted " if q == k * 3 / 2 else "double-dotted " if q == k * 7 / 4 else "") + v
        if q == k * 2 / 3:
            return "triplet " + v
    return f"{number(q)} quarters long"


def pitch_name(midi, transposed: int, note: dict | None) -> str:
    """A note as written on the page; `transposed`: semitones its sound lies above the written note; `note`: how the score spells it."""
    if midi is None:
        return "slash"
    if isinstance(midi, str):
        return "hit at staff position " + midi.split(":", 1)[-1]
    m = midi - transposed
    if note and note.get("written") == m:
        return note["step"] + {1: "#", -1: "b", 2: "##", -2: "bb"}.get(note["alter"], "") + str(note["oct"])
    return f"{NAMES[m % 12]}{m // 12 - 1}"


def token_text(cat: str, tok, bar: int) -> str:
    """One mark in words; `bar`: our number of the bar it starts in."""
    tok = str(tok)
    if cat in ("slurs", "hairpins"):
        kind, _, end = tok.partition(">")
        a, _, z = end.partition(":")
        till = f" to bar {bar + int(a)} beat {number(Fraction(z))}" if z else " (end not known)"
        return ("slur" if cat == "slurs" else kind) + till
    if cat == "tremolos":
        return f"tremolo, {tok.split(':')[-1]} strokes"
    if cat == "grace":
        return "grace note" + (" with a stroke" if tok.endswith("/") else "")
    if cat == "lyrics":
        return f"syllable \"{tok.split(':', 1)[-1]}\""
    names = {"strong-accent": "marcato (^)", "bar:light-light": "double barline", "bar:light-heavy": "final barline",
             "repeat:forward": "repeat start", "repeat:backward": "repeat end", "ped": "pedal mark"}
    if tok in names:
        return names[tok]
    if cat == "keys":
        n = int(tok.split(":")[-1])
        return f"key signature with {abs(n)} {'sharp' if n > 0 else 'flat' if n else 'sharp or flat'}{'' if abs(n) == 1 else 's'}"
    return {"words": f"text \"{tok}\"", "chords": f"chord symbol {tok}", "systemtext": f"text \"{tok}\"",
            "playtech": f"playing instruction \"{tok}\"", "dynamics": f"dynamic {tok}"}.get(cat, tok.split(">")[0])


def bar_actions(p: edits.Bar, t: edits.Bar) -> list[tuple]:
    """The actions of one matched bar as (category, our item | None, the truth's item | None); as many as edits counts."""
    out = []
    slash = {(st, o) for st, o, pitch, _ in t[0] if pitch is None}
    P, folded = p[0], Counter()
    for (st, o, pitch, d), c in P.items():
        folded[(st, o, None if (st, o) in slash else pitch, d)] = 1 if (st, o) in slash else c
    n, P, tt = edits._chord_retypes(folded, t[0])
    if n:                                                        # one wrong length per chord
        a, b = folded - P, t[0] - tt
        out += [("notes", next(k for k in a if k[:2] == at), next(k for k in b if k[:2] == at)) for at in sorted({k[:2] for k in b})]
    a, b = list((P - tt).elements()), list((tt - P).elements())
    out += pairs("notes", a, b, [lambda x, y: x[:3] == y[:3], lambda x, y: (*x[:2], x[3]) == (*y[:2], y[3]),
                                 lambda x, y: x[:2] == y[:2], lambda x, y: x[1:] == y[1:], lambda x, y: True])
    a, b = list((p[1] - t[1]).elements()), list((t[1] - p[1]).elements())
    for cat in sorted({k[0] for k in a + b}):
        x, y = [k for k in a if k[0] == cat], [k for k in b if k[0] == cat]
        if cat == "barlen":
            out += [(cat, k, m) for k, m in zip(x, y)]
            continue
        out += pairs(cat, x, y, [lambda x, y: x[1:3] == y[1:3], lambda x, y: (x[1], x[3]) == (y[1], y[3]), lambda x, y: True])
    return out


def pairs(cat, ours, theirs, rules):
    out, ours, theirs = [], list(ours), list(theirs)
    for same in rules:
        for y in list(theirs):
            if (x := next((x for x in ours if same(x, y)), None)) is not None:
                ours.remove(x)
                theirs.remove(y)
                out.append((cat, x, y))
    return out + [(cat, x, None) for x in ours] + [(cat, None, y) for y in theirs]


def with_written(part) -> dict:
    """{(bar, staff, onset, sounding pitch, length): note} with the written MIDI pitch, and the bars' transpositions."""
    notes = {}
    for n in detailed_notes(part):
        if isinstance(n["midi"], int):
            n["written"] = 12 * (n["oct"] + 1) + {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[n["step"]] + n["alter"]
        notes[n["bar"], n["staff"], n["onset"], n["midi"], n["dur"]] = n
    return notes


def part_actions(pred_parts, tpart, sys_words=frozenset(), same_bars=False) -> tuple[list[dict], list[dict]]:
    """(actions, details both versions have) of one truth part. `same_bars`: two versions of one score, bar by bar."""
    pred, true = edits.part_bars(pred_parts, sys_words), edits.part_bars([tpart])
    ours, theirs = {}, with_written(tpart)
    for q in pred_parts:
        ours.update(with_written(q))
    acts, same = [], []

    def add(cat, i, j, x=None, y=None, **more):
        acts.append({"cat": cat, "bar": None if i is None else i + 1, "truth_bar": None if j is None else j + 1,
                     "ours": x, "truth": y, **more})
    if not any(n or i for n, i in pred):
        add("part", None, None)
        for j, t in enumerate(true):
            for cat, x, y in bar_actions(edits._EMPTY, t):
                add(cat, None, j, x, y, whole="part")
        return acts, same
    cost, path = edits._align(pred, true) if not same_bars else (0, [(i, i) for i in range(len(true))])
    s = 0 if same_bars else edits._best_shift(pred, true)
    if s:
        sp = edits._shifted(pred, s)
        c2, p2 = edits._align(sp, true)
        if c2 + 1 < cost:
            path, pred = p2, sp
            add("shift", None, None)
    sections, pred = edits._octave_regions(pred, true, path) if not same_bars else (0, pred)
    for _ in range(sections):
        add("octave", None, None)
    transposed = next((k[3] - n["written"] for k, n in (ours or theirs).items() if "written" in n), 0)
    for i, j in path:
        if j is None:
            add("bars", i, None)
        elif i is None:
            add("bars", None, j)
            for cat, x, y in bar_actions(edits._EMPTY, true[j]):
                add(cat, None, j, x, y, whole="bar")
        else:
            own = {k[1:]: n for k, n in ours.items() if k[0] == i}
            their = {k[1:]: n for k, n in theirs.items() if k[0] == j}
            transposed = next((k[2] - n["written"] for k, n in own.items() if "written" in n), transposed)
            for cat, x, y in bar_actions(pred[i], true[j]):
                more = {}
                if cat == "notes":
                    more = {"name_ours": x and pitch_name(x[2], transposed, own.get(x)),
                            "name_truth": y and pitch_name(y[2], transposed, their.get(y))}
                add(cat, i, j, x, y, **more)
            for k in pred[i][1] & true[j][1]:
                if k[0] in ("articulations", "dynamics", "fermatas", "ties", "slurs", "hairpins", "words", "tremolos"):
                    same.append({"cat": k[0], "bar": i + 1, "ours": k, "truth": None})
            for k in pred[i][0] & true[j][0]:
                if isinstance(k[2], int):
                    same.append({"cat": "notes", "bar": i + 1, "ours": k, "truth": k, "name_ours": pitch_name(k[2], transposed, own.get(k)),
                                 "name_truth": ""})
    if (want := edits.sound_id(tpart)) and edits.sound_id(pred_parts[0]) != want:
        add("instrument", None, None)
    return acts, same


def score_parts(proj, song, results, score) -> dict[str, list[tuple]]:
    """{book: [(name in the workbook's sense, part element)]} of a combined score, like scripts/review_score.py."""
    from review_score import export
    with tempfile.TemporaryDirectory(dir=Path(score).resolve().parent) as t:
        with contextlib.redirect_stdout(io.StringIO()):
            T.extract(score, t)
        books = R.plan(proj, song, results, Path(t) / "combined.mscx")
        parts = export(score, t).findall("part")
    order = sorted((s.ids[0], b.part.name, s.label) for b in books for s in b.staves)
    out = defaultdict(list)
    for (_, book, label), p in zip(order, parts, strict=True):
        out[book].append((label, p))
    return out


def song_actions(cfg, show, sid, run, score=None) -> tuple[list[dict], list[dict]]:
    """Every action of a song in the run (or in `score`), each with book, truth part and output staves; and the shared details."""
    proj = project.load(project.find(Path(cfg["data_dir"]), show))
    song, results = proj.songs[sid], Path(cfg["results_dir"])
    troot = truth_mod.load(song.truth_files, results / "cache", cfg.get("musescore_cli"))
    tparts = {bench._norm(n): (n, p) for n, p in truth_mod.parts(troot)}
    for n in {bench._norm(n) for p in song.parts for n in p.plain} & tparts.keys():
        musicxml.strip_marks(tparts[n][1])
    words, unfinished = edits.system_words(troot), {bench._norm(n) for n in song.unfinished}
    acts, same, roots = [], [], []
    reviewed = score_parts(proj, song, results, score) if score else None
    for part in song.parts:
        files = [results / show / "runs" / run / sid / n for n in output_names(part.name, part.meta)]
        oroots = [musicxml.load(f) for f in files if f.exists()] if part.truth else []
        roots += oroots
        named = bench._unique([(n, p, None) for n, p in reviewed.get(part.name, [])] if reviewed is not None else
                              [(n, p, r) for r in oroots for n, p in truth_mod.parts(r)])
        outputs = [(n, p) for n, p, _ in named]
        for tname, onames in (bench.resolve(part, outputs)[0] if part.truth else {}).items():
            if bench._norm(tname) in unfinished or bench._norm(tname) not in tparts:
                continue
            tn, tpart = tparts[bench._norm(tname)]
            parts = [dict(outputs)[o] for o in onames]
            a, b = part_actions(parts, tpart, words)
            want = edits.penalty(parts, tpart, words)["penalty"]
            if len(a) != want:
                print(f"{show} {sid} {tn}: {len(a)} actions listed, the bench counts {want}")
            staves = len(musicxml.part_staves(tpart))
            for x in (*a, *b):
                x.update(show=show, song=sid, book=part.name, part=tn, staves=staves)
            acts += a
            same += b
    t_st = musicxml.extract_staves(troot)
    t = edits._system_items(t_st)
    p = edits._system_items([s for r in roots for s in musicxml.extract_staves(r)], cluster=2,
                            words=frozenset(x for s in t_st for _, _, x in s.events["systemtext"]), truth=t)
    for cat in edits.SYSTEM_CATS:
        for c, x, y in pairs(cat, [k for k in p - t if k[0] == cat], [k for k in t - p if k[0] == cat],
                             [lambda x, y: x[1] == y[1], lambda x, y: x[2] == y[2], lambda x, y: True]):
            bar = (x or y)[1] + 1
            conv = lambda k: k and (k[0], 1, 0, k[2])  # noqa: E731
            acts.append({"cat": c, "bar": bar, "truth_bar": bar, "ours": conv(x), "truth": conv(y), "show": show, "song": sid,
                         "book": None, "part": "(system)", "staves": 1})
    return acts, same


def side(a: dict, who: str) -> str:
    """The version `who` ("ours" / "truth") of an action in words."""
    k = a[who]
    if k is None:
        other = a["truth" if who == "ours" else "ours"]
        if a["cat"] == "notes":
            return f"no such note at beat {number(other[1])}"
        return "none"
    note, other = a["cat"] == "notes", a["truth" if who == "ours" else "ours"]
    staff = "" if not other or k[not note] == other[not note] else f" in the {'upper' if k[not note] == 1 else 'lower'} staff"
    if note:
        return f"{a[f'name_{who}']}, {length(k[3])}, at beat {number(k[1])}{staff}"
    return f"{token_text(a['cat'], k[3], a['bar'])} at beat {number(k[2])}{staff}"


def question(a: dict) -> tuple[str, str]:
    return side(a, "ours"), side(a, "truth")


def place(a: dict) -> str:
    k = a["ours"] or a["truth"]
    staff = k[0] if a["cat"] == "notes" else k[1]
    which = f", {'upper' if staff == 1 else 'lower'} staff" if a["staves"] == 2 else ""
    return f"{a['part']}{which}, bar {a['bar']}"


KIND = {"notes": "note", "articulations": "articulation", "grace": "grace note", "words": "text", "playtech": "playing instruction",
        "systemtext": "text (tempo or expression, above the top staff)", "technique": "playing sign (+ closed, o open or harmonic)"}


def controls(same: list[dict], rng: random.Random, n: int) -> list[dict]:
    """Questions with a known answer: a detail both versions have against nothing, a note against its neighbour."""
    by = defaultdict(list)
    for a in same:
        by[a["cat"]].append(a)
    out = []
    for cat in rng.sample(sorted(by), min(n, len(by))):
        a = dict(rng.choice(by[cat]), control="ours")
        if cat == "notes":
            step, octave = a["name_ours"][0], int(re.search(r"-?\d+$", a["name_ours"])[0])
            a["name_truth"] = f"{'CDEFGAB'['CDEFGAB'.index(step) - 1]}{octave - (step == 'C')}"
        out.append(a)
    return out


def make_calls(show, sid, run, cfg, out: Path, score=None, only=None) -> tuple[list, dict]:
    """The page calls of a song with their questions. Returns (jobs, {question id: action})."""
    acts, same = song_actions(cfg, show, sid, run, score)
    if only:
        acts = [a for a in acts if a["book"] in only]
    proj = project.load(project.find(Path(cfg["data_dir"]), show))
    song, results = proj.songs[sid], Path(cfg["results_dir"])
    with tempfile.TemporaryDirectory() as t:
        with contextlib.redirect_stdout(io.StringIO()):
            T.extract(results / show / SCORES_DIR / f"{song.score_name}.mscz", t)
        books = R.plan(proj, song, results, Path(t) / "combined.mscx")
        jobs = R.make_jobs(books, Path(t) / "combined.mscx", out, show, sid, {})
    top = next((b.part.name for b in books if b.part.meta.get("type") == "piano_reduction"), books[0].part.name)
    ids, asked = {}, []
    for n, a in enumerate(acts):
        a["id"] = f"{show}-{sid}-{n}"
        a["book"] = a["book"] or top
    for job in jobs:
        rng = random.Random(job.stem.name)
        here = [a for a in acts if a["book"] == job.book.part.name and a["bar"] in job.bars and not a.get("whole")
                and a["cat"] not in ONLY_SCORE and "asked" not in a]
        blocks = Counter((a["part"], a["bar"], (a["ours"] or a["truth"])[0]) for a in here if a["cat"] == "notes")
        ask, seen = [], {}
        for a in here:
            a["asked"] = True
            key = (a["part"], a["bar"], (a["ours"] or a["truth"])[0])
            if a["cat"] == "notes" and blocks[key] > NOTES_PER_BAR:
                seen.setdefault(key, []).append(a)
            else:
                ask.append(([a], KIND.get(a["cat"], a["cat"].rstrip("s")), *question(a)))
        for group in seen.values():
            text = ["; ".join(dict.fromkeys(side(a, who) for a in group if a[who])) or "none of these notes" for who in ("ours", "truth")]
            ask.append((group, "these notes", *text))
        pool = [a for a in same if a["book"] == job.book.part.name and a["bar"] in job.bars]
        ask += [([c], KIND.get(c["cat"], c["cat"].rstrip("s")), *question(c)) for c in controls(pool, rng, 4)] if ask else []
        if not ask:
            continue
        ask.sort(key=lambda q: (q[0][0]["part"], q[0][0]["bar"], str((q[0][0]["ours"] or q[0][0]["truth"])[0:3])))
        lines, key = [], {}
        for n, (group, kind, x, y) in enumerate(ask, 1):
            flip = rng.random() < 0.5
            lines.append(f"{n}. {place(group[0])}, {kind}: (1) {y if flip else x} | (2) {x if flip else y}")
            key[n] = {"flip": flip, "actions": [a["id"] for a in group if "id" in a], "control": group[0].get("control"),
                      "cat": group[0]["cat"], "text": lines[-1]}
        job.prompt = (f'Book "{job.book.part.name}" of the musical {show.capitalize()}, song {sid}, bars {R.show_bars(job.bars)}.\n'
                      f"Staves: {R.describe(job.book, show)}\n{len(lines)} questions:\n" + "\n".join(lines) + "\n")
        job.stem = out / job.stem.name
        ids[job.stem.name] = key
        asked.append(job)
    (out / "actions.json").write_text(json.dumps(acts, default=str, ensure_ascii=False, indent=0))
    (out / "key.json").write_text(json.dumps(ids, ensure_ascii=False, indent=0))
    return asked, ids


def folder(cfg, show, run, tag, sid) -> Path:
    return Path(cfg["results_dir"]) / show / "errors" / (run + (f"-{tag}" if tag else "")) / sid


def answers(text: str) -> dict[int, tuple[str, bool, str]]:
    """{question: (answer, belongs to a cue, remark)}"""
    out = {}
    for line in text.splitlines():
        if m := re.match(r"\s*(\d+)[.:)]?\s+([0123?=])(\s+c\b)?\s*(.*)", line):
            out[int(m[1])] = m[2], bool(m[3]), m[4].strip()
    return out


def classify(a: dict, answer: str, flip: bool, cue: bool) -> str:
    """truth / impossible / ours, see the module text."""
    if answer in "?=":
        return "impossible"
    if answer in "12":
        printed = "ours" if (answer == "1") != flip else "truth"
    else:
        printed = "both" if answer == "3" else "neither"
    if printed != "ours":
        return "ours"
    if cue and a["ours"] is not None:
        return "ours"                       # printed, but a cue: the house rule leaves it out
    return "truth" if a["ours"] is not None else "impossible"


def agreed(a: str | None, b: str | None) -> str | None:
    """The class of two readers' verdicts: "truth" needs both; a detail one of them could read is no "impossible"."""
    if a is None or b is None or a == b:
        return a or b
    return "impossible" if {a, b} == {"truth", "impossible"} else "ours"


def load_answers(root: Path) -> tuple[list[dict], list[dict]]:
    """(the song's actions with "class" and "why", its control questions with "ok")"""
    acts = {a["id"]: a for a in json.loads((root / "actions.json").read_text())}
    ctl = []
    for a in acts.values():
        a.update({"class": "ours", "why": "not a page question"} if not a.get("asked") else {"class": None, "why": "not answered"})
    for stem, key in json.loads((root / "key.json").read_text()).items():
        f = root / f"{stem}.txt"
        got = answers(f.read_text()) if f.exists() else {}
        for n, q in key.items():
            if int(n) not in got:
                continue
            ans, cue, note = got[int(n)]
            if q["control"]:
                ctl.append({**q, "ok": ans in "12" and ((ans == "1") != q["flip"]), "answer": ans})
            for i in q["actions"]:
                acts[i].update({"class": classify(acts[i], ans, q["flip"], cue), "why": f"{ans}{' cue' if cue else ''} {note}".strip(),
                                "question": q["text"], "call": stem})
    for a in acts.values():
        if a["class"] == "truth" and a["cat"] in ("words", "systemtext") and re.search(r"=|\(j ", str(a["ours"][3])):
            a["class"] = "ours"                 # a tempo mark read as text: something is printed, but not this
    return list(acts.values()), ctl


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["ask", "plan", "table"])
    ap.add_argument("show", nargs="?")
    ap.add_argument("songs", nargs="*")
    ap.add_argument("--run", required=True)
    ap.add_argument("--reader", choices=R.ASK, default="codex")
    ap.add_argument("--model")
    ap.add_argument("--effort")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--tag", default="")
    ap.add_argument("--calls", help="regex: only these calls")
    ap.add_argument("--score", type=Path)
    ap.add_argument("--books", type=lambda x: x.split(","))
    ap.add_argument("--second")
    ap.add_argument("--xlsx", type=Path)
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    cfg = config.load(None)
    if a.what == "table":
        return table(cfg, a.run, a.tag, a.second, a.json, a.xlsx)
    R.SYSTEM = SYSTEM
    model, effort = a.model or R.MODEL[a.reader][0], a.effort or "medium"
    for sid in a.songs:
        out = folder(cfg, a.show, a.run, a.tag, sid)
        out.mkdir(parents=True, exist_ok=True)
        jobs, key = make_calls(a.show, sid, a.run, cfg, out, a.score, a.books)
        n = sum(len(k) for k in key.values())
        print(f"{a.show} {sid}: {len(jobs)} calls, {n} questions", flush=True)
        if a.what == "ask":
            todo = [j for j in jobs if not j.answered() and (not a.calls or re.search(a.calls, j.stem.name))]
            if failed := R.ask_all(todo, a.reader, model, effort, a.jobs):
                print(f"  {len(failed)} calls without an answer: run the same command again")
    return 0


def table(cfg, run, tag, second, dest, xlsx=None) -> int:
    by, ctl, everything = defaultdict(Counter), defaultdict(Counter), []
    for show in ("anastasia", "ghost"):
        root = folder(cfg, show, run, tag, "x").parent
        for d in sorted(root.glob("*/key.json")) if root.exists() else []:
            acts, c = load_answers(d.parent)
            other = folder(cfg, show, run, second, d.parent.name) if second else None
            if other and (other / "key.json").exists():
                more, c2 = load_answers(other)
                c += c2
                for x, y in zip(acts, more, strict=True):
                    x["readers"] = [x["class"], y["class"]]
                    x["class"], x["why_second"] = agreed(x["class"], y["class"]), y["why"]
            everything += acts
            for x in acts:
                by[x["cat"]][x["show"], x["class"]] += 1
            for x in c:
                ctl[x["cat"]][x["ok"]] += 1
    total = Counter()
    for cat, c in sorted(by.items(), key=lambda t: -sum(t[1].values())):
        total.update(c)
        print(line(sum(c.values()), cat, c))
    print(line(sum(total.values()), "all", total))
    print("control questions right: " + ", ".join(f"{k} {c[True]}/{sum(c.values())}" for k, c in sorted(ctl.items()))
          + f"; all {sum(c[True] for c in ctl.values())}/{sum(sum(c.values()) for c in ctl.values())}")
    if dest:
        Path(dest).write_text(json.dumps(everything, ensure_ascii=False, indent=0))
    if xlsx:
        approval_list(cfg, [x for x in everything if x["class"] == "truth"], xlsx)
    return 0


# What the list suggests per block: marks can be added as printed; the rest is the user's choice
LOOK = {"notes": "please look: the truth may be a deliberate correction of the print",
        "clefs": "leave: a different way to write the same", "keys": "please look",
        "chords": "your choice: does the piano staff keep its chord symbols?",
        "systemtext": "your choice: tempo words"}
LABEL = re.compile(r"solo|tutti|\bto \w+$|clarinet|unis|div\b|div\.|str\. ens|loco|h\.h\.|w/|violin", re.I)


def suggestion(a: dict) -> str:
    if a["cat"] == "words" and LABEL.search(str((a["ours"] or a["truth"])[3])):
        return "your choice: labels (Solo, to Flute, div., patch names): print them or leave them out?"
    if a["cat"] in ("hairpins", "slurs", "dynamics") and a["ours"] and a["truth"]:
        return "fix: other place or end"
    return LOOK.get(a["cat"], "fix as printed" if a["truth"] else "add as printed")


def approval_list(cfg, acts: list[dict], dest: Path) -> None:
    """The sheets "Blocks" (song, part, kind: one decision each) and "Rows" (every action; a decision there wins)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    pages, labels, titles = {}, {}, {}
    for show, sid in dict.fromkeys((a["show"], a["song"]) for a in acts):
        proj = project.load(project.find(Path(cfg["data_dir"]), show))
        song, results = proj.songs[sid], Path(cfg["results_dir"])
        labels[show, sid] = project.bar_labels(project.read_workbook(proj.workbook)[sid]["settings"], 999)
        titles[show, sid] = song.title
        with tempfile.TemporaryDirectory() as t:
            with contextlib.redirect_stdout(io.StringIO()):
                T.extract(results / show / SCORES_DIR / f"{song.score_name}.mscz", t)
            for b in R.plan(proj, song, results, Path(t) / "combined.mscx"):
                sheets = [p + 1 for p in R.parse_pages(b.part.meta["pages"], 10 ** 4)]
                pages.update({(show, sid, b.part.name, x["bar"]): sheets[x["sheet"] - 1] for x in b.index})
    rows = []
    for a in sorted(acts, key=lambda a: (a["show"], [int(x) if x.isdigit() else x for x in re.findall(r"\d+|\D+", a["song"])],
                                         a["part"], a["cat"], a["bar"])):
        k = a["ours"]
        beat = Fraction(k[1] if a["cat"] == "notes" else k[2]) + 1
        text = [re.sub(r" at beat [\d.]+", "", side(a, w)) for w in ("ours", "truth")]
        moved = (t := a["truth"]) and (Fraction(t[1] if a["cat"] == "notes" else t[2]) + 1)
        staff = (k[0] if a["cat"] == "notes" else k[1]) if a["staves"] > 1 else ""
        rows.append((a["show"].capitalize(), a["song"], a["part"], staff, a["cat"], labels[a["show"], a["song"]][a["bar"] - 1], a["bar"], float(beat), text[0],
                     text[1] + (f" (at {number(moved)})" if moved and moved != beat else ""), a["book"],
                     pages.get((a["show"], a["song"], a["book"], a["bar"]), ""), suggestion(a), "", a["id"]))
    wb = Workbook()
    ws, blocks = wb.active, Counter((r[0], r[1], r[2], r[4], r[12]) for r in rows)
    ws.title = "Blocks"
    ws.append(["Show", "Song", "Part", "Kind", "Actions", "Suggestion", "Your decision (yes / no)", "Your remark"])
    for (show, sid, part, cat, text), n in blocks.items():
        ws.append([show, sid, part, cat, n, text, "", ""])
    w2 = wb.create_sheet("Rows")
    w2.append(["Show", "Song", "Part", "Staff", "Kind", "Bar (printed)", "Bar (counted)", "Beat (1 = first quarter)", "Printed", "In your truth",
               "Book", "PDF page", "Suggestion", "Your decision (only if it differs from the block)", "id"])
    for r in rows:
        w2.append(r)
    for sheet, widths, column in ((ws, (11, 7, 24, 14, 9, 62, 18, 40), "G"), (w2, (11, 7, 24, 7, 14, 9, 10, 12, 44, 40, 18, 9, 48, 22, 18), "N")):
        for c, w in zip(sheet[1], widths):
            c.font, c.fill, c.alignment = Font(bold=True), PatternFill("solid", fgColor="DDDDDD"), Alignment(wrap_text=True, vertical="top")
            sheet.column_dimensions[c.column_letter].width = w
        sheet.freeze_panes, sheet.auto_filter.ref = "A2", sheet.dimensions
        choice = DataValidation(type="list", formula1='"yes,no"', allow_blank=True)
        sheet.add_data_validation(choice)
        choice.add(f"{column}2:{column}{sheet.max_row}")
        for row in sheet.iter_rows(min_row=2, min_col=(ord(column) - 64), max_col=(ord(column) - 64)):
            row[0].fill = PatternFill("solid", fgColor="FFF8D6")
    wb.save(dest)
    print(f"{dest}: {len(rows)} rows in {len(blocks)} blocks")


def line(n, name, c) -> str:
    return f"{n} {name}: " + "; ".join(
        f"{s.capitalize()} - {sum(v for (sh, _), v in c.items() if sh == s)}, {c[s, 'truth']} {c[s, 'ours']} {c[s, 'impossible']}"
        + (f" (not answered {c[s, None]})" if c[s, None] else "") for s in ("anastasia", "ghost"))


if __name__ == "__main__":
    raise SystemExit(main())
