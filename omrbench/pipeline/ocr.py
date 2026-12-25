"""Second OCR pass for bar numbers, ranges, multi-rest counts and cut marks.

Audiveris' text recognition misses whole pages of bar numbers now and then ("230-237"
under a rest, "[to] 194"), and without them the bars can't be lined up. Here Tesseract
reads strips above and below every staff (the rest of the page masked white, one call
per page); tokens that look like bar evidence are added as text atoms where Audiveris
has no text, so text.classify treats them like its own.

Vector pages (pdfkind) have the exact words in the PDF text layer: those are read from the
same strips instead of running Tesseract.

The Tesseract binary is the one bundled in Audiveris' jars (extracted once into
$OMRBENCH_HOME/tools/tesseract); a `tesseract` on PATH is used if there is one. Without a
native Audiveris, the jars and tessdata are copied out of the Audiveris image first.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import subprocess
import zipfile
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby
from pathlib import Path

from PIL import Image

from .. import log as logmod
from .layout import Page, Text

LOG = logmod.get("ocr")

STRIP = 4.5             # interlines above / below a staff that are read
MIN_CONF = 30.0         # Tesseract word confidence (bar numbers score 90+, noise mostly < 30)
# what bar evidence looks like: 97, 15-17, 131A, [to], [to]97
KEEP = re.compile(r"^(\d{1,4}[A-E]?([-–—]\d{1,4}[A-E]?)?|\[?to\]?(\d{1,4}[A-E]?\]?)?)$", re.I)
DYNAMIC = re.compile(r"(p{1,3}|mp|mf|f{1,3}|sfz|sf|fp|sfp)")   # dynamics Audiveris misses on scans
_EDGE = re.compile(r"^[^\w\[]+|[^\w\]]+$")      # accents / slurs stuck to a number: "203>"


IMAGE_JARS = "/opt/audiveris-root/opt/audiveris/lib/app"


def _from_image(home: Path) -> None:
    """Copy the Tesseract/Leptonica jars and tessdata of the Audiveris image to
    tools/audiveris-image/ and tools/tessdata/ (Audiveris runs in its container)."""
    from .. import containers
    tag = containers.IMAGES["audiveris"][0]
    dest = home / "tools" / "audiveris-image" / "opt" / "audiveris" / "lib" / "app"
    try:
        names = subprocess.run(["docker", "run", "--rm", tag, "ls", IMAGE_JARS], capture_output=True,
                               text=True, timeout=120, check=True).stdout.split()
        cid = subprocess.run(["docker", "create", tag, "true"], capture_output=True, text=True,
                             timeout=120, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        LOG.debug(f"no tesseract from {tag}: {e}")
        return
    try:
        dest.mkdir(parents=True, exist_ok=True)
        for n in names:
            if n.startswith(("tesseract-", "leptonica-")) and n.endswith("-linux-x86_64.jar"):
                subprocess.run(["docker", "cp", f"{cid}:{IMAGE_JARS}/{n}", str(dest / n)], check=True,
                               capture_output=True, timeout=300)
        if not (home / "tools" / "tessdata").is_dir():
            subprocess.run(["docker", "cp", f"{cid}:/opt/tessdata", str(home / "tools" / "tessdata")],
                           check=True, capture_output=True, timeout=300)
        LOG.info(f"tesseract jars and tessdata copied from {tag} into {home / 'tools'}")
    except (OSError, subprocess.SubprocessError) as e:
        LOG.warning(f"copying tesseract from {tag} failed: {e}")
    finally:
        subprocess.run(["docker", "rm", cid], capture_output=True, timeout=120)


def find_tesseract(home: Path) -> tuple[str, dict] | None:
    """(executable, environment) or None if neither PATH nor Audiveris has one."""
    if not shutil.which("tesseract") and not (home / "tools" / "tesseract" / "tesseract").exists() \
            and not list((home / "tools").glob("audiveris*/opt/audiveris/lib/app/tesseract-*-linux-x86_64.jar")):
        _from_image(home)
    env = dict(os.environ)
    tessdata = home / "tools" / "tessdata"
    if tessdata.is_dir():
        env.setdefault("TESSDATA_PREFIX", str(tessdata))
    exe = shutil.which("tesseract")
    if exe:
        return exe, env
    tdir = home / "tools" / "tesseract"
    exe = tdir / "tesseract"
    if not exe.exists():
        jars = sorted((home / "tools").glob("audiveris*/opt/audiveris/lib/app/*-linux-x86_64.jar"))
        jars = [j for j in jars if j.name.startswith(("tesseract-", "leptonica-"))]
        if len(jars) < 2:
            return None
        tdir.mkdir(parents=True, exist_ok=True)
        for jar in jars:
            with zipfile.ZipFile(jar) as z:
                for name in z.namelist():
                    base = name.rsplit("/", 1)[-1]
                    if base == "tesseract" or ".so" in base:
                        (tdir / base).write_bytes(z.read(name))
        if not exe.exists():
            return None
        exe.chmod(0o755)
        LOG.debug(f"tesseract extracted from the Audiveris jars into {tdir}")
    env["LD_LIBRARY_PATH"] = str(tdir) + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    return str(exe), env


def _strips(page: Page) -> list[tuple[float, float, float, float]]:
    """(x0, y0, x1, y1) in page coordinates: the bands above and below every staff that are read."""
    out = []
    for sy in page.systems:
        if sy.skip:
            continue
        for st in sy.all_staves:
            il = st.interline
            for top, bot in ((st.top - STRIP * il, st.top - 0.1 * il),
                             (st.bottom + 0.1 * il, st.bottom + STRIP * il)):
                out.append((st.left - 4 * il, top, st.right + 2 * il, bot))
    return out


def _mask(page: Page, img_path: Path, out: Path) -> None:
    """The page with everything but the strips around the staves painted white."""
    with Image.open(img_path) as im0:
        im = im0.convert("L")
    sx = im.width / page.width if page.width else 1.0
    canvas = Image.new("L", im.size, 255)
    for x0, y0, x1, y1 in _strips(page):
        box = (max(0, int(x0 * sx)), max(0, int(y0 * sx)),
               min(im.width, int(x1 * sx)), min(im.height, int(y1 * sx)))
        if box[2] > box[0] and box[3] > box[1]:
            canvas.paste(im.crop(box), box[:2])
    canvas.save(out)


def _multirest_check(page: Page, img_path: Path):
    """multirest_below(x, w, bottom) in page coordinates: a multi-measure rest bar under a word."""
    with Image.open(img_path) as im0:
        im = im0.convert("L")
    sx = im.width / page.width if page.width else 1.0
    staves = sorted((st for sy in page.systems for st in sy.all_staves), key=lambda s: s.top)
    px = im.load()

    def multirest_below(x: float, w: float, bottom: float) -> bool:
        """A multi-measure rest bar (thick, on the middle line) under the word."""
        st = next((s for s in staves if s.top >= bottom - 0.5 * s.interline), None)
        if st is None or st.top - bottom > 1.5 * st.interline:
            return False
        il = st.interline
        mid = (st.top + st.bottom) / 2
        cx = x + w / 2
        y0, y1 = int((mid - 0.7 * il) * sx), int((mid + 0.7 * il) * sx)
        x0, x1 = int((cx - 1.5 * il) * sx), int((cx + 1.5 * il) * sx)
        if x0 < 0 or y0 < 0 or x1 >= im.width or y1 >= im.height:
            return False
        need = 0.45 * il * sx    # bar thickness: Ghost (Finale) multi-rests are ~0.5 il
        cols = sum(1 for xx in range(x0, x1) if sum(px[xx, yy] < 128 for yy in range(y0, y1)) >= need)
        return cols >= 0.8 * (x1 - x0)

    return multirest_below, sx


def _finish(page: Page, img_path: Path, raw: list[dict]) -> list[dict]:
    """Words in image pixels -> page coordinates, with the multi-rest flag."""
    multirest_below, sx = _multirest_check(page, img_path)
    words = []
    for r in raw:
        if r["conf"] < MIN_CONF:
            continue
        x, y, w, h = r["x"] / sx, r["y"] / sx, r["w"] / sx, r["h"] / sx
        words.append({"text": r["text"], "conf": r["conf"], "x": x, "y": y, "w": w, "h": h,
                      "multirest": multirest_below(x, w, y + h)})
    return words


def _tesseract(img: Path, tess: tuple[str, dict]) -> list[dict]:
    """Tesseract's words in image pixels."""
    exe, env = tess
    r = subprocess.run([exe, str(img), "stdout", "--psm", "11", "-l", "eng",
                        "-c", "tessedit_create_tsv=1"],
                       capture_output=True, text=True, env=env, timeout=300)
    words = []
    for row in csv.DictReader(io.StringIO(r.stdout), delimiter="\t", quoting=csv.QUOTE_NONE):
        try:
            if row.get("level") != "5":
                continue
            words.append({"text": row["text"], "conf": float(row["conf"]), "x": int(row["left"]),
                          "y": int(row["top"]), "w": int(row["width"]), "h": int(row["height"])})
        except (KeyError, TypeError, ValueError):
            continue
    return words


