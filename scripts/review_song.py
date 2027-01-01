"""One-shot review of whole songs: a reader compares the printed pages with our score, a script applies its fixes.

python scripts/review_song.py <show> <song> [<song> ...]       e.g. anastasia 8 9
python scripts/review_song.py <show> --open                    every song without a truth file
       [--books "Keyboard 1,Reed 2"]  only these books
       [--reader codex|claude]        who reads the pages (default codex; both read about equally well)
       [--fallback claude|none]       who reads the pages Codex failed on (default claude)
       [--wait]                       at the ChatGPT limit sleep until the 5-hour window resets (nights), then go on
       [--plan]                       print books, bars per call and staves, draw the images; no calls, no tokens
       [--apply]                      no calls: apply the saved answers again (after deleting or editing one)
       [--fresh]                      ask again for pages that have an answer
       [--no-colour]                  leave the notes of the bars to look at black (the report lists the bars)
       [--tag NAME] [--model M] [--effort E] [--jobs 6]

Reads results/<show>/all_musescore/<number>_<title>.mscz, writes <number>_<title>_aireview.mscz next to it and
results/<show>/<song>/review/oneshot/report.md (what changed and what to look at, part by part). With --tag everything
stays in review/oneshot-NAME/ (experiments). The score that is read is never changed; an _aireview.mscz that was edited
by hand is kept under a new name.
Answers are kept per call: after a stop or a limit, run the same command again and it goes on.
How it works, costs, rules: docs/REVIEW.md. The reader sees only the page images and our staves as text, never the repo.
"""
import argparse
import base64
import contextlib
import functools
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
import yaml

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import plan_usage as U  # noqa: E402
import review_apply as A  # noqa: E402
import review_edit as E  # noqa: E402
import review_image as I  # noqa: E402
import review_lint as L  # noqa: E402
import review_tool as T  # noqa: E402
from omrbench import config, musicxml, project  # noqa: E402
from omrbench.pdfkind import classify_page  # noqa: E402
from omrbench.transcribe import SCORES_DIR, output_names, parse_pages, part_labels, staff_order  # noqa: E402

MODEL = {"codex": ("gpt-6.1-terra", "high"), "claude": ("claude-sonnet-5-6", "medium")}
CODEX_STOP = 90      # % of the 5-hour window: do not start another song
CLAUDE_STOP = 80     # % of the 5-hour window: the fallback leaves the rest to the user's own work
MARKS = {"artic", "dyn", "hairpin", "slur", "fermata", "text"}      # what a `plainArticulation` part does not have
OFF_STAFF, OFF_PAGE, HOUSE_RULE = "not a staff of this book", "not a bar of these images", "house rule: this part has none"
NO_DOUBT = OFF_STAFF, OFF_PAGE, HOUSE_RULE      # refused for these reasons: nothing to look at
HINTS = {"length", "rest", "range", "spelling", "clef", "span", "tie", "doubling"}     # review_lint findings worth a second look

