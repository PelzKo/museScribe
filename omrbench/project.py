"""A show transcribed song by song from the same full-book parts: one workbook + one show file.

  data/<show>/show.yaml     constants: meta block, per-part defaults, instrument library
  data/<show>/songs.xlsx    one sheet per song (sheet name = song id), one row per PDF
  data/<show>/pdfs/         the full-book PDFs (read in place, never copied)
  data/<show>/truth/        ground-truth MuseScore files, linked from the workbook

Song sheet layout (sheets whose name starts with "_" are ignored):

  A1 "title"  B1 <song title>
  A2 "truth"  B2 <truth file, relative to the show folder>   (optional; empty = no benchmark).
               Several files separated by ";" (single hand-corrected parts) are merged; a one-part
               file's part is then named after the text behind the last " - " ("#13 - Bass" -> Bass)
  A3 "unfinished"  B3 <truth part names not hand-corrected yet, "Voice 1, Drum Kit"> (optional;
               bench leaves them out until they are removed here)
  header row: file | pages | skip | instruments | extra | truth | plainArticulation | plainText | notes
  file         PDF stem in pdfs/ (e.g. "Reed 1")
  pages        "11-16"; empty = part not in this song
  skip         systems to leave out, "1-3" or "1,4" -> skip_systems: [1, 2, 3]
  instruments  "Clarinet, Flute": looked up in the instrument library. Several on a
               non-drums part -> split_instruments (show.yaml `doublings: one_part` -> doubling:
               one part with instrument changes); a single one only adds its transpose.
               "Triangle (lower_staff)": keys in brackets for this song only.
  extra        raw YAML keys, "chord_names: false, lyrics: true"; "lyrics: null" leaves out a
               part default (the engine's own default applies)
  truth        part name(s) in the truth score this row is compared with (optional column)
  plainArticulation  "x": the row's parts get notes, ties, dots, tuplets and tremolos only (no articulations,
               dynamics, hairpins, slurs, fermatas, tempo / expression text; musicxml.strip_marks),
               in the output and in the truth it is scored against. A piano reduction lists truth
               part names and / or voice labels instead ("Männer, Men"): listed labels and labels
               mapped only to listed truth parts get it. (optional column; was `plain` before 2026-11-01)
  plainText    not used any more: shared lyrics stay in the uppermost singer of every song (transcribe.dedup_singers)
  notes        ignored

  A4.. "time" <printed bar: time, ...> "1: 4/4, 68: 2/4, 69: 4/4" (optional; lettered bars "72A: 3/4",
               pickup "0: 1/4"); "key" the same with concert fifths "1: 0, 54: -5"; "bars" the
               expected bar count; "letters" the lettered bars of the song "131A, 132C, 148A-C" (bars added
               in a revision; a cut to "132C" skips 132A / B). Passed to every part as meta song_time /
               song_key / song_bars / song_letters.

Every key/value row above the header (column A = key) is a song setting; `title`, `truth`,
`unfinished`, `time`, `key`, `bars` and `letters` are used. Nothing is generated on disk: `load` builds every part's meta in memory,
`check` validates the workbook and shows what each part resolves to.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import yaml

HEADER = ["file", "pages", "skip", "instruments", "extra", "truth", "plainarticulation", "plaintext", "notes"]
KEY_ORDER = ["pages", "type", "source", "transpose", "keep_staves", "skip_systems",
             "split_instruments", "doubling"]
SHOW_FILE = "show.yaml"


@dataclass
class Part:
    song: str
    name: str                  # PDF stem in pdfs/
    pdf: Path
    meta: dict                 # show meta + part meta (part keys win)
    truth: list[str] = field(default_factory=list)   # truth part name(s)
    instruments: list[str] = field(default_factory=list)
    plain: list[str] = field(default_factory=list)   # truth parts scored without marks (`plain`)


@dataclass
class Song:
    id: str
    title: str
    truth: Path | None
    parts: list[Part]
    errors: list[str] = field(default_factory=list)   # rows that could not be resolved
    unfinished: list[str] = field(default_factory=list)   # truth parts not hand-corrected yet
    truth_files: list[Path] = field(default_factory=list)   # all of B2; `truth` is the first

    @property
    def score_name(self) -> str:
        """File name of the song's score without the ending: 4A, 'Underscore after "A rumor in St. Petersburg"'
        -> 04a_Underscore_after_A_rumor_in_St_Petersburg."""
        number, letter = re.match(r"(\d*)(.*)", self.id).groups()
        words = re.sub(r"\W+", "_", re.sub(r"['’‘`\".“”„]", "", self.title)).strip("_")
        return "_".join(x for x in (number.zfill(2) + letter.lower(), words) if x)


@dataclass
class Project:
    name: str
    dir: Path
    show: dict
    workbook: Path
    pdfs: Path
    songs: dict[str, Song]

    def select(self, songs: list[str] | None) -> tuple[list[Song], list[str]]:
        """Songs in sheet order (all if `songs` is empty), and the requested ids with no sheet."""
        missing = [s for s in songs or [] if s not in self.songs]
        return [s for k, s in self.songs.items() if not songs or k in songs], missing


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, (datetime, date)):
        raise ValueError(f"cell {v!r} was turned into a date by Excel; format the column as Text")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def expand_range(spec: str) -> list[int]:
    """"1-3,7" -> [1, 2, 3, 7]."""
    out: list[int] = []
    for item in (x.strip() for x in spec.split(",")):
        if item:
            lo, _, hi = item.partition("-")
            out.extend(range(int(lo), int(hi or lo) + 1))
    return sorted(set(out))


def _fmt(s: str, ctx: dict):
    return s.format(**ctx) if isinstance(s, str) else s


def split_instruments_cell(cell: str) -> list[tuple[str, dict]]:
    """"Timpani, Triangle (lower_staff)" -> [("Timpani", {}), ("Triangle", {"lower_staff": True})].

    Brackets hold YAML keys for this song only; a bare key means true."""
    out = []
    for m in re.finditer(r"\s*([^,(]+?)\s*(?:\(([^)]*)\))?\s*(?:,|$)", cell):
        if not m.group(1):
            continue
        keys = yaml.safe_load("{" + m.group(2) + "}") if m.group(2) else {}
        out.append((m.group(1), {k: True if v is None else v for k, v in keys.items()}))
    return out


def _instrument(name: str, library: dict, own: dict | None = None):
    extra = {**(library.get(name) or {}), **(own or {})}
    return {"name": name, **extra} if extra else name


def part_meta(row: dict, show: dict, ctx: dict) -> dict:
    name = row["file"]
    meta = {"pages": row["pages"]}
    meta.update({k: _fmt(v, ctx) for k, v in (show.get("parts", {}).get(name) or {}).items()})
    if row["skip"]:
        meta["skip_systems"] = expand_range(row["skip"])
    entries = split_instruments_cell(row["instruments"])
    extra = yaml.safe_load("{" + row["extra"].replace("\n", ", ") + "}") if row["extra"] else {}
    library = show.get("instruments", {})
    drums = (extra.get("type") or meta.get("type")) == "drums"
    if any(own.get("lower_staff") for _, own in entries):
        # the sheet names this song's lower-staff instrument: it replaces the library's
        library = {k: {f: v for f, v in (x or {}).items() if f != "lower_staff"}
                   for k, x in library.items()}
    if len(entries) == 1 and not drums:
        name, own = entries[0]
        played = {**(library.get(name) or {}), **own}
        if t := played.get("transpose"):
            meta["transpose"] = t
        if played.get("german") and "german" in meta:      # a song on tenor sax only: not the book's usual clarinet
            meta.update({k: played[k] for k in ("german", "sound", "ms_name") if k in played})
    elif entries:
        meta["instruments"] = [_instrument(n, library, own) for n, own in entries]
        if not drums and not extra.get("doubling"):
            # show-wide `doublings: one_part` keeps a doubling book in one part (Ghost truths)
            meta["doubling" if show.get("doublings") == "one_part" else "split_instruments"] = True
    if entries and not drums and "sound" not in meta and \
            (snd := {**(library.get(entries[0][0]) or {}), **entries[0][1]}.get("sound")):
        meta["sound"] = snd     # the first instrument, unless the book has its own; split parts go by name
    if entries and not drums and "german" not in meta and \
            (g := {**(library.get(entries[0][0]) or {}), **entries[0][1]}.get("german")):
        meta["german"] = g
    # U10: "Flöte {n}" takes the book's number (Reed 2 -> Flöte 2)
    num = m.group() if (m := re.search(r"\d+$", row["file"])) else ""
    for d in [meta, *(i for i in meta.get("instruments") or [] if isinstance(i, dict))]:
        if isinstance(d.get("german"), str):
            d["german"] = d["german"].format(n=num).strip()
    meta.update(extra)
    meta = {k: v for k, v in meta.items() if v is not None}  # "lyrics: null" drops a part default
    order = KEY_ORDER + [k for k in meta if k not in KEY_ORDER and k != "instruments"] + ["instruments"]
    return {k: meta[k] for k in sorted(meta, key=order.index)}


def dump(meta: dict, header: str = "") -> str:
    """Top level in block style, values (instrument entries too) in flow style."""
    def flow(v) -> str:
        return yaml.safe_dump(v, default_flow_style=True, width=10**9, sort_keys=False).strip() \
            .removesuffix("\n...").removesuffix("...").strip()

    lines = [header] if header else []
    for k, v in meta.items():
        if isinstance(v, list) and any(isinstance(x, dict) for x in v):
            lines.append(f"{k}:")
            lines.extend(f"  - {flow(x)}" for x in v)
        elif k == "pages":
            lines.append(f'pages: "{v}"')
        else:
            lines.append(f"{k}: {flow(v)}")
    return "\n".join(lines) + "\n"


def read_workbook(path: Path) -> dict[str, dict]:
    """{song: {"settings": {key: value}, "rows": [row dict]}} in sheet order."""
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    songs = {}
    for ws in wb.worksheets:
        if ws.title.startswith("_"):
            continue
        rows = list(ws.iter_rows(values_only=True))
        hdr_i = next((i for i, r in enumerate(rows) if r and _cell(r[0]).lower() == "file"), None)
        if hdr_i is None:
            raise ValueError(f"sheet '{ws.title}': no header row starting with 'file'")
        settings = {_cell(r[0]).lower(): _cell(r[1]) if len(r) > 1 else ""
                    for r in rows[:hdr_i] if r and _cell(r[0])}
        cols = [_cell(c).lower() for c in rows[hdr_i]]
        out = []
        for r in rows[hdr_i + 1:]:
            try:
                row = {h: _cell(r[cols.index(h)]) if h in cols and cols.index(h) < len(r) else ""
                       for h in HEADER}
            except ValueError as e:
                raise ValueError(f"sheet '{ws.title}', row {_cell(r[0])!r}: {e}") from None
            if row["file"]:
                out.append(row)
        songs[ws.title] = {"settings": settings, "rows": out}
    return songs


BAR_LABEL = re.compile(r"^(\d+)([A-Z]?)$")


def bar_map(spec: str) -> list[tuple[int, str, str]]:
    """"1: 4/4, 72A: 3/4" -> [(1, "", "4/4"), (72, "A", "3/4")] in bar order."""
    out = []
    for item in filter(None, (x.strip() for x in str(spec).split(","))):
        label, _, value = item.partition(":")
        m = BAR_LABEL.match(label.strip().upper())
        if not m or not value.strip():
            raise ValueError(f"bad bar entry {item!r} (want 'bar: value', e.g. '68: 2/4')")
        out.append((int(m.group(1)), m.group(2), value.strip()))
    return sorted(out)


def letter_list(spec: str) -> list[tuple[int, str]]:
    """"131A, 132C, 148A-C" -> [(131, "A"), (132, "C"), (148, "A"), (148, "B"), (148, "C")]."""
    out = []
    for item in filter(None, (x.strip().upper() for x in str(spec).split(","))):
        m = re.fullmatch(r"(\d+)([A-Z])(?:-([A-Z]))?", item)
        if not m:
            raise ValueError(f"bad lettered bar {item!r} (want e.g. '131A' or '148A-C')")
        out += [(int(m.group(1)), chr(c)) for c in range(ord(m.group(2)), ord(m.group(3) or m.group(2)) + 1)]
    return sorted(out)


def bar_labels(settings: dict, n: int) -> list[str]:
    """The printed number of each of the n output bars, from the sheet's `letters` and `time` rows: "0" = pickup bar,
    "72A" = lettered bar. Only bars with a plain number are counted in the score (house rule, user 2026-12-25)."""
    extra: dict[int, list[str]] = {}
    for num, letter in letter_list(settings.get("letters") or ""):
        extra.setdefault(num, []).append(f"{num}{letter}")
    out = ["0"] if any(b == 0 and not c for b, c, _ in bar_map(settings.get("time") or "")) else []
    out += extra.get(0, [])
    k = 0
    while len(out) < n:
        k += 1
        out += [str(k), *extra.get(k, [])]
    return out[:n]


def find(data_dir: Path, name: str) -> Path | None:
    """The show folder for a name ("anastasia") or a path (folder or its show.yaml)."""
    for p in (Path(name), Path(data_dir) / name):
        if p.is_file() and p.name == SHOW_FILE:
            return p.parent
        if (p / SHOW_FILE).is_file():
            return p
    return None


def projects(data_dir: Path) -> list[Path]:
    return sorted(p for p in Path(data_dir).iterdir() if (p / SHOW_FILE).is_file()) \
        if Path(data_dir).is_dir() else []


def load(folder: Path) -> Project:
    folder = Path(folder).resolve()
    show = yaml.safe_load((folder / SHOW_FILE).read_text(encoding="utf-8")) or {}
    pdfs = folder / show.get("pdfs", "pdfs")
    workbook = folder / show.get("workbook", "songs.xlsx")
    songs = {}
    for sid, sheet in read_workbook(workbook).items():
        st = sheet["settings"]
        ctx = {"song": sid, "title": st.get("title", "")}
        folder_meta = {k: _fmt(v, ctx) for k, v in (show.get("meta") or {}).items()}
        folder_meta.update({f"song_{k}": st[k] for k in ("time", "key", "bars", "letters") if st.get(k)})
        tfiles = [folder / x.strip() for x in st.get("truth", "").split(";") if x.strip()]
        song = Song(sid, ctx["title"], tfiles[0] if tfiles else None, [],
                    unfinished=[x.strip() for x in st.get("unfinished", "").split(",") if x.strip()],
                    truth_files=tfiles)
        for row in sheet["rows"]:
            if not row["pages"]:
                continue
            try:
                meta = {**folder_meta, **part_meta(row, show, ctx)}
                if meta.get("type") == "drums":
                    meta["show"] = folder.name     # the pipeline looks up the show's drum legend
                if show.get("full_score"):
                    meta["full_score"] = {"song": sid, "book": row["file"], "cfg": show["full_score"]}
            except Exception as e:  # noqa: BLE001 - one bad row never hides the others
                song.errors.append(f"{row['file']}: {type(e).__name__}: {e}")
                continue
            part = Part(sid, row["file"], pdfs / f"{row['file']}.pdf", meta,
                        [x.strip() for x in row["truth"].split(",") if x.strip()],
                        [n for n, _ in split_instruments_cell(row["instruments"])])
            if row["plainarticulation"]:
                plain_row(part, row["plainarticulation"])
            song.parts.append(part)
        songs[sid] = song
    return Project(folder.name, folder, show, workbook, pdfs, songs)


def truth_names(part: Part) -> list[str]:
    """The truth part names a row's `truth` cell refers to ("Out=Truth" -> Truth; "-" = none)."""
    names = [e.partition("=")[2].strip() if "=" in e else e.strip() for e in part.truth]
    return [n for n in names if n and n != "-"]