def _read_page(page: Page, img_path: Path, tess: tuple[str, dict], tmp: Path) -> list[dict]:
    """Words read in the strips around the staves, in page coordinates."""
    _mask(page, img_path, tmp)
    raw = _tesseract(tmp, tess)
    tmp.unlink(missing_ok=True)
    return _finish(page, img_path, raw)


def _text_layer(page: Page, pdf_page) -> list[dict]:
    """Words of a vector PDF page's text layer that lie in the strips, in page coordinates.

    shortcut: digits drawn as music-font glyphs (SMuFL multi-rest / time-signature digits) are not
    in the text layer; map SMuFL digits if vector scores lose multi-rest counts. The multirest
    flag is set from the page image in read_pages.
    """
    sx = page.width / pdf_page.rect.width if pdf_page.rect.width else 1.0
    strips = _strips(page)
    words = []

    def add(chars: list[dict], size: float) -> None:
        if not chars:
            return
        # glyph box, not the line box: digits are ~0.7 font size tall above the baseline
        h = 0.7 * size * sx
        x, y = chars[0]["bbox"][0] * sx, chars[0]["origin"][1] * sx - h
        w = chars[-1]["bbox"][2] * sx - x
        if any(a <= x + w / 2 <= c and b <= y + h / 2 <= d for a, b, c, d in strips):
            words.append({"text": "".join(ch["c"] for ch in chars), "conf": 100.0,
                          "x": x, "y": y, "w": w, "h": h, "multirest": False})

    for block in pdf_page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                cur: list[dict] = []
                for ch in span["chars"]:
                    if ch["c"].isspace():
                        add(cur, span["size"])
                        cur = []
                    else:
                        cur.append(ch)
                add(cur, span["size"])
    return words