# The same for every call, so both plans can bill it as cached input
SYSTEM = """You compare printed sheet music with a transcription of it and correct the transcription.
Use only the attached images and the text of the message. Do not run commands and do not read or search files.

The images show the systems of one song from a scanned part book, in playing order. The red numbers above each system
are not printed in the book, we added them: the transcription's bar number at the start of each bar ("18-19" = a
multi-bar rest). They are the "b" of your answer. When a red number stands a little beside its barline, count the
printed bars from the first red number of the system. The small black numbers are the printed ones, and they win: where
one says something else than the red number (often after a cut, "[to] 26"), our notes stand in the wrong bar. Then give
the notes and marks of every bar concerned as the printed numbers have them; a bar the cut leaves out is rM.
Where two systems stand close, a mark between them can be on the wrong side of the red numbers: a dynamic or hairpin
belongs to the staff above it, a playing word (pizz., mute) to the staff below it. Singers: dynamics stand above the staff.

Transcription format: one line per bar (and voice), "<bar>: <items>" (multi-bar rests expanded; "50[49A]:" = red bar 50,
printed bar 49A). C5/4. = dotted quarter (written pitch as printed, C4 = middle C), + joins chord notes, r8 = eighth
rest, rM = whole-bar rest, ~ = tie to the next note, [..] = marks on the note (articStaccatoAbove, articTenutoBelow,
articAccentAbove, articMarcatoAbove, brassMuteOpen = o, brassMuteClosed = +, trem:r16 = tremolo strokes (r8 = 1,
r16 = 2, r32 = 3), arpeggio), Fermata before a note = fermata on it, <mf> = dynamic, cresc(->17@3) / dim(...) = hairpin
starting here and ending in bar 17, 3 quarters after the bar start, )hairpin = its end, Slur( / )Slur, gliss( =
glissando, tuplet3:2{ ... }, grace: = grace note, "word" after a note = lyric, StaffText"..." / PlayTechAnnotation"..."
= words, clefF = clef change. Drum staves name the instrument instead of the pitch.

These are NOT differences, do not report them:
- Under an 8va line the transcription has the notes one octave higher than printed (sounding pitch).
- Cue notes (small heads, or after another instrument's label up to "Play") are rests in the transcription; a line
  marked as another player's (label, small notes) is left out. A whole-bar rest printed in the same staff as notes says
  the same: the player rests, the notes are a cue. Where the transcription has some of these notes, give rM for the bar.
- Labels ("Solo", "to Flute", "Harp", "snares on"), boxed bar numbers, tempo words, "rit." and metronome marks are left
  out, and so are barlines, repeats, Attacca and key signatures: they are handled elsewhere.
- "Mute" / "con sord." = "gedämpft", "Open" / "senza sord." = "offen". "l.v." ties are left out.
- A hairpin starts on the note under its open end and ends at the dynamic it leads into, or at the end of the last note
  under its tip: report a hairpin only when it is missing, extra, the wrong kind, or off by more than one note.
- A tied chord held into the same chord has a tie on every note.
- After "sim." the transcription goes on writing the marks out, also where the print has none any more.
- Bars printed as slashes, "etc." or a repeat sign are written out: they continue the pattern printed before them. Check
  that it is the right pattern.

Go through staff by staff and bar by bar and look at every single bar before you answer.

Answer ONLY with JSON lines (one object per line, no code fence), then the covered line. For every bar and kind where
the transcription differs from the print, state the COMPLETE printed content of that kind in that bar (not only the
change; an empty list removes everything of that kind). Bars and kinds that already match: no line.
"s" = staff id, "b" = bar number, beats = quarters from the bar start (0 = first beat), chords are counted from 1 inside
the bar (rests and grace notes not counted), "v" = voice (1 if left out; also for artic, trem, slur, tie and lyrics).
{"s":22,"b":41,"k":"notes","v":1,"set":"r/4 C5/2"}   whole voice; must fill the bar; r/8 = rest, rM = whole-bar rest,
   C4+E4/8 chord, /4. dotted, ~ tie to next chord, 3:2{ D4/8 E4/8 F4/8 } tuplet, grace:D5/8 grace note (one for each; the
   stroke through a single one comes by itself). If you give notes, also give artic / trem / slur / lyrics of that bar
   when it has any.
   Drum staves: instrument names as in the transcription with _ for spaces (Acoustic_Snare/8).
{"s":22,"b":59,"k":"artic","set":[[1,["accent","staccato"]],[3,["tenuto"]]]}   staccato tenuto accent marcato
   staccatissimo arpeggio trill upbow downbow open (o) closed (+)
{"s":22,"b":147,"k":"trem","set":[[1,3],[2,3]]}   [chord, strokes]
{"s":22,"b":41,"k":"dyn","set":[["mp",0],["f",2.5]]}   [token, beat]; "sfzp" = ["sfz",0],["p",0]
{"s":22,"b":42,"k":"hairpin","set":[["cresc",0,43,1]]}   hairpins STARTING in this bar: [cresc|dim, beat, end bar, end beat]
{"s":22,"b":96,"k":"slur","set":[[1,97,2]]}   slurs STARTING in this bar: [chord, end bar, end chord]
{"s":22,"b":96,"k":"tie","set":[2]}   chords of this bar tied to the following chord
{"s":22,"b":106,"k":"fermata","set":[0]}   beats
{"s":22,"b":82,"k":"text","set":[["nat.",0]]}   playing / expression words
{"s":1,"b":13,"k":"lyrics","set":[[1,"tracks"],[2,"a-"],[3,"round,"]]}   singers: [chord, syllable], verse 1; "-" at the
   end = the word goes on at the next syllable; chords that only hold a syllable (tie, slur) are left out
A hairpin or slur that runs on past the last bar shown ends in the bar after it (beat 0, chord 1).
Report only bars shown in the images and only what you can see clearly. Always end with exactly one line
covered | <first bar>-<last bar> | unreadable: <bars or "none">
"""


@dataclass
class Staves:
    """One part of the combined score."""
    name: str                   # shown name, e.g. "Klarinette in B 2"
    label: str                  # name in the book's own output, e.g. "Clarinet"
    ids: list[int]              # staff ids in combined.mscx
    low: bool = False           # treble-8vb clef: written an octave below the printed treble clef
    plain: bool = False         # plainArticulation: notes only


@dataclass
class Book:
    part: project.Part
    staves: list[Staves]
    index: list = field(default_factory=list)     # the pipeline's bars.json; [] if it does not fit this output

    @property
    def ids(self):
        return [i for s in self.staves for i in s.ids]

    @property
    def missing(self):
        """Instruments of the workbook row that got no staff (nothing was read for them)."""
        if self.part.meta.get("doubling"):
            return []
        return [i for i in self.part.instruments if i not in {s.label for s in self.staves}]


def slug(name):
    return re.sub(r"\W+", "-", name.lower()).strip("-")


