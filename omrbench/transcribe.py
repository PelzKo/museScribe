"""Transcribe mode: run one engine on the parts of a show's songs, or on every PDF of the
selected sample folders. No ground truth, no scoring, no report. data/ is only read.

A show (data/<show>/, see project.py): every part of every selected song, with its pages
taken straight from the full-book PDF in data/<show>/pdfs/. A sample folder
(data/samples/<sample>/): every *.pdf, with meta.yaml merged under <name>.yaml (keys there win).

Outputs, per song (results/<show>/<song>/) or sample (results/samples/<sample>/):

    <name>.musicxml             latest transcription of the PDF <name>
    <name> - Voices.musicxml,   instead, for a piano reduction (type: piano_reduction): the
    <name> - Piano.musicxml     singers (one part per printed label, with lyrics) and the piano
    combined.musicxml / .mscz   all of the folder's files stacked as parts of one score, from
                                bar 1, parts named after the file (.mscz needs the MuseScore CLI)
    manifest.json               per PDF: input key, run, engine, code version, time
    ../all_musescore/<number>_<title>.mscz   (shows) copy of the newest combined.mscz, named after the
                                song's title in the workbook; `review_song.py` reads it and writes
                                <number>_<title>_aireview.mscz beside it

A PDF whose input key (PDF size/mtime, resolved meta, engine settings) is unchanged since its
last output is skipped unless --force; a code change alone doesn't redo it.

Per run, results/<show>/runs/<timestamp>/ (results/samples/runs/... for samples):

    <song>/<name>.musicxml      this run's outputs
    <engine>/<id>/              engine work dirs (subset.pdf, crops, pipeline.json)
    _pages/                     rendered pages
    run.log
"""
from __future__ import annotations

import filecmp
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pymupdf
from lxml import etree

from . import config as config_mod
from . import dataset
from . import log as logmod
from . import musicxml
from . import project as project_mod
from .rasterize import FITZ_LOCK, pdf_pages

WINDOWS_MUSESCORE = Path("/mnt/c/Program Files/MuseScore 4/bin/MuseScore4.exe")
SPLIT_TYPES = {"piano_reduction": ("Voices", "Piano")}   # score type -> output files
MANIFEST = "manifest.json"                               # per output folder: what made each file


LOG = logmod.get("transcribe")


def parse_pages(spec, n_pages: int) -> list[int]:
    """1-based page spec ("2-4,7", [2, 3, 4], 5) -> sorted 0-based indices."""
    if isinstance(spec, int):
        items = [str(spec)]
    elif isinstance(spec, (list, tuple)):
        items = [str(x) for x in spec]
    else:
        items = str(spec).split(",")
    pages: set[int] = set()
    for item in (x.strip() for x in items):
        if not item:
            continue
        lo, _, hi = item.partition("-")
        try:
            a, b = int(lo), int(hi or lo)
        except ValueError:
            raise ValueError(f"pages: bad range '{item}' (use e.g. \"2-4,7\")") from None
        if not 1 <= a <= b <= n_pages:
            raise ValueError(f"pages: '{item}' outside 1-{n_pages}")
        pages.update(range(a - 1, b))
    if not pages:
        raise ValueError("pages: empty page selection")
    return sorted(pages)


def subset_pdf(pdf: Path, spec, out: Path) -> Path:
    with FITZ_LOCK, pymupdf.open(pdf) as doc:
        keep = parse_pages(spec, doc.page_count)
        doc.select(keep)
        out.parent.mkdir(parents=True, exist_ok=True)
        doc.save(out, garbage=3, deflate=True)
    return out


def find_musescore(configured: str | None) -> str | None:
    if configured:
        return configured
    for name in ("mscore", "musescore", "mscore4", "musescore4", "MuseScore4.exe"):
        if exe := shutil.which(name):
            return exe
    return str(WINDOWS_MUSESCORE) if WINDOWS_MUSESCORE.exists() else None


def saved_in_full(mscz: Path, src: Path) -> bool:
    """The .mscz can be read and holds every note of the MusicXML it was made from."""
    try:
        with zipfile.ZipFile(mscz) as z:
            if z.testzip():
                return False
            score = etree.fromstring(z.read(next(n for n in z.namelist() if n.endswith(".mscx"))))
        want = sum(n.find("rest") is None for n in musicxml.load(src).iter("note"))
    except (OSError, zipfile.BadZipFile, StopIteration, etree.XMLSyntaxError):
        return False
    return sum(1 for _ in score.iter("Note")) == want