MUSIC_FONT = re.compile(r"Engraver|Maestro|Opus|Petrucci|Sonata", re.I)


CHORD = re.compile(r"(\(?[A-G] ?[#b]?( ?(m|maj|sus|add|dim|aug|alt|no|\d+))*\.?\d*( ?/ ?[A-G]?)?[ )]*)+", re.I)


def exact_words(page: Page, pdf_page) -> int:
    """The words Audiveris read on a vector page, as the PDF writes them ("Then ON to 111.127" is "m.127"), and the
    playing hints it missed ("rit.", "to TENOR SAX"). Lyrics and chord symbols have readers of their own. Returns the
    number of words that changed."""
    sx = page.width / pdf_page.rect.width if pdf_page.rect.width else 1.0
    staves = [(st, sy) for sy in page.systems for st in sy.all_staves]
    words, hints = [], []      # [x, right, middle, height, text]; the lines that may be a hint, as such words
    for block in pdf_page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            spans = [sp for sp in line["spans"] if not MUSIC_FONT.search(sp["font"])]
            chars = [(ch, sp["size"] * sx) for sp in spans for ch in sp["chars"]]
            first = len(words)
            for space, run in groupby(chars, key=lambda c: c[0]["c"].isspace()):
                run = list(run)
                if not space:
                    h = .7 * run[0][1]
                    words.append([run[0][0]["bbox"][0] * sx, run[-1][0]["bbox"][2] * sx, run[0][0]["origin"][1] * sx - h / 2, h,
                                  "".join(c["c"] for c, _ in run)])
            text = " ".join(w[4] for w in words[first:])
            if staves and re.search(r"[^\W\d_]{3}|^to |H\.", text) and not CHORD.fullmatch(text):
                size, font = spans[0]["size"], spans[0]["font"]
                st, sy = min(staves, key=lambda q: abs((q[0].top + q[0].bottom) / 2 - words[first][2]))
                strong = "Bold" in font or "Italic" in font
                if "Times" in font and words[first][0] > st.left - st.interline and size < 13 \
                        and (size > 9.5 and strong if sy.piano_group is not None else size > 7.5):
                    hints.append((words[first:], ("B" if "Bold" in font else "") + ("I" if "Italic" in font else "") + "S-0"))
    sets: list[tuple[list, list]] = []      # words and atoms that lie on each other
    for a in sorted((t for t in page.texts if t.role != "Lyrics" and t.kind != "syllable"), key=lambda t: t.x):
        on = [w for w in words if abs(w[2] - a.y - a.h / 2) < .6 * max(w[3], a.h)
              and (w[0] <= a.x + a.w / 2 <= w[1] or a.x <= (w[0] + w[1]) / 2 <= a.x + a.w)]
        if on:
            old = next((s for s in sets if any(w is v for w in on for v in s[0])), None)
            if old is None:
                sets.append((on, [a]))
            else:
                old[0].extend(w for w in on if not any(w is v for v in old[0]))
                old[1].append(a)
    changed, old = 0, list(page.texts)
    for line, font in hints:
        if not any(_overlaps(a, w[0], w[2] - w[3] / 2, w[1] - w[0], w[3]) for a in old for w in line):
            page.texts += [Text(page.number, 0, x, y - h / 2, r - x, h, t, "word", "Direction", 0, font) for x, r, y, h, t in line]
            changed += len(line)
    read = [a for _, atoms in sets for a in atoms]
    for x, r, y, h, t in words:         # the note of "(♩ = 130)" read as a digit: "( = 8130)"
        near = [a for a in old if abs(a.y + a.h / 2 - y) < h and -2.5 * h < a.x + a.w / 2 - x < r - x + h
                and not any(a is b for b in read)] if t == "=" else []
        for a in near:
            page.texts.remove(a)
        if near and not any(a.value == "=" and abs(a.x - x) < h for a in page.texts):
            page.texts.append(Text(page.number, 0, x, y - h / 2, r - x, h, t, "word", near[0].role, near[0].line, near[0].font))
    for on, atoms in sets:
        on.sort(key=lambda w: w[0])
        if len(on) != len(atoms):
            on = [[on[0][0], max(w[1] for w in on), on[0][2], on[0][3], " ".join(w[4] for w in on)]]
            for a in atoms[1:]:
                page.texts.remove(a)
        for w, a in zip(on, atoms):
            if a.value != w[4]:
                changed += 1
                a.x, a.w, a.value = w[0], w[1] - w[0], w[4]
                a.kind = "number" if w[4].isdigit() else "word" if a.kind == "number" else a.kind
    return changed