def bar_index(results, show, song, part, bars):
    """The newest bars.json of the book (where each bar is printed) with as many bars as the book's output; else []."""
    files = (results / show / "runs").glob(f"*/pipeline/{show}-{song}--{part.name}/bars.json")
    sheets = len(parse_pages(part.meta["pages"], 10 ** 4))
    for f in sorted(files, key=lambda f: f.stat().st_mtime, reverse=True):
        index = json.loads(f.read_text())
        if index and max(b["bar"] for b in index) == bars and max(b["sheet"] for b in index) <= sheets:
            return index
    return []


def plan(proj, song, results, mscx):
    """[Book] of a song: which staves of the combined score come from which book, on which pages."""
    folder = results / proj.name / song.id
    files = [(p, folder / n) for p in song.parts for n in output_names(p.name, p.meta) if (folder / n).exists()]
    roots = [musicxml.load(f) for _, f in files]
    shown, file_of = part_labels([f.stem for _, f in files], roots)
    raw = [sp.findtext("part-name") or "" for r in roots for sp in r.findall("part-list/score-part")]
    order = staff_order(shown, file_of, proj.show.get("staff_order") or [])
    score = T._score(mscx)
    parts = score.findall("Part")
    if len(parts) != len(order):
        raise SystemExit(f"{song.id}: the score has {len(parts)} parts, the song folder's files {len(order)}: "
                         "combine it again (omrbench transcribe)")
    measures = {int(s.get("id")): s.findall("Measure") for s in score.findall("Staff")}
    books, n = {}, 0
    for p, i in zip(parts, order):
        ids = [n + k + 1 for k in range(len(p.findall("Staff")))]
        n += len(ids)
        part = files[file_of[i]][0]
        clef = measures[ids[0]][0].findtext(".//Clef/concertClefType") if measures[ids[0]] else None
        plain = part.meta.get("plain")
        books.setdefault(part.name, Book(part, [])).staves.append(
            Staves(shown[i], raw[i], ids, clef == "G8vb",
                   plain is True or bool(plain) and bool({raw[i], shown[i]} & set(plain))))
    out = [books[p.name] for p in song.parts if p.name in books]
    for b in out:
        if len(b.staves) == 1 and b.staves[0].label not in b.part.instruments:
            b.staves[0].label = (b.part.instruments or [b.part.name])[0]     # the engine's own name says nothing
        root = next(r for (p, _), r in zip(files, roots) if p is b.part)
        b.index = bar_index(results, proj.name, song.id, b.part, musicxml.measure_count(root))
    return out


def legend(show, name):
    """What the hits of a percussion part are called, from drumkit.yaml: "" if it is not there."""
    kits = (yaml.safe_load(L.KIT_FILE.read_text()) or {}).get(show, {}).get("kits") or {}
    places = (kits.get(name) or {}).get("positions") or {}
    hits = [(place, e["notehead"], int(e["midi"]) - 1) for place, first in places.items()
            for e in [first, *(first.get("also") or [])]]
    if not hits:
        return ""
    if len(places) == 1:
        return " (write a hit as " + ", ".join(
            f"drum{m}{'(cross)' if h == 'x' else ''}" + (f" for {h} heads" if len(hits) > 1 else "")
            for _, h, m in hits[:2 if hits[-1][1] == "x" else 1]) + ")"
    return " (treble-clef position and head = name: " + ", ".join(
        f"{place} {h} = drum{m}{'(cross)' if h == 'x' else ''}" for place, h, m in hits) + ")"


def describe(book, show):
    """The `Staves:` line of the prompt: all the reader knows about the book."""
    meta, out = book.part.meta, []
    drums, singers = meta.get("type") == "drums", meta.get("type") == "piano_reduction"
    for s in book.staves:
        t = f"staff {s.ids[0]}" if len(s.ids) == 1 else f"staves {', '.join(map(str, s.ids))} (upper / lower)"
        also = next((i.get("aliases") or [] for i in meta.get("instruments") or []
                     if isinstance(i, dict) and i["name"] == s.label), []) if drums else []
        label = " / ".join([s.label, *also])
        t += f" = {s.name}" + (f" (printed: {label})" if s.label and label != s.name else "")
        if drums:
            t += legend(show, s.name)
        if s.low:
            t += " (treble-8vb clef: the notes stand one octave lower here than the printed treble clef line reads)"
        if s.plain:
            t += " (only notes, ties, dots, tuplets and tremolos: no marks, no words)"
        out.append(t)
    text = "; ".join(out) + ". "
    if singers:
        text += ("The singers' staves only, with lyrics (verse 1)" + (" and the piano" if any(
            s.name == "Piano" or s.label == "Piano" for s in book.staves) else ", not the piano") + ". The printed "
            "singer label (or the text line's place) says who sings; the other singers have rests. A line for two "
            "singers (BOTH, VLAD & DMITRY) stands in the staff of each of them; a choir line only in the staff "
            "named after it. A singer without a staff here is ignored. Spoken dialogue is left out. ")
        for group, names in (meta.get("singer_groups") or {}).items():
            text += f"\"{group}\" = {', '.join(map(str, names))}. "
    elif meta.get("keep_staves"):
        text += (f"Only the LOWEST {meta['keep_staves']} staves of each system belong to this player; the staves above "
                 "are other players and are not transcribed; small notes or notes labelled as another instrument are cues. ")
    elif meta.get("doubling"):
        text += (f"The player changes instruments ({', '.join(book.part.instruments)}) in this one staff, which is "
                 f"written for {book.staves[0].name} throughout: in a passage for another instrument all notes stand a "
                 "fixed interval away from the print; that is not a difference. ")
    elif len(book.staves) > 1:
        text += "The printed label says which instrument plays; the others have rests there. "
    if meta.get("words") == "drop":
        text += "Expression words are left out. "
    return text.rstrip()