def to_mscz(src: Path, out: Path, exe: str) -> bool:
    """Convert with the MuseScore CLI; a Windows MuseScore (from WSL) gets Windows paths.

    Returns False if MuseScore only saved it with -f (it calls a score "corrupted" when
    parts differ in bar count or bar length, and fills the gaps itself). A crash after the file
    was saved in full (seen while MuseScore closes) counts as saved.
    """
    def arg(p: Path) -> str:
        if not exe.lower().endswith(".exe"):
            return str(p)
        return subprocess.run(["wslpath", "-w", str(p.resolve())], check=True,
                              capture_output=True, text=True).stdout.strip()
    out.unlink(missing_ok=True)
    for force in (False, True):
        r = subprocess.run([exe, *(["-f"] if force else []), "-o", arg(out), arg(src)],
                           capture_output=True, text=True, timeout=600)
        if r.returncode == 0 and out.exists():
            return not force
        if out.suffix == ".mscz" and saved_in_full(out, src):
            LOG.warning(f"{out.name}: MuseScore crashed after saving (exit {r.returncode}); the file is complete")
            return not force
    raise RuntimeError(f"MuseScore exit {r.returncode}: {(r.stderr or r.stdout).strip()[-300:]}")


# ES_CONTINUOUS | ES_SYSTEM_REQUIRED for as long as this PowerShell runs; it blocks reading
# stdin, so it exits (and Windows may sleep again) when transcribe ends or dies
_AWAKE_PS = (
    "Add-Type -Name P -Namespace W -MemberDefinition '[DllImport(\"kernel32.dll\")] public static "
    "extern uint SetThreadExecutionState(uint f);'; "
    "if ([W.P]::SetThreadExecutionState([uint32]2147483649) -eq 0) { exit 1 }; "
    "[void][Console]::In.ReadToEnd()"
)