def text_layer_pages(pages: list[Page], pdf: Path) -> dict[int, list[dict]]:
    """0-based page index -> text-layer words, for the vector pages of `pdf` (pages[i] is PDF page i)."""
    import pymupdf as fitz

    from ..pdfkind import classify_page
    from ..rasterize import FITZ_LOCK
    with FITZ_LOCK, fitz.open(pdf) as doc:
        vector = {i: p for i, p in enumerate(doc)
                  # no fonts = no text layer (scans): skips the costly classification
                  if i < len(pages) and p.get_fonts() and classify_page(p, i + 1).kind == "vector"}
        if n := sum(exact_words(pages[i], p) for i, p in vector.items()):
            LOG.info(f"text: {n} words as the PDF writes them")
        return {i: _text_layer(pages[i], p) for i, p in vector.items()}


# OCR engines other than Tesseract (component benchmark, PLAN.md section 7): image key, `ocr-words` engine
ENGINES = {"easyocr": "ocr", "doctr": "ocr", "paddle": "paddle"}
CPU_ONLY = {"paddle"}    # the paddle image has the CPU build of PaddlePaddle


def _engine_pages(pages: list[Page], images: list[Path], todo: list[int], cache: Path,
                  engine: str, device: str) -> None:
    """Read the masked pages `todo` with a container OCR engine (one call), cache as JSON."""
    from .. import containers
    cache = cache.resolve()     # mounted at its own path in the container
    if engine in CPU_ONLY:
        device = "cpu"
    masks = {i: cache / f"page{i + 1:02d}-mask.png" for i in todo}
    for i, m in masks.items():
        _mask(pages[i], images[i], m)
    out = cache / "words.json"
    st = containers.run_in_container(
        containers.IMAGES[ENGINES[engine]][0],
        ["ocr-words", "--engine", engine, "--out", str(out), "--device", device, *map(str, masks.values())],
        workdir=cache, log_path=cache / "ocr.log", gpu=device == "cuda",
        env={} if device == "cuda" else {"CUDA_VISIBLE_DEVICES": ""})
    raw = json.loads(out.read_text()) if out.exists() else {}
    if not raw:     # not cached: the next run retries
        LOG.warning(f"{engine} read nothing (exit {st.exit_code}); see {cache / 'ocr.log'}")
        for m in masks.values():
            m.unlink(missing_ok=True)
        return
    stats = json.loads((cache / "stats.json").read_text()) if (cache / "stats.json").exists() else {}
    for i, m in masks.items():
        if m.name in raw:       # a page the engine skipped is not cached: the next run retries it
            _write_json(cache / f"page{i + 1:02d}.json", _finish(pages[i], images[i], raw[m.name]))
        m.unlink(missing_ok=True)
    # runtime / memory of the OCR call, for the component report
    (cache / "run.json").write_text(json.dumps({"engine": engine, "pages": len(todo), **stats}))
    out.unlink(missing_ok=True)