@dataclass
class Job:
    book: Book
    pages: list[int]
    stem: Path                  # <out>/keyboard-1-b41; .prompt / .txt / .log / .usage.json
    prompt: str
    images: list[Path]
    bars: list = field(default_factory=list)      # the bars shown; [] if not known

    def asked(self):
        """What the saved answer must have been asked: the rules, the prompt and the images."""
        return self.prompt + f"\nrules {hashlib.sha256(SYSTEM.encode()).hexdigest()}" + "".join(f"\n{i.name} {hashlib.sha256(i.read_bytes()).hexdigest()}" for i in self.images)

    def answered(self):
        f, p = self.stem.with_suffix(".txt"), self.stem.with_suffix(".prompt")
        return f.exists() and covered(f.read_text()) and p.exists() and p.read_text() == self.asked()

    @property
    def where(self):
        return f"p. {'-'.join(map(str, sorted({self.pages[0], self.pages[-1]})))}" + \
            (f" bars {show_bars(self.bars)}" if self.bars else "")


def covered(text):
    return next((x for x in text.splitlines() if x.strip().lower().startswith("covered")), None)


def dump(mscx, ids, bars, letters):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        T.dump(mscx, ",".join(map(str, ids)), bars, letters)
    return buf.getvalue()


def hints(findings, ids, bars):
    """Bars of a call that our own rules find odd, as one line of the prompt."""
    out = []
    for i in ids:
        for x in findings.get(i, []):
            bar, _, what = x.partition(": ")
            if int(bar) in bars and (kind := re.match(r"\[([\w-]+)", what)) and kind[1] in HINTS:
                out.append(f"staff {i} bar {bar} {what}")
    return "Our own rules find these bars odd, look at them twice: " + "; ".join(out[:25]) + ".\n" if out else ""


def make_jobs(books, mscx, out, show, song, letters, findings=None):
    img = out / "img"
    img.mkdir(parents=True, exist_ok=True)
    jobs = []
    for b in books:
        name, pages = slug(b.part.name), [p + 1 for p in parse_pages(b.part.meta["pages"], 10 ** 4)]
        what = f'Book "{b.part.name}" of the musical {show.capitalize()}, song {song}, '
        tail = f"Staves: {describe(b, show)}\n"
        if b.index:
            piano = any("Piano" in (s.name, s.label) for s in b.staves)
            sung = b.part.meta.get("type") == "piano_reduction" and not piano
            cut = I.slices(b.part.pdf, I.systems(b.index, pages, sung))
            for call in I.calls(cut):
                bars = sorted({n for sy, _ in call for n, *_ in sy.bars})
                images = []
                for i, sheet in enumerate(I.sheets(call)):
                    images.append(img / f"{name}-b{bars[0]}-{i + 1}.png")
                    sheet.save(images[-1])
                shown = list(dict.fromkeys(sy.page for sy, _ in call))
                jobs.append(Job(b, shown, out / f"{name}-b{bars[0]}", f"{what}bars {show_bars(bars)}.\n{tail}"
                                + hints(findings or {}, b.ids, bars) + "\n"
                                + dump(mscx, b.ids, show_bars(bars).replace(" ", ""), letters), images, bars))
            continue
        # no bar index of this output (an old run): whole pages, the reader finds the bars by the printed numbers
        skip = b.part.meta.get("skip_systems")
        for i in range(0, len(pages), 2):
            chunk, images = pages[i:i + 2], []
            for p in chunk:
                images.append(img / f"{name}-p{p}.png")
                with contextlib.redirect_stdout(io.StringIO()):
                    T.render(b.part.pdf, p, images[-1], dpi=200)
            text = (f"{what}whole pages {'-'.join(map(str, chunk))}, without red numbers: go by the printed bar numbers. "
                    "Systems of another song on these pages: ignore them." +
                    (f" (From the top of page {pages[0]} the systems {', '.join(map(str, skip))}.)" if skip else ""))
            jobs.append(Job(b, chunk, out / f"{name}-p{chunk[0]}", f"{text}\n{tail}\n" + dump(mscx, b.ids, None, letters),
                            images))
    return jobs