def plain_row(part: Part, cell: str) -> None:
    """`plainArticulation` cell -> meta plain (True, or the output part names it applies to) + part.plain."""
    if cell.lower() in ("x", "yes", "true", "1"):
        part.meta["plain"], part.plain = True, truth_names(part)
        return
    part.plain = [x.strip() for x in cell.split(",") if x.strip()]
    targets: dict[str, set[str]] = {}
    for e in part.truth:
        out, _, t = e.partition("=")
        targets.setdefault(out.strip(), set()).add(t.strip())
    # a voice label mapped only to listed truth parts, or listed itself (songs without a truth)
    part.meta["plain"] = [o for o, ts in targets.items() if o in part.plain or ts <= set(part.plain)] \
        + [n for n in part.plain if n not in targets]


def _suggest_truth(proj: Project, part: Part, tparts: dict[str, int]) -> str | None:
    """A `truth` cell for a row without one: the cell the same PDF has in another song if all its
    names are in this truth score, else the truth part names closest to the row's name /
    instruments (truth parts with notes only)."""
    import difflib

    names = {" ".join(n.lower().split()): n for n, c in tparts.items() if c}
    for other in proj.songs.values():
        for p in other.parts:
            if p.name == part.name and p.truth and all(
                    n == "-" or " ".join(n.lower().split()) in names for n in truth_names(p)):
                return ", ".join(p.truth)

    def close(word: str) -> str:
        hit = difflib.get_close_matches(word.lower(), list(names), n=1, cutoff=0.5)
        return names[hit[0]] if hit else "-"
    picks = [close(i) for i in part.instruments] if len(part.instruments) > 1 else [close(part.name)]
    return ", ".join(picks) if any(p != "-" for p in picks) else None