def _write_json(f: Path, obj) -> None:
    """Cache files are reused as they are: never leave a half-written one (crash, power cut)."""
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj))
    tmp.replace(f)


def read_pages(pages: list[Page], images: list[Path], tess: tuple[str, dict] | None, cache: Path,
               jobs: int = 4, pdf: Path | None = None, engine: str = "tesseract",
               device: str = "cpu") -> list[list[dict]]:
    """Words per page; cached as JSON in `cache` (reassemble reuses them).

    With `pdf`, vector pages use the PDF text layer instead of the OCR (tess may then be None).
    engine: tesseract, or a container engine of ENGINES.
    """
    cache.mkdir(parents=True, exist_ok=True)
    vector = text_layer_pages(pages, pdf) if pdf is not None else {}
    if engine != "tesseract":
        todo = [i for i in range(min(len(pages), len(images)))
                if i not in vector and not (cache / f"page{i + 1:02d}.json").exists()]
        if todo:
            _engine_pages(pages, images, todo, cache, engine, device)

    def one(i: int) -> list[dict]:
        if i in vector:
            if i < len(images):     # multi-rest counts in the text layer (Ghost parts): flag them
                below, _ = _multirest_check(pages[i], images[i])
                for w in vector[i]:
                    w["multirest"] = below(w["x"], w["w"], w["y"] + w["h"])
            return vector[i]
        f = cache / f"page{i + 1:02d}.json"
        if f.exists():
            return json.loads(f.read_text())
        if tess is None or i >= len(images) or engine != "tesseract":
            return []
        words = _read_page(pages[i], images[i], tess, cache / f"page{i + 1:02d}-mask.png")
        _write_json(f, words)
        return words

    with ThreadPoolExecutor(max(1, jobs)) as ex:
        return list(ex.map(one, range(len(pages))))


def _overlaps(a: Text, x: float, y: float, w: float, h: float) -> bool:
    return a.x < x + w and x < a.x + a.w and a.y < y + h and y < a.y + a.h


def _covers(a: Text, x: float, y: float, w: float, h: float) -> bool:
    """Audiveris text `a` covers at least half of the word's box (it read that word already). Not
    any overlap: a tempo text just above a multi-rest count touches the count's box."""
    ix = min(a.x + a.w, x + w) - max(a.x, x)
    iy = min(a.y + a.h, y + h) - max(a.y, y)
    return ix > 0 and iy > 0 and ix * iy >= 0.5 * w * h


# small italics Audiveris often misses ("plzz", "p1zz": the i of pizz.)
PLAYING = re.compile(r"p[il1]zz|arco|mute|open", re.I)


def supplement(page: Page, words: list[dict]) -> int:
    """Add the bar-evidence words, dynamics and playing words that no Audiveris text covers. Returns the number added."""
    added = 0
    old = list(page.texts)
    for wd in words:
        t = _EDGE.sub("", wd["text"].strip())
        dyn = DYNAMIC.fullmatch(t) and wd["conf"] >= 50
        play = PLAYING.fullmatch(t) and wd["conf"] >= 50
        if not dyn and not play and (not t or not KEEP.match(t) or not re.search(r"\d|to", t, re.I)):
            continue
        x, y, w, h = wd["x"], wd["y"], wd["w"], wd["h"]
        st = min((s for sy in page.systems for s in sy.all_staves),
                 key=lambda s: abs((s.top + s.bottom) / 2 - (y + h / 2)), default=None)
        il = st.interline if st else 20.0
        if not 0.6 * il <= h <= 3.5 * il:
            continue        # specks, or a note stem read as "1"
        if len(t) == 1 and wd["conf"] < 80 and not dyn:
            continue        # lone digits are mostly note heads, fingerings, tuplet marks
        if h > 1.8 * il and not wd.get("multirest") and not dyn:
            continue        # count-sized but no multi-rest under it: notes read as digits
        # Audiveris read it already. A multi-rest count: an overlapping text with the same number,
        # or one that mostly covers it; a tempo text ("c. 130)") just above it touches its box (Ghost)
        digits = re.sub(r"\D", "", t)
        # a playing word is only covered by a text that reads the same way, not by a garbled one
        cover = [a for a in old if PLAYING.fullmatch(_EDGE.sub("", a.value))] if play else old
        if any(_overlaps(a, x, y, w, h) and (not wd.get("multirest") or re.sub(r"\D", "", a.value) == digits
                                             or _covers(a, x, y, w, h)) for a in cover):
            continue
        kind = "number" if t.isdigit() else "word"
        page.texts.append(Text(page.number, 0, x, y, w, h, t, kind, role="", font="ocr"))
        added += 1
    return added