# Everything of Codex that only a coding agent needs; about 9 000 tokens a call
CODEX_OFF = ("apps", "plugins", "remote_plugin", "browser_use", "browser_use_external", "computer_use", "image_generation",
             "in_app_browser", "multi_agent", "goals", "shell_tool", "unified_exec", "tool_suggest", "view_image",
             "skill_mcp_dependency_install", "workspace_dependencies", "model_catalog_in_context", "hooks", "sleep_tool")
CODEX_CONFIG = ("skills.include_instructions=false", "skills.bundled.enabled=false",
                "include_permissions_instructions=false", "include_environment_context=false")


@functools.cache
def codex_flags():
    """The switches this Codex version knows."""
    r = subprocess.run(["codex", "features", "list"], text=True, capture_output=True)
    known = {x.split()[0] for x in r.stdout.splitlines() if x.split()}
    return [x for f in CODEX_OFF if f in known for x in ("--disable", f)] + [x for c in CODEX_CONFIG for x in ("-c", c)]


def codex_usage(log):
    """Token usage Codex reported in its --json log, summed over the turns."""
    total = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "reasoning_output_tokens": 0}
    for x in log.read_text(errors="replace").splitlines():
        if '"turn.completed"' in x:
            with contextlib.suppress(ValueError):
                u = json.loads(x).get("usage", {})
                total = {k: v + u.get(k, 0) for k, v in total.items()}
    return total


def ask_codex(job, model, effort):
    """One Codex run in an empty folder, without the user's config: it sees the images and the prompt only."""
    log = job.stem.with_suffix(".log")
    try:
        with tempfile.TemporaryDirectory(prefix="codex-") as tmp, tempfile.TemporaryDirectory(prefix="codex-") as own:
            answer, system = Path(own) / "answer.txt", Path(own) / "system.md"
            system.write_text(SYSTEM)
            cmd = ["codex", "exec", "--json", "-m", model, "--effort", effort, "-s", "read-only", "--skip-git-repo-check",
                   "--ephemeral", "--ignore-user-config", "--web-search", "disabled", *codex_flags(),
                   "-c", f"model_instructions_file={system}", "-C", tmp]
            for n, i in enumerate(job.images, 1):       # neutral names: Codex may pass the path on
                cmd += ["-i", shutil.copy(i, Path(own) / f"{n}.png")]
            with open(log, "w") as f:
                r = subprocess.run([*cmd, "-o", str(answer), "-"], input=job.prompt, text=True, stdout=f,
                                   stderr=subprocess.STDOUT, timeout=3600)
            text = answer.read_text() if r.returncode == 0 and answer.exists() else ""
    except (OSError, subprocess.TimeoutExpired) as e:
        with open(log, "a") as f:
            f.write(f"\n{type(e).__name__}: {e}\n")
        return None, {}
    return (text if covered(text) else None), codex_usage(log)


def ask_claude(job, model, effort):
    """One Claude Code call without tools, project files, hooks or memory: it sees the images and the prompt only."""
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                            "data": base64.b64encode(i.read_bytes()).decode()}} for i in job.images]
    message = {"type": "user", "message": {"role": "user", "content": [*content, {"type": "text", "text": job.prompt}]}}
    log = job.stem.with_suffix(".log")
    try:
        with tempfile.TemporaryDirectory(prefix="claude-") as tmp:
            r = subprocess.run(["claude", "-p", "--model", model, "--effort", effort, "--input-format", "stream-json",
                                "--output-format", "stream-json", "--verbose", "--tools", "", "--safe-mode",
                                "--no-session-persistence", "--system-prompt", SYSTEM],
                               input=json.dumps(message) + "\n", text=True, capture_output=True, timeout=1800, cwd=tmp)
        log.write_text(r.stdout + r.stderr)
        d = next(json.loads(x) for x in r.stdout.splitlines() if x.startswith('{"') and '"type":"result"' in x)
    except (OSError, ValueError, StopIteration, subprocess.TimeoutExpired) as e:
        with open(log, "a") as f:
            f.write(f"\n{type(e).__name__}: {e}\n")
        return None, {}
    u = d.get("usage", {})
    cached = u.get("cache_read_input_tokens", 0)
    usage = {"input_tokens": u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + cached,
             "cached_input_tokens": cached, "output_tokens": u.get("output_tokens", 0),
             "list_price_usd": round(d.get("total_cost_usd") or 0, 4)}
    text = d.get("result") or ""
    return (text if not d.get("is_error") and covered(text) else None), usage


ASK = {"codex": ask_codex, "claude": ask_claude}


def ask_all(jobs, reader, model, effort, workers, tries=2):
    """Ask for every job; returns the ones without an answer."""
    def one(job):
        for _ in range(tries):
            text, usage = ASK[reader](job, model, effort)
            if text:
                job.stem.with_suffix(".prompt").write_text(job.asked())
                job.stem.with_suffix(".usage.json").write_text(json.dumps({"reader": reader, "model": model, **usage}))
                job.stem.with_suffix(".txt").write_text(text)
                return True
        return False
    failed = []
    with ThreadPoolExecutor(workers) as ex:
        for job, ok in zip(jobs, ex.map(one, jobs)):
            print(f"  {job.book.part.name} {job.where}: {reader if ok else 'FAILED'}", flush=True)
            failed += [] if ok else [job]
    return failed