def check(proj: Project, songs_only: list[str] | None = None, verbose: bool = False,
          export: Path | None = None, truth_cache: Path | None = None,
          musescore: str | None = None) -> int:
    """Validate the workbook and print what every part resolves to; return the problem count.

    export: also write <dir>/<song>/<part>.yaml files (for inspection only).
    truth_cache: where truth scores are converted to (results/cache); the `truth` names are
    then checked against the score's part names."""
    from .rasterize import pdf_pages
    from .transcribe import parse_pages

    songs, missing = proj.select(songs_only)
    problems = 0

    def problem(msg: str):
        nonlocal problems
        problems += 1
        print(f"  {msg}")

    library = proj.show.get("instruments") or {}
    page_counts: dict[Path, int] = {}
    for song in songs:
        truth = f"   truth: {song.truth.name}" if song.truth else ""
        print(f"{proj.name} {song.id}  ({song.title}){truth}")
        tparts: dict[str, int] | None = None   # truth part name -> note count
        if gone := [f for f in song.truth_files if not f.exists()]:
            problem(f"ERROR    truth file {', '.join(map(str, gone))} missing")
        elif song.truth and truth_cache is not None:
            from . import truth as truth_mod
            from .metrics import notef1
            try:
                troot = truth_mod.load(song.truth_files, truth_cache, musescore)
                tparts = {n: len(notef1.notes(p)) for n, p in truth_mod.parts(troot)}
            except Exception as e:  # noqa: BLE001
                problem(f"ERROR    truth file {song.truth.name}: {e}")
        for e in song.errors:
            problem(f"ERROR    {e}")
        meta0 = song.parts[0].meta if song.parts else {}
        for k in ("song_time", "song_key"):
            if k in meta0:
                try:
                    for _, _, v in bar_map(meta0[k]):
                        if k == "song_time" and not re.fullmatch(r"\d+(\+\d+)*/\d+", v) \
                                or k == "song_key" and not re.fullmatch(r"-?[0-7]", v):
                            raise ValueError(f"bad value {v!r}")
                except ValueError as e:
                    problem(f"ERROR    {k[5:]}: {e}")
        if "song_letters" in meta0:
            try:
                letter_list(meta0["song_letters"])
            except ValueError as e:
                problem(f"ERROR    letters: {e}")
        if song.unfinished:
            print(f"  note     unfinished truth parts (not scored): {', '.join(song.unfinished)}")
            if tparts is not None:
                known_t = {" ".join(n.lower().split()) for n in tparts}
                for n in song.unfinished:
                    if " ".join(n.lower().split()) not in known_t:
                        problem(f"ERROR    unfinished: no part '{n}' in {song.truth.name}")
        for part in song.parts:
            if not part.pdf.exists():
                problem(f"ERROR    {part.name}: {part.pdf} missing")
                continue
            if part.pdf not in page_counts:
                page_counts[part.pdf] = pdf_pages(part.pdf)
            try:
                n = len(parse_pages(part.meta["pages"], page_counts[part.pdf]))
            except ValueError as e:
                problem(f"ERROR    {part.name}: {e} (PDF has {page_counts[part.pdf]} pages)")
                continue
            unknown = [i for i in part.instruments if i not in library]
            if song.truth and not part.truth:
                hint = _suggest_truth(proj, part, tparts) if tparts else None
                problem(f"WARN     {part.name}: no `truth` part name (not benchmarked)"
                        + (f"; suggest: {hint}" if hint else ""))
            if tparts is not None:
                known = {" ".join(n.lower().split()) for n in tparts}
                for tn in truth_names(part):
                    if " ".join(tn.lower().split()) not in known:
                        problem(f"ERROR    {part.name}: no part '{tn}' in {song.truth.name}")
            info = f"{n:>2} pages ({part.meta['pages']})"
            if part.instruments:
                info += f"  [{', '.join(part.instruments)}]"
            if unknown:   # fine for instruments in C; a typo would lose its transposition
                info += f"  (not in show.yaml: {', '.join(unknown)})"
            if part.truth:
                info += f"  -> truth {', '.join(part.truth)}"
            print(f"  {part.name:<18} {info}")
            if verbose:
                for ln in dump(part.meta).splitlines():
                    print(f"      {ln}")
            if export:
                out = export / song.id / f"{part.name}.yaml"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(dump(part.meta, f"# from {proj.workbook.name}, sheet '{song.id}'"),
                               encoding="utf-8")
        if tparts is not None:
            named = {" ".join(n.lower().split()) for p in song.parts for n in truth_names(p)}
            named |= {" ".join(n.lower().split()) for n in song.unfinished}
            if rest := [f"{n} ({c})" for n, c in tparts.items()
                        if c and " ".join(n.lower().split()) not in named]:
                print(f"  note     truth parts with notes no row names (notes): {', '.join(rest)}")
    if missing:
        problem(f"WARN no sheet for: {', '.join(missing)}")
    if export:
        print(f"part yamls written to {export}")
    return problems