@contextmanager
def keep_awake(enabled: bool):
    """Keep Windows (also from WSL) from sleeping while the block runs; the screen may
    still turn off."""
    if not enabled:
        yield
        return
    ps = shutil.which("powershell.exe")
    if not ps:
        LOG.warning("--keep-awake: powershell.exe not found (only Windows / WSL supported); "
                    "the PC may sleep during the run")
        yield
        return
    proc = subprocess.Popen([ps, "-NoProfile", "-NonInteractive", "-Command", _AWAKE_PS],
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    time.sleep(3)
    if proc.poll() is not None:
        LOG.warning(f"--keep-awake: PowerShell exited (code {proc.returncode}); "
                    "the PC may sleep during the run")
        yield
        return
    LOG.info("keep-awake on: Windows won't sleep until the run ends (the screen may turn off)")
    try:
        yield
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
        LOG.info("keep-awake off: Windows may sleep again")


def combine(files: list[tuple[str, Path]], out: Path, layout: dict | None = None) -> Path:
    """Stack the parts of every (name, musicxml) into one score, named after `name`."""
    roots = [musicxml.load(p) for _, p in files]
    counts = {name: len(r.find("part").findall("measure")) if r.find("part") is not None else 0
              for (name, _), r in zip(files, roots)}
    if len(set(counts.values())) > 1:
        LOG.warning("bar counts differ between the combined files: "
                    + ", ".join(f"{n}: {c}" for n, c in counts.items()))
    else:
        LOG.info(f"all {len(files)} combined files have {next(iter(counts.values()), 0)} bars")
    labels, files_of = part_labels([name for name, _ in files], roots)
    layout = layout or {}
    order = staff_order(labels, files_of, layout.get("staff_order") or [])
    score = musicxml.merge_parts(roots, order)
    musicxml.pad_parts(score)
    LOG.info("rests: %d heights removed, %d blank bars given a visible rest" % musicxml.settle_rests(score))
    for part in score.findall("part"):       # MuseScore: implicit = "exclude from bar count" (72A, a pickup bar)
        bars = part.findall("measure")
        for m, label in zip(bars, project_mod.bar_labels(layout, len(bars))):
            m.set("number", label)
            if label == "0" or not label.isdigit():
                m.set("implicit", "yes")
    labels = [labels[i] for i in order]
    short = layout.get("short_names") or {}
    # title/credits of the first piece don't describe the combination
    for el in score.findall("credit") + score.findall("work") + score.findall("movement-title"):
        score.remove(el)
    for sp, label in zip(score.findall("part-list/score-part"), labels):
        pn = sp.find("part-name")
        if pn is None:
            pn = etree.SubElement(sp, "part-name")
            sp.insert(0, pn)
        pn.text = label
        for el in sp.findall("part-abbreviation") + sp.findall("part-abbreviation-display"):
            sp.remove(el)
        if short:      # MuseScore's short name, shown from the second system on (as the truths); unlisted: the name
            ab = etree.Element("part-abbreviation")
            ab.text = short.get(label, label)
            pn.addnext(ab)
            if (pd := sp.find("part-name-display")) is not None:
                pd.addnext(ab)
    musicxml.write(score, out)
    return out


def part_labels(names: list[str], roots: list) -> tuple[list[str], list[int]]:
    """The shown name of every part of the files, and the index of the file it comes from."""
    labels, files_of = [], []
    for k, (name, r) in enumerate(zip(names, roots)):
        parts = r.findall("part-list/score-part")
        for sp in parts:
            pn = sp.findtext("part-name") or ""
            shown = sp.findtext("part-name-display/display-text")      # U10: the German name
            labels.append(shown or (f"{name} – {pn}" if len(parts) > 1 and pn else name))
            files_of.append(k)
    return labels, files_of


def staff_order(labels: list[str], files_of: list[int], order: list[str]) -> list[int]:
    """Part indices sorted by show.yaml `staff_order` (the truths' order). A label not in the list
    stays next to the nearest listed part of its own file (an unknown singer with the singers), else
    after the listed part before it."""
    rank = {n: i for i, n in enumerate(order)}
    known = [rank.get(lb) for lb in labels]
    keys = []
    for i, r in enumerate(known):
        if r is None:
            same = [j for j in range(len(labels)) if files_of[j] == files_of[i] and known[j] is not None]
            near = min(same, key=lambda j: (abs(j - i), j > i), default=None)
            if near is None:
                near = max((j for j in range(i) if known[j] is not None), default=None)
            r = known[near] if near is not None else -1
        keys.append((r, i))
    return sorted(range(len(labels)), key=lambda i: keys[i])


def output_names(name: str, meta: dict) -> list[str]:
    """The MusicXML file name(s) transcribe writes for the PDF `name` (combined, benched)."""
    split = SPLIT_TYPES.get(meta.get("type"))
    names = [f"{name} - {n}.musicxml" for n in split] if split else [f"{name}.musicxml"]
    # U11: `piano_part: false` keeps the piano out of the outputs; it still votes in share_marks
    return [n for n in names if not (meta.get("piano_part") is False and n.endswith(" - Piano.musicxml"))]


VOTE_DIR = "vote"   # U11: engine outputs read only by share_marks (not combined, not benched)


def output_paths(dest: Path, name: str, meta: dict) -> list[Path]:
    """Every file the engine writes for `name`, in engine order; the hidden ones under dest/VOTE_DIR."""
    split = SPLIT_TYPES.get(meta.get("type"))
    names = [f"{name} - {n}.musicxml" for n in split] if split else [f"{name}.musicxml"]
    shown = output_names(name, meta)
    return [dest / n if n in shown else dest / VOTE_DIR / n for n in names]


@dataclass
class Job:
    group: str            # song id / sample folder: one output folder, one combined score
    name: str             # PDF stem
    pdf: Path
    meta: dict
    sid: str              # log / work dir id, "anastasia-1--Horn"
    hide_empty: bool = False   # show.yaml `hide_empty_staves` (U2): combined.mscz parts "Hide if empty"
    layout: dict | None = None  # for combined.mscz: show.yaml `staff_order` / `short_names`, the sheet's `letters` / `time`
    score_name: str | None = None   # shows: name of the song's score in SCORES_DIR


def input_key(job: Job, engine: str, spec: dict) -> str:
    """Changes when the PDF, its meta or the engine settings change (not with the code). `pdf` (scan /
    vector) only saves the check of the pages, so naming it does not outdate an output."""
    st = job.pdf.stat()
    meta = {k: v for k, v in job.meta.items() if k != "pdf"}
    blob = json.dumps({"pdf": job.pdf.name, "size": st.st_size, "mtime": st.st_mtime_ns,
                       "meta": meta, "engine": engine, "spec": spec},
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def code_version() -> str:
    repo = Path(__file__).resolve().parent.parent
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=repo, check=True,
                             capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "omrbench"], cwd=repo,
                               capture_output=True, text=True).stdout.strip()
        return sha + ("+dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _read_manifest(d: Path) -> dict:
    f = d / MANIFEST
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def project_jobs(cfg: dict, name: str, songs=None, parts=None) -> tuple[Path, list[str], list[Job], list[str]]:
    """(output root, group order, jobs, problems) for the songs of a show in data/."""
    folder = project_mod.find(Path(cfg["data_dir"]), name)
    if folder is None:
        raise SystemExit(f"no show '{name}' (a folder with show.yaml in {cfg['data_dir']})")
    proj = project_mod.load(folder)
    selected, missing = proj.select(songs)
    problems = [f"no sheet for song {s}" for s in missing]
    jobs = []
    for song in selected:
        problems += [f"{proj.name}-{song.id}: {e}" for e in song.errors]
        for part in song.parts:
            if parts and part.name not in parts:
                continue
            jobs.append(Job(song.id, part.name, part.pdf, part.meta, f"{proj.name}-{song.id}--{part.name}",
                            bool(proj.show.get("hide_empty_staves")),
                            {**{k: proj.show[k] for k in ("staff_order", "short_names") if proj.show.get(k)},
                             **{k: part.meta[f"song_{k}"] for k in ("letters", "time") if part.meta.get(f"song_{k}")}},
                            song.score_name))
    if parts and (unknown := set(parts) - {p.name for s in selected for p in s.parts}):
        problems.append(f"no part {', '.join(sorted(unknown))} in the selected songs")
    return Path(cfg["results_dir"]) / proj.name, [s.id for s in selected], jobs, problems


def sample_jobs(cfg: dict, only=None, exclude=None, prefix=False) -> tuple[Path, list[str], list[Job], list[str]]:
    """Every PDF of the selected sample folders (data/samples/<sample>/*.pdf)."""
    dirs, problems = dataset.select_dirs(Path(cfg["samples_dir"]), only, exclude, prefix)
    jobs = []
    for d in dirs:
        folder_meta = dataset.load_meta(d / "meta.yaml")
        for pdf in sorted(d.glob("*.pdf")):
            try:
                meta = {**folder_meta, **dataset.load_meta(pdf.with_suffix(".yaml"))}
            except Exception as e:  # bad meta is per-PDF
                problems.append(f"{d.name}/{pdf.name}: {type(e).__name__}: {e}")
                continue
            jobs.append(Job(d.name, pdf.stem, pdf, meta, f"{d.name}--{pdf.stem}"))
    return Path(cfg["results_dir"]) / "samples", [d.name for d in dirs], jobs, problems


def transcribe(cfg: dict, *, project: str | None = None, songs=None, parts=None,
               engine: str = "pipeline", samples_only=None, samples_exclude=None,
               prefix_matching=False, force=False, run_id=None, jobs=None, awake=False,
               latest=True) -> int:
    """Return the number of failed PDFs. awake: keep Windows from sleeping meanwhile.

    With `project`, the songs of that show; else every PDF of the selected sample folders.
    latest=False (sweeps): write only into the run folder, leave results/<show>/<song>/ alone, and
    skip PDFs the run folder already has (resume)."""
    if project:
        root, groups, todo, problems = project_jobs(cfg, project, songs, parts)
    else:
        root, groups, todo, problems = sample_jobs(cfg, samples_only, samples_exclude, prefix_matching)
    if not todo:
        raise SystemExit("nothing selected" + "".join(f"\n  {p}" for p in problems))
    run_dir = root / "runs" / (run_id or datetime.now().strftime("%Y%m%d-%H%M%S"))
    log_path = logmod.setup(run_dir)
    LOG.info(f"transcribe run {run_dir}; log: {log_path}")
    for p in problems:
        LOG.error(p)
    with keep_awake(awake):
        failed = _transcribe(cfg, root, run_dir, groups, todo, engine, force, jobs, latest,
                             project_jobs(cfg, project, songs)[2] if project and parts else None)
    return failed + len(problems)


def _transcribe(cfg: dict, root: Path, run_dir: Path, groups: list[str], jobs_in: list[Job],
                engine: str, force: bool, jobs, latest: bool = True, all_jobs: list[Job] | None = None) -> int:
    """`all_jobs`: every PDF of the groups, when `jobs_in` is a choice (--parts): combined.mscz keeps the others' latest."""
    engines = config_mod.engines(cfg, [engine])
    if not engines:
        raise SystemExit(f"unknown engine '{engine}' (configured: {', '.join(cfg.get('engines') or {})})")
    eng = engines[0]
    ok, ver = eng.check()
    if not ok:
        LOG.error(f"engine {engine} unavailable: {ver}")
        raise SystemExit(f"engine {engine} unavailable: {ver}")
    LOG.info(f"engine {engine}: {ver}")
    spec = (cfg.get("engines") or {}).get(engine) or {}
    code = code_version()

    skipped = failed = 0
    manifests = {g: _read_manifest(root / g) for g in groups}
    order = {g: [] for g in groups}          # group -> PDF names in order (for combined)
    todo = []                                # (job, key, outs, sample, work dir, pages)
    for job in jobs_in:
        label = f"{job.sid.replace('--', '/', 1)}.pdf"
        order[job.group].append(job)
        outs = [f.name for f in output_paths(Path(), job.name, job.meta)]
        try:
            key = input_key(job, engine, spec)
        except OSError as e:
            LOG.error(f"{label}: FAILED {e}")
            failed += 1
            continue
        prev = manifests[job.group].get(job.name) or {}
        if not latest and not force and all(f.exists() for f in output_paths(run_dir / job.group, job.name, job.meta)):
            LOG.info(f"{label}: already in {run_dir.name}, skipped (--force to redo)")
            skipped += 1
            continue
        if latest and not force and prev.get("key") == key and all(f.exists() for f in output_paths(root / job.group, job.name, job.meta)):
            LOG.info(f"{label}: unchanged since run {prev.get('run')}, skipped (--force to redo)")
            skipped += 1
            continue
        wd = run_dir / engine / job.sid
        try:
            src = job.pdf
            if job.meta.get("pages") is not None:
                src = subset_pdf(job.pdf, job.meta["pages"], wd / "subset.pdf")
            n_pages = pdf_pages(src)
        except Exception as e:  # bad meta / page range is per-PDF
            LOG.error(f"{label}: FAILED {type(e).__name__}: {e}", extra={"sample": job.sid})
            failed += 1
            continue
        todo.append((job, key, outs, dataset.Sample(job.sid, job.pdf.parent, src, None, job.meta),
                     wd, n_pages))

    # several PDFs at once: Audiveris of one overlaps homr of another (homr crops of all
    # of them share one worker pool); the longest first so the last one doesn't run alone
    n_jobs = max(1, int(jobs or cfg.get("transcribe_jobs", 2)))
    todo.sort(key=lambda j: -j[5])
    LOG.info(f"{len(todo)} PDFs to transcribe ({sum(j[5] for j in todo)} pages), "
             f"{min(n_jobs, len(todo) or 1)} at a time")
    t0 = time.perf_counter()

    def one(item):
        job, key, outs, sample, wd, n_pages = item
        label = f"{job.sid.replace('--', '/', 1)}.pdf"
        with logmod.context(sample.id):
            pages = f" (pages {sample.meta['pages']})" if sample.meta.get("pages") is not None else ""
            LOG.info(f"{label}{pages}: running {engine} on {n_pages} pages ...")
            r = eng.run(sample, wd)
            if r.error or r.output is None:
                LOG.error(f"{label}: FAILED {r.error}; see {wd}")
                return item, None
            split = r.extras.get("split_outputs") or {}
            if len(outs) > 1:
                if len(split) != len(outs):
                    LOG.error(f"{label}: FAILED engine {engine} wrote no separate "
                              f"{' / '.join(SPLIT_TYPES[sample.meta.get('type')])} files")
                    return item, None
                srcs = list(split.values())
            else:
                srcs = [r.output]
            took = f" in {r.stats.wall_s:.0f}s" if r.stats else ""
            msg = f"{label}: -> {', '.join(outs)}{took}"
            if "warning" in r.extras:
                LOG.warning(f"{msg} ({r.extras['warning']})")
            else:
                LOG.info(msg)
            return item, srcs

    done = 0
    changed: set[str] = set()
    with ThreadPoolExecutor(max_workers=n_jobs) as ex:
        for fut in as_completed([ex.submit(one, j) for j in todo]):
            try:
                (job, key, outs, _, wd, _), srcs = fut.result()
            except Exception as e:  # noqa: BLE001 - one PDF never stops the others
                LOG.error(f"transcription crashed: {type(e).__name__}: {e}", exc_info=True)
                failed += 1
                continue
            if srcs is None:
                failed += 1
                continue
            done += 1
            # the run keeps its own copy; the group folder holds the latest output
            for dest in (run_dir / job.group, root / job.group)[:2 if latest else 1]:
                for out, src in zip(output_paths(dest, job.name, job.meta), srcs):
                    out.parent.mkdir(parents=True, exist_ok=True)
                    # atomic: a crash never leaves a half-written output that a resume takes as done
                    part = out.with_name(out.name + ".part")
                    shutil.copyfile(src, part)
                    os.replace(part, out)
            if not latest:
                continue
            manifests[job.group][job.name] = {
                "key": key, "outputs": outs, "run": run_dir.name, "engine": engine,
                "code": code, "pdf": str(job.pdf), "pages": job.meta.get("pages"),
                "time": datetime.now().isoformat(timespec="seconds")}
            (root / job.group / MANIFEST).write_text(
                json.dumps(manifests[job.group], indent=1, ensure_ascii=False), encoding="utf-8")
            changed.add(job.group)
    LOG.info(f"done in {time.perf_counter() - t0:.0f}s: {done} written, {skipped} unchanged, "
             f"{failed} failed")
    if hasattr(eng, "reassemble"):
        for g in {job.group for job, *_ in todo}:
            for dest in (run_dir / g, root / g)[:2 if latest else 1]:
                share_marks(dest, order[g])
    if all_jobs:
        order = {g: [j for j in all_jobs if j.group == g] for g in groups}
    for g in groups if latest else ():
        files = [(Path(o).stem, root / g / o) for job in order[g]
                 for o in output_names(job.name, job.meta) if (root / g / o).exists()]
        if files and (g in changed or not (root / g / "combined.musicxml").exists()):
            with publishing(root / g, order[g][0].score_name):
                _combine(g, files, root / g, cfg, any(j.hide_empty for j in order[g]), order[g][0].layout)
    LOG.info(f"latest outputs in {root}/<{'song' if root.name != 'samples' else 'sample'}>/, "
             f"this run in {run_dir}")
    return failed


def share_marks(dest: Path, jobs: list[Job]) -> None:
    """Song-level repairs over all of a song's parts in `dest` (pipeline outputs): fermatas most
    parts have go onto the others; `plain` parts are left alone."""
    files = [(f, job.meta.get("plain")) for job in jobs
             for f in output_paths(dest, job.name, job.meta) if f.exists()]
    roots = [(f, musicxml.load(f), plain) for f, plain in files]
    parts = []
    for _, r, plain in roots:
        names = {sp.get("id"): sp.findtext("part-name") for sp in r.iterfind("part-list/score-part")}
        parts += [p for p in r.findall("part")
                  if not (plain is True or (plain and names.get(p.get("id")) in plain))]
    song_bars = next((j.meta.get("song_bars") for j in jobs), None)
    n = musicxml.share_fermatas(parts, song_bars)
    if n:
        LOG.info(f"{dest.name}: {n} fermatas copied from the other parts")
    # barlines: every part votes, `plainArticulation` ones too (the truths keep their barlines)
    books: dict[str, list] = {}
    for f, r, _ in roots:      # "PianoReduction - Voices" and "- Piano" are one book
        books.setdefault(f.stem.split(" - ")[0], []).extend(r.findall("part"))
    b = musicxml.share_barlines(list(books.values()), song_bars)
    LOG.info(f"{dest.name}: {b} double barlines / repeat signs after the vote")
    # R42 / R41: a dynamic / fermata / word only one book has in a bar where most books play is made up
    for kind, playing in (("dynamics", 4), ("fermata", 3), ("words", 4)):
        n = musicxml.drop_lone_marks(list(books.values()), kind, playing, song_bars)
        LOG.info(f"{dest.name}: {n} {kind} only one book has removed")
    order = next(((j.layout or {}).get("staff_order") for j in jobs), None) or []
    for f, r, _ in roots:
        if f.stem.endswith(" - Voices"):
            dedup_singers(r, order)
        musicxml.strip_internal_attrs(r)
        musicxml.write(r, f)


def dedup_singers(root, order: list[str]) -> None:
    """House rules for staves that sing together, from the top staff down: lyrics stay in the uppermost one, the men
    get marks only where they differ from it."""
    from .pipeline.assemble import MALE_VOICES
    men = re.compile(MALE_VOICES + r"| 2$", re.I)      # "All 2", "Voice 2": the lower staff of a choir without a label
    labels, _ = part_labels([""], [root])
    parts = root.findall("part")
    top_down = staff_order(labels, [0] * len(labels), order)
    names = [sp.findtext("part-name") or "" for sp in root.findall("part-list/score-part")]
    marks = sum(musicxml.dedup_sung_marks([parts[k] for k in top_down[:i]], parts[j])
                for i, j in enumerate(top_down) if men.search(names[j]))
    LOG.info(f"singers: {musicxml.dedup_lyrics([parts[i] for i in top_down])} syllables and {marks} of the men's marks "
             "are only in the staff above")


# truths (U2): every part "Hide if empty: always", empty staves hidden except in the first system
_HIDE_STYLE = {"hideEmptyStaves": "0", "dontHideStavesInFirstSystem": "1"}


def _edit_mscz(mscz: Path, mscx=None, mss=None) -> int:
    """Rewrite the .mscx / .mss text inside a .mscz with `mscx(text) -> (text, n)` / `mss(text) -> text`.
    Returns the mscx function's count."""
    with zipfile.ZipFile(mscz) as z:
        items = [(i, z.read(i)) for i in z.infolist()]
    n = 0
    out = []
    for info, data in items:
        if mscx and info.filename.endswith(".mscx"):
            text, n = mscx(data.decode("utf-8"))
            data = text.encode("utf-8")
        elif mss and info.filename.endswith(".mss"):
            data = mss(data.decode("utf-8")).encode("utf-8")
        out.append((info, data))
    tmp = mscz.with_suffix(".mscz.part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for info, data in out:
            z.writestr(info, data)
    os.replace(tmp, mscz)
    return n


def hide_empty_staves(mscz: Path) -> int:
    """Set <hideWhenEmpty>on</hideWhenEmpty> on every <Part> of the .mscz and the truths' style keys
    (MusicXML has no such setting). Returns the parts set."""
    def mscx(text):
        return re.subn(r"(<Part\b[^>]*>(?:(?!</Part>).)*?</trackName>)(?!\n[ \t]*<hideWhenEmpty>)(\n[ \t]*)",
                       r"\1\2<hideWhenEmpty>on</hideWhenEmpty>\2", text, flags=re.S)

    def mss(text):
        for k, v in _HIDE_STYLE.items():
            text, found = re.subn(rf"<{k}>[^<]*</{k}>", f"<{k}>{v}</{k}>", text)
            if not found:
                text = text.replace("</Style>", f"  <{k}>{v}</{k}>\n    </Style>", 1)
        return text
    return _edit_mscz(mscz, mscx, mss)


def written_c_keys(mscz: Path) -> int:
    """MuseScore 4.x imports a transposing staff written in C (<fifths>0 + <transpose>, Anastasia 5A
    clarinet / trumpet) without a key signature, so its concert key is C instead of the song's.
    Add the key the MusicXML meant to the first bar of every such staff. Returns the staves fixed."""
    def mscx(text):
        transp = []        # per staff, in order: the part's chromatic transposition
        for part in re.findall(r"<Part\b.*?</Part>", text, re.S):
            ch = re.search(r"<transposeChromatic>(-?\d+)</transposeChromatic>", part)
            transp += [int(ch.group(1)) if ch else 0] * len(re.findall(r"\n[ \t]*<Staff>", part))
        n = 0

        def fix(m):
            nonlocal n
            k = int(m.group(1)) - 1
            c = transp[k] if k < len(transp) else 0
            concert = (c * 7) % 12
            concert -= 12 if concert > 6 else 0
            first = re.search(r"<Measure>.*?</Measure>", m.group(2), re.S)
            if not concert or not first or "<KeySig" in first.group(0):
                return m.group(0)
            clef = re.search(r"(</Clef>)(\n[ \t]*)", m.group(2))
            if not clef or clef.start() > first.end():
                return m.group(0)
            n += 1
            ind = clef.group(2)
            key = (f"{ind}<KeySig>{ind}  <concertKey>{concert}</concertKey>{ind}  <actualKey>0</actualKey>"
                   f"{ind}  </KeySig>")
            body = m.group(2)[:clef.end(1)] + key + m.group(2)[clef.end(1):]
            return f'<Staff id="{m.group(1)}">{body}</Staff>'
        text = re.sub(r'<Staff id="(\d+)">(.*?)</Staff>', fix, text, flags=re.S)
        return text, n
    return _edit_mscz(mscz, mscx)


def _combine(group: str, files: list[tuple[str, Path]], dest: Path, cfg: dict, hide: bool = False,
             layout: dict | None = None) -> None:
    """Stack the group's latest files into dest/combined.musicxml (+ .mscz)."""
    exe = find_musescore(cfg.get("musescore_cli"))
    with logmod.context(group):
        try:
            combined = combine(files, dest / "combined.musicxml", layout)
        except Exception as e:  # noqa: BLE001 - the individual files are still there
            LOG.error(f"combine FAILED {type(e).__name__}: {e}", exc_info=True)
            return
        LOG.info(f"combined {len(files)} files -> {combined}")
        if not exe:
            LOG.warning("MuseScore CLI not found (set musescore_cli in bench.yaml); no .mscz written")
            return
        mscz = combined.with_suffix(".mscz")
        try:
            clean = to_mscz(combined, mscz, exe)
            hidden = hide_empty_staves(mscz) if hide else 0
            if keys := written_c_keys(mscz):
                LOG.info(f"{mscz.name}: key signature added to {keys} transposing staves written in C")
            if clean:
                LOG.info(f"-> {mscz.name} ({hidden} parts hide when empty)")
            else:
                LOG.warning(f"-> {mscz.name} (MuseScore flagged differing bar counts/lengths "
                            "between parts and filled them; saved with -f)")
        except Exception as e:  # noqa: BLE001
            LOG.error(f"{mscz.name} FAILED {type(e).__name__}: {e}")


SCORES_DIR = "all_musescore"      # results/<show>/all_musescore/: the newest score of every song in one folder


@contextmanager
def publishing(folder: Path, name: str | None):
    """Copy the combined.mscz the block writes into the song folder to SCORES_DIR/<name>.mscz. A file there that is
    not our last copy (corrected by hand) is kept under a dated name."""
    new = folder / "combined.mscz"
    target = folder.parent / SCORES_DIR / f"{name}.mscz"
    edited = target.exists() and not (new.exists() and filecmp.cmp(new, target, shallow=False))
    before = new.stat().st_mtime_ns if new.exists() else None
    yield
    if not name or not new.exists() or new.stat().st_mtime_ns == before:      # a sample; no MuseScore
        return
    target.parent.mkdir(exist_ok=True)
    if edited:
        kept = target.with_name(f"{name}.{time.strftime('%Y%m%d-%H%M%S')}.mscz")
        target.rename(kept)
        LOG.warning(f"{target.name} was changed by hand: kept as {kept.name}")
    shutil.copyfile(new, target)
    LOG.info(f"-> {target}")
    if (reviewed := target.with_name(f"{name}_aireview.mscz")).exists():
        LOG.info(f"{reviewed.name} is from an older score now: run review_song.py again")


def publish_run(cfg: dict, project: str, run: str, songs=None) -> None:
    """Make a reassembled and combined run the latest one: its files go into results/<show>/<song>/ and SCORES_DIR."""
    root, groups, jobs, _ = project_jobs(cfg, project, songs)
    for g in groups:
        src = root / "runs" / run / g
        if not (src / "combined.mscz").exists():
            LOG.error(f"{g}: no {src / 'combined.mscz'}, nothing published")
            continue
        with publishing(root / g, next(j.score_name for j in jobs if j.group == g)):
            for f in [*src.glob("*.musicxml"), *src.glob("*.mscz"), *src.glob(f"{VOTE_DIR}/*.musicxml")]:
                to = root / g / f.relative_to(src)
                to.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, to)


def combine_run(cfg: dict, project: str, run: str, songs=None) -> None:
    """Write combined.musicxml / .mscz into every song folder of results/<show>/runs/<run>/."""
    root, groups, jobs, _ = project_jobs(cfg, project, songs)
    for g in groups:
        d = root / "runs" / run / g
        files = [(Path(o).stem, d / o) for j in jobs if j.group == g
                 for o in output_names(j.name, j.meta) if (d / o).exists()]
        if files:
            _combine(g, files, d, cfg, any(j.hide_empty for j in jobs if j.group == g),
                     next(j.layout for j in jobs if j.group == g))


def reassemble_run(cfg: dict, project: str, songs, *, src_run: str, work_engine: str, dst_run: str,
                   engine: str, force: bool = False) -> int:
    """Re-run only the pipeline assembly (with `engine`'s bench.yaml options) on the work dirs of
    results/<show>/runs/<src_run>/<work_engine>/ and write the outputs into runs/<dst_run>/.
    Outputs already there are skipped unless `force` (resume). Returns the number of failed PDFs."""
    root, _, jobs, problems = project_jobs(cfg, project, songs)
    for p in problems:
        LOG.error(p)
    eng = config_mod.engines(cfg, [engine])[0]
    failed = 0
    for job in jobs:
        dest = root / "runs" / dst_run / job.group
        outs = output_paths(dest, job.name, job.meta)
        if not force and all(f.exists() for f in outs):
            continue
        wd = root / "runs" / src_run / work_engine / job.sid
        if not (wd / "audiveris").is_dir():
            LOG.error(f"{job.sid}: no work dir {wd}")
            failed += 1
            continue
        src = wd / "subset.pdf" if (wd / "subset.pdf").exists() else job.pdf
        t0 = time.perf_counter()
        try:
            score, _, files = eng.reassemble(dataset.Sample(job.sid, job.pdf.parent, src, None, job.meta), wd)
        except Exception as e:  # noqa: BLE001 - one PDF never stops the others
            LOG.error(f"{job.sid}: reassemble FAILED {type(e).__name__}: {e}", exc_info=True)
            failed += 1
            continue
        roots = list(files.values()) if len(outs) > 1 else [score]
        if len(roots) != len(outs):
            LOG.error(f"{job.sid}: {engine} gave {len(roots)} files for {len(outs)} outputs")
            failed += 1
            continue
        for out, r in zip(outs, roots):
            out.parent.mkdir(parents=True, exist_ok=True)
            musicxml.write(r, out.with_name(out.name + ".part"))
            os.replace(out.with_name(out.name + ".part"), out)
        LOG.info(f"{job.sid}: reassembled with {engine} in {time.perf_counter() - t0:.0f}s -> "
                 f"{', '.join(o.name for o in outs)}")
    for g in {job.group for job in jobs}:
        if (root / "runs" / dst_run / g).is_dir():
            share_marks(root / "runs" / dst_run / g, [j for j in jobs if j.group == g])
    return failed + len(problems)