def wait_for_codex():
    """Sleep until the 5-hour window has reset; False when Codex is not at its limit (or the week is used up)."""
    u = U.codex()
    if u.get("five_hour", 0) < CODEX_STOP or u["week"] >= 100:
        return False
    pause = max(60, u["resets"] - time.time() + 60)
    print(f"ChatGPT 5-hour window at {u['five_hour']} %: waiting {pause / 60:.0f} min", flush=True)
    time.sleep(pause)
    return True


def read_pages(jobs, args):
    """Get an answer for every job: reader, then waiting for the limit, then the fallback. Returns the failed ones."""
    model, effort = args.model or MODEL[args.reader][0], args.effort or MODEL[args.reader][1]
    failed = ask_all(jobs, args.reader, model, effort, args.jobs)
    if failed and args.reader == "codex" and args.wait and wait_for_codex():
        failed = ask_all(failed, "codex", model, effort, args.jobs)
    if failed and args.fallback not in ("none", args.reader):
        used = U.claude().get("five_hour", 0)
        if used >= CLAUDE_STOP:
            print(f"  no fallback: Claude's 5-hour window is at {used} %")
        else:
            failed = ask_all(failed, args.fallback, *MODEL[args.fallback], min(args.jobs, 4), tries=1)
    return failed


def collect(jobs, last):
    """(corrections, [(correction or line, why it was refused)]) of the answers, checked against what each job may change
    and the song's last bar."""
    ops, refused = {}, []
    for job in jobs:
        found, junk = A.read_answer(job.stem.with_suffix(".txt").read_text())
        refused += [(x, "not understood") for x in junk]
        drop = {"text"} if job.book.part.meta.get("words") == "drop" else set()
        plain = {i for s in job.book.staves if s.plain for i in s.ids}
        for o in found:
            if o["s"] not in job.book.ids:
                refused.append((o, OFF_STAFF))
            elif not 0 < o["b"] <= last or job.bars and o["b"] not in job.bars:
                refused.append((o, OFF_PAGE))
            elif o["k"] in drop or o["s"] in plain and o["k"] in MARKS:
                refused.append((o, HOUSE_RULE))
            else:
                ops[A.key(o)] = o
    return list(ops.values()), refused


def show_bars(bars):
    """[1, 2, 3, 7] -> "1-3, 7"."""
    runs = []
    for b in sorted(set(bars)):
        if runs and b == runs[-1][1] + 1:
            runs[-1][1] = b
        else:
            runs.append([b, b])
    return ", ".join(f"{a}-{z}" if a != z else str(a) for a, z in runs)


def to_check(books, done, refused, last):
    """{part (first staff id): (bars the review changed, the bars beside them, those with a correction that could not
    be put in and those the pipeline doubts)}; last: the song's last bar. Measured: docs/REVIEW.md."""
    out = {}
    for b in books:
        for s in b.staves:
            red = {o["b"] for o in done if o["s"] in s.ids}
            near = {n + d for n in red for d in (-1, 1)} | {r["bar"] for r in b.index if r.get("check")} | {
                o["b"] for o, why in refused if isinstance(o, dict) and o["s"] in s.ids and why not in NO_DOUBT}
            near = {n for n in near if 0 < n <= last}
            out[s.ids[0]] = red, near - red
    return out


def colour_bars(mscx, books, bars):
    tree, score = E.load(str(mscx))
    for s in (s for b in books for s in b.staves):
        for rgb, some in zip(E.CHECK, bars[s.ids[0]]):
            for sid in s.ids:
                for n in some:
                    E.colour(score, sid, n, rgb)
    E.save(tree, str(mscx))


def report(title, books, jobs, failed, done, refused, findings, cost, bars):
    """Markdown, part by part in score order."""
    lines = [f"# {title}", "", *cost, ""]
    if failed:
        lines += ["**Pages nobody read** (run the same command again): " + "; ".join(
            f"{j.book.part.name} {j.where}" for j in failed), ""]
    if missing := [f"{i} ({b.part.name})" for b in books for i in b.missing]:
        lines += [f"**No staff in the score** (nothing was read; add the part by hand if it plays): {', '.join(missing)}", ""]
    unread = {}
    for j in jobs:
        f = j.stem.with_suffix(".txt")
        note = covered(f.read_text()).split("unreadable:")[-1].strip(" .") if f.exists() and j not in failed else ""
        if note and "|" not in note and note.lower() != "none":
            unread.setdefault(j.book.part.name, []).append(f"{j.where}: {note}")
    for s, b in sorted(((s, b) for b in books for s in b.staves), key=lambda x: x[0].ids[0]):
        mine = [o for o in done if o["s"] in s.ids]
        lines += [f"## {s.name}", ""]
        if b.part.name in unread:
            lines.append("- **Unreadable in the scan:** " + "; ".join(unread[b.part.name]))
        for o, why in refused:
            if isinstance(o, dict) and o["s"] in s.ids and why not in NO_DOUBT:
                lines.append(f"- **Check bar {o['b']}:** {o['k']} `{json.dumps(o['set'], ensure_ascii=False)}` was not put in: {why}")
        kinds = {}
        for o in mine:
            kinds.setdefault(o["k"], []).append(o["b"])
        lines.append("- Changed: " + ("; ".join(f"{k} in bars {show_bars(v)}" for k, v in kinds.items()) or "nothing"))
        red, near = bars[s.ids[0]]
        if red or near:
            lines.append(f"- Look at: {show_bars(red) or 'none'} (red); {show_bars(near) or 'none'} (orange)")
        if found := [x for i in s.ids for x in findings.get(i, [])]:
            lines += ["- Still odd by the rules (`review_lint.py`):", *(f"  - bar {x}" for x in found)]
        lines.append("")
    return "\n".join(lines)


def scanned(books):
    """Staff ids of the books whose pages are scans."""
    out = set()
    for b in books:
        with pymupdf.open(b.part.pdf) as doc:
            if classify_page(doc[parse_pages(b.part.meta["pages"], 10 ** 4)[0]]).kind.startswith("scan"):
                out |= {str(i) for i in b.ids}
    return out


def safe_fixes(mscx, plain, scans=()):
    """The rule fixes of review_lint.py that need no page (percussion sounds the MuseScore import loses, fermatas most
    parts have, repeated tempo words, hairpin starts, sextuplets, grace strokes, moved and hidden rests); undone if MuseScore likes the file
    less afterwards."""
    before, was = mscx.read_bytes(), A.health(mscx)
    L.lint(mscx, fix_safe=True, plain=plain, scans=scans)
    if any(a > b for a, b in zip(A.health(mscx), was)):
        mscx.write_bytes(before)
        print("  rule fixes left out: MuseScore does not open the score with them")


def lint(mscx, plain):
    """{staff id: [finding]} without the notes on fermatas only some parts have."""
    out, sid = {}, None
    for line in L.lint(mscx, plain=plain).splitlines():
        if m := re.match(r"== staff (\d+)", line):
            sid = int(m[1])
        elif sid and re.match(r"\d+:", line) and "fewer than" not in line:
            out.setdefault(sid, []).append(line)
    return out


def tokens(jobs):
    """Summed usage of the saved answers, per reader."""
    out = {}
    for j in jobs:
        f = j.stem.with_suffix(".usage.json")
        if f.exists():
            u = json.loads(f.read_text())
            t = out.setdefault(u.pop("reader"), {"calls": 0})
            t["calls"] += 1
            for k, v in u.items():
                if k != "model":
                    t[k] = round(t.get(k, 0) + v, 4)
    return out


def cost_lines(used, before, after):
    lines = []
    for reader, u in used.items():
        price = f", {u['list_price_usd']:.2f} $ at list price" if "list_price_usd" in u else ""
        lines.append(f"- {reader}: {u['calls']} calls, {u.get('input_tokens', 0) // 1000}k tokens in "
                     f"({u.get('cached_input_tokens', 0) // 1000}k cached), {u.get('output_tokens', 0) // 1000}k out{price}")
    for plan_, name in (("codex", "ChatGPT"), ("claude", "Claude")):
        a, z = before.get(plan_), after.get(plan_)
        if a and z:
            lines.append(f"- {name} plan before -> after: 5-hour window {a['five_hour']} -> {z['five_hour']} %, "
                         f"week {a['week']} -> {z['week']} %")
    return lines


def save_checked(work, target, state):
    """Pack work into target; a file there that we did not write (hand-corrected) is moved aside first."""
    def digest():
        return hashlib.sha256(target.read_bytes()).hexdigest()
    if target.exists() and not (state.exists() and state.read_text() == digest()):
        kept = target.with_name(f"{target.stem}.{time.strftime('%Y%m%d-%H%M%S')}{target.suffix}")
        target.rename(kept)
        print(f"  {target.name} was changed since the last review: kept as {kept.name}")
    with contextlib.redirect_stdout(io.StringIO()):
        T.pack(work, target)
    state.write_text(digest())


def review(proj, song, args, results):
    folder = results / proj.name / song.id
    source = results / proj.name / SCORES_DIR / f"{song.score_name}.mscz"
    if not source.exists():
        print(f"{song.id}: no {source}, skipped")
        return False
    out = folder / "review" / ("oneshot" + (f"-{args.tag}" if args.tag else ""))
    base = Path(tempfile.mkdtemp(prefix="review-"))
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            T.extract(source, base / "base")
        shutil.rmtree(base / "base" / "Thumbnails", ignore_errors=True)
        mscx = base / "base" / "combined.mscx"
        books = [b for b in plan(proj, song, results, mscx) if not args.books or b.part.name in args.books]
        sheet = project.read_workbook(proj.workbook)[song.id]["settings"]
        if args.plan:
            jobs = make_jobs(books, mscx, out, proj.name, song.id, sheet)
            for b in books:
                print(f"{song.id} | {b.part.name} | " + "; ".join(j.where for j in jobs if j.book is b)
                      + ("" if b.index else " (no bar index: whole pages)") + f"\n    {describe(b, proj.name)}")
            print(f"{song.id}: {len(jobs)} calls, page images in {out / 'img'}")
            return True
        plain = ",".join(s.name for b in books for s in b.staves if s.plain)
        scans = scanned(books)
        safe_fixes(mscx, plain, scans)
        jobs = make_jobs(books, mscx, out, proj.name, song.id, sheet, lint(mscx, plain))
        todo = [] if args.apply else [j for j in jobs if args.fresh or not j.answered()]
        print(f"{proj.name} {song.id}: {len(jobs)} calls, {sum(j.answered() for j in jobs)} answered before", flush=True)
        before = U.both()
        failed = read_pages(todo, args) if todo else []
        after = U.both() if todo else before
        have = [j for j in jobs if j.stem.with_suffix(".txt").exists() and j not in failed]
        if not have:
            print(f"  no answers in {out}: nothing written")
            return False
        if stale := [j for j in have if not j.answered()]:
            print(f"  {len(stale)} answers belong to an older score or prompt; read these again without --apply: "
                  + "; ".join(f"{j.book.part.name} {j.where}" for j in stale))
        failed = [j for j in jobs if j not in have]
        last = min(len(s.findall("Measure")) for s in T._score(mscx).findall("Staff"))
        ops, refused = collect(have, last)
        done, bad = A.apply_checked(base / "base", base / "work", ops)
        safe_fixes(base / "work" / "combined.mscx", plain, scans)
        bars = to_check(books, done, refused + bad, last)
        findings = lint(base / "work" / "combined.mscx", plain)
        if not args.no_colour:
            colour_bars(base / "work" / "combined.mscx", books, bars)
        target = out / "combined_checked.mscz" if args.tag else source.with_name(f"{song.score_name}_aireview.mscz")
        save_checked(base / "work", target, out / "checked.sha256")
        cost = cost_lines(tokens(have), before if todo else {}, after)
        text = report(f"Review of {proj.name.capitalize()} {song.id}, {song.title}", books, have, failed, done,
                      refused + bad, findings, cost, bars)
        (out / "report.md").write_text(text)
        (out / "refused.json").write_text(json.dumps(refused + bad, ensure_ascii=False, indent=1))
        if todo:
            with open(out / "usage.jsonl", "a") as f:
                f.write(json.dumps({"before": before, "after": after, "calls": len(todo), "tokens": tokens(todo)}) + "\n")
        print(f"  {len(done)} corrections applied, {len(refused) + len(bad)} refused (refused.json), "
              f"{len(failed)} calls not answered\n  " + "\n  ".join(cost) + f"\n  {target}\n  {out / 'report.md'}")
        return not failed
    finally:
        shutil.rmtree(base, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("show")
    ap.add_argument("songs", nargs="*")
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--books", type=lambda s: [x.strip() for x in s.split(",")])
    ap.add_argument("--reader", choices=ASK, default="codex")
    ap.add_argument("--fallback", choices=["claude", "none"], default="claude")
    ap.add_argument("--model")
    ap.add_argument("--effort")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--tag")
    for flag in ("wait", "plan", "apply", "fresh", "no-colour"):
        ap.add_argument(f"--{flag}", action="store_true")
    args = ap.parse_args(argv)
    cfg = config.load(None)
    folder = project.find(Path(cfg["data_dir"]), args.show)
    if folder is None:
        ap.error(f"no show '{args.show}'")
    if bool(args.songs) == args.open:
        ap.error("give song numbers or --open")
    proj = project.load(folder)
    songs, missing = proj.select(args.songs)
    if missing:
        ap.error(f"no sheet for {', '.join(missing)}")
    if args.open:
        songs = [s for s in songs if not s.truth]
    if args.books and (unknown := set(args.books) - {p.name for s in songs for p in s.parts}):
        ap.error(f"no book {', '.join(sorted(unknown))}")
    left = []
    for song in songs:
        if args.reader == "codex" and not (args.plan or args.apply):
            u = U.codex()
            if u.get("five_hour", 0) >= CODEX_STOP and not (args.wait and wait_for_codex()):
                print(f"stopped before {song.id}: ChatGPT 5-hour window at {u['five_hour']} %, week {u['week']} %. "
                      "Run the same command again after the reset, or use --wait.")
                return 2
        if not review(proj, song, args, Path(cfg["results_dir"])):
            left.append(song.id)
    if left:
        print(f"not complete: {', '.join(left)}")
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main())
