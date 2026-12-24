"""Audiveris batch CLI.

Variants are configured in bench.yaml. With `use_metadata: true` the sample's
meta.yaml drives processing switches (drums, OCR languages, ...), as proposed in
section 7 of the research notes.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pymupdf

from .. import log as logmod
from .. import musicxml
from .. import containers
from ..dataset import Sample
from ..rasterize import FITZ_LOCK, pdf_pages
from .base import Engine, EngineResult

SWITCH = "org.audiveris.omr.sheet.ProcessingSwitches."
LANG = "org.audiveris.omr.text.Language.defaultSpecification"
# sheets of a book transcribed in parallel: ~2x faster, but Audiveris 5.11 has a race there
# ("this.parameters" is null NPEs) that drops symbols (an accent in a test) and kills some
# books; opt-in (parallel_sheets: true), a failed parallel run is redone serially
PARALLEL = "org.audiveris.omr.sheet.Book.processAllStubsInParallel"
LEGACY_SORT = "-Djava.util.Arrays.useLegacyMergeSort=true"

# meta.yaml boolean key -> Audiveris processing switch
META_SWITCHES = {
    "drums": "drumNotation",
    "one_line_percussion": "oneLineStaves",
    "small_heads": "smallHeads",
    "cross_heads": "crossHeads",
    "lyrics": "lyrics",
    "lyrics_above_staff": "lyricsAboveStaff",
    "articulations": "articulations",
    "implicit_tuplets": "implicitTuplets",
    "chord_names": "chordNames",
    "poor_input": "poorInputMode",
}


LOG = logmod.get("audiveris")
_LOG_LINE = re.compile(r"^(WARN|ERROR)\s+\[([^\]]*)\]\s+\S+\s+\d+\s+\|\s*(.*)$")


def report_log(log: Path) -> None:
    """Audiveris ERROR lines -> WARNING, its WARN lines -> DEBUG (deduplicated, counted)."""
    try:
        text = log.read_text(errors="replace")
    except OSError:
        return
    seen: Counter = Counter()
    first: dict[tuple[str, str], str] = {}
    for line in text.splitlines():
        m = _LOG_LINE.match(line.strip())
        if m:
            key = (m.group(1), m.group(3))
            seen[key] += 1
            first.setdefault(key, m.group(2))
    for (level, msg), n in seen.items():
        where = first[(level, msg)]
        more = f" (x{n})" if n > 1 else ""
        if level == "ERROR":
            LOG.warning(f"Audiveris error [{where}]: {msg}{more}")
        else:
            LOG.debug(f"Audiveris warning [{where}]: {msg}{more}")
    n_warn = sum(n for (lv, _), n in seen.items() if lv == "WARN")
    n_err = sum(n for (lv, _), n in seen.items() if lv == "ERROR")
    if n_warn or n_err:
        LOG.info(f"Audiveris log: {n_err} errors, {n_warn} warnings (details in {log})")


def _tilted(pdf: Path, sheet: int, degrees: float, dpi: int = 300) -> Path:
    """The PDF (same file name, so the same book name) with page `sheet` drawn as an image turned by `degrees`;
    0.15 degrees move the page corners by about 5 pixels, less than the margin of a crop."""
    out = pdf.parent / "tilted" / pdf.name
    out.parent.mkdir(exist_ok=True)
    with FITZ_LOCK, pymupdf.open(pdf) as doc:
        page = doc[sheet - 1]
        pix = page.get_pixmap(matrix=pymupdf.Matrix(dpi / 72, dpi / 72).prerotate(degrees), colorspace=pymupdf.csGRAY)
        rect, k = page.rect, 72 / dpi
        doc.delete_page(sheet - 1)
        doc.new_page(sheet - 1, width=rect.width, height=rect.height).insert_image(
            pymupdf.Rect(pix.x * k, pix.y * k, (pix.x + pix.width) * k, (pix.y + pix.height) * k), pixmap=pix)
        doc.save(out)
    return out


class Audiveris(Engine):
    kind = "audiveris"
    container_image = "audiveris"
    container_exe = "Audiveris"

    @property
    def exe(self) -> Path:
        return Path(self.cfg.get("exe") or self.home / "tools" / "audiveris")

    def env(self) -> dict:
        env = super().env()
        tess = self.home / "tools" / "tessdata"
        if tess.is_dir():
            env.setdefault("TESSDATA_PREFIX", str(tess))
        # Audiveris 5.11's stem comparator is not transitive: TimSort throws "Comparison
        # method violates its general contract!" on some sheets, which kills the whole
        # book ("Error in reaching step PAGE"); the legacy merge sort doesn't check
        opts = [env.get("JAVA_TOOL_OPTIONS") or os.environ.get("JAVA_TOOL_OPTIONS", "")]
        if LEGACY_SORT not in opts[0]:
            opts.append(LEGACY_SORT)
        env["JAVA_TOOL_OPTIONS"] = " ".join(o for o in opts if o)
        return env

    def check(self) -> tuple[bool, str]:
        if self.container:
            return containers.check_image(self.container)
        if not self.exe.exists():
            return False, f"not found: {self.exe} (run setup.sh)"
        try:
            out = subprocess.run([str(self.exe), "-batch", "-version"], capture_output=True,
                                 text=True, timeout=120, env={**__import__("os").environ, **self.env()})
            info = {}
            for line in (out.stdout + out.stderr).splitlines():
                if line.startswith("- ") and ":" in line:
                    k, v = line[2:].split(":", 1)
                    info[k.strip()] = v.strip()
            ver = info.get("Version", "?")
            ocr = info.get("OCR Engine", "")
            return True, f"{ver} ({ocr})" if ocr else ver
        except Exception as e:
            return False, str(e)

    def constants(self, sample: Sample, parallel: bool | None = None) -> dict[str, str]:
        consts: dict[str, str] = {}
        if self.cfg.get("parallel_sheets", False) if parallel is None else parallel:
            consts[PARALLEL] = "true"
        for k, v in (self.cfg.get("constants") or {}).items():
            consts[k] = str(v).lower() if isinstance(v, bool) else str(v)
        if self.cfg.get("use_metadata"):
            m = sample.meta
            if sample.score_type == "drums":
                consts[SWITCH + "drumNotation"] = "true"
            for key, sw in META_SWITCHES.items():
                if key in m:
                    consts[SWITCH + sw] = str(bool(m[key])).lower()
            langs = m.get("languages")
            if langs:
                consts[LANG] = "+".join(langs) if isinstance(langs, list) else str(langs)
            for k, v in (m.get("audiveris_constants") or {}).items():
                consts[k] = str(v).lower() if isinstance(v, bool) else str(v)
        return consts

    def _cmd(self, sample: Sample, src: Path, out_dir: Path, sheet: int | None = None,
             parallel: bool | None = None) -> list:
        # no -save: the .omr is written anyway, and -save makes Audiveris 5.11 reload
        # stored sheets before export, which can crash (RunTable.afterUnmarshal NPE)
        cmd = [self.exe, "-batch", "-transcribe", "-export", "-output", out_dir]
        if sheet is not None:
            cmd += ["-sheets", str(sheet)]
        for k, v in self.constants(sample, parallel).items():
            cmd += ["-constant", f"{k}={v}"]
        cmd += self.cfg.get("extra_args") or []
        return cmd + ["--", src]

    @staticmethod
    def _exports(out_dir: Path) -> list[Path]:
        return sorted(out_dir.rglob("*.mxl")) or sorted(out_dir.rglob("*.xml"))

    def _run(self, sample: Sample, workdir: Path, res: EngineResult) -> None:
        out_dir = workdir / "out"
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True)
        res.pages = pdf_pages(sample.pdf)
        # copy so the book name is stable and Audiveris never writes next to the data
        src = workdir / "input.pdf"
        shutil.copyfile(sample.pdf, src)
        log = workdir / "engine.log"
        log.unlink(missing_ok=True)
        LOG.debug(f"Audiveris on {res.pages} pages: {sample.pdf}")
        parallel = PARALLEL in self.constants(sample)
        res.stats = self.exec_cmd(self._cmd(sample, src, out_dir), workdir, log, env=self.env())
        LOG.debug(f"Audiveris finished in {res.stats.wall_s:.0f}s (exit {res.stats.exit_code}, "
                  f"peak {res.stats.peak_rss_mb:.0f} MB)")
        if res.stats.timed_out:
            LOG.error(f"Audiveris timed out after {self.timeout_s:.0f}s; see {log}")
        mxls = self._exports(out_dir)
        if not mxls and parallel and res.pages > 1 and not res.stats.timed_out:
            LOG.warning(f"Audiveris parallel book run exported nothing (exit {res.stats.exit_code}) "
                        f"after {res.stats.wall_s:.0f}s; retrying with the sheets one after another")
            shutil.rmtree(out_dir)
            out_dir.mkdir(parents=True)
            with log.open("a") as f:
                f.write("\n### parallel book run failed; serial retry\n")
            st = self.exec_cmd(self._cmd(sample, src, out_dir, parallel=False), workdir, log, env=self.env())
            res.stats.add(st)
            res.stats.exit_code = st.exit_code
            mxls = self._exports(out_dir)
        if not mxls and res.pages > 1 and not res.stats.timed_out:
            # book-level passes can still crash on reloading a sheet; transcribing each
            # sheet as its own book avoids them, the pages are concatenated below
            LOG.warning(f"Audiveris book run exported nothing (exit {res.stats.exit_code}); "
                        f"retrying sheet by sheet")
            self._run_per_sheet(sample, src, out_dir, log, res)
            report_log(log)
            return
        report_log(log)
        if not mxls:
            res.error = f"no export (exit {res.stats.exit_code}); see engine.log"
            return
        omr = next(iter(sorted(out_dir.rglob("*.omr"))), None)
        if omr:
            res.extras["omr"] = omr
        # several movements -> several files (book.mvt1.mxl, ...); concatenate
        roots = [musicxml.load(p) for p in mxls]
        merged = roots[0] if len(roots) == 1 else musicxml.merge_pages(roots)
        res.output = workdir / "output.musicxml"
        musicxml.write(merged, res.output)
        if res.stats.exit_code not in (0, None):
            res.extras["warning"] = f"exit code {res.stats.exit_code} but export present"
            LOG.warning(f"Audiveris exit code {res.stats.exit_code} but export present")

    def _run_per_sheet(self, sample: Sample, src: Path, out_dir: Path, log: Path,
                       res: EngineResult) -> None:
        book_exit = res.stats.exit_code
        shutil.rmtree(out_dir)
        # stats include the failed book run: that is what a user waits for
        total, sheet_exits = res.stats, []
        roots, failed = [], []
        for n in range(1, res.pages + 1):
            sheet_dir = out_dir / f"sheet{n:02d}"
            sheet_dir.mkdir(parents=True)
            with log.open("a") as f:
                f.write(f"\n### book run failed (exit {book_exit}); retrying sheet {n} alone\n")
            st = self.exec_cmd(self._cmd(sample, src, sheet_dir, sheet=n), out_dir.parent, log, env=self.env())
            total.add(st)
            sheet_exits.append(st.exit_code)
            mxls = self._exports(sheet_dir)
            for degrees in (-0.15, 0.15):
                if mxls or st.timed_out:
                    break
                # Audiveris crashes on a few pages (NegativeArraySizeException, "box" is null: Anastasia 10, 11 and
                # 21 Keyboard 1); the same page a hair tilted passes
                shutil.rmtree(sheet_dir)
                sheet_dir.mkdir()
                with log.open("a") as f:
                    f.write(f"\n### sheet {n} exported nothing (exit {st.exit_code}); retry tilted by {degrees} degrees\n")
                st = self.exec_cmd(self._cmd(sample, _tilted(src, n, degrees), sheet_dir, sheet=n), out_dir.parent,
                                   log, env=self.env())
                total.add(st)
                sheet_exits[-1] = st.exit_code
                mxls = self._exports(sheet_dir)
            if mxls:
                roots += [musicxml.load(p) for p in mxls]
            else:
                failed.append(n)
        total.exit_code = max(sheet_exits, key=lambda c: c not in (0, None))
        res.stats = total
        if not roots:
            res.error = f"no export (book exit {book_exit}, per-sheet retry failed); see engine.log"
            return
        # audiveris_flags reads every sheetNN/*.omr in order
        res.extras["omr"] = out_dir
        res.output = src.parent / "output.musicxml"
        musicxml.write(musicxml.merge_pages(roots), res.output)
        msg = f"book run failed (exit {book_exit}); transcribed per sheet and concatenated"
        if failed:
            msg += f"; sheets {failed} produced no export"
        res.extras["warning"] = msg
        LOG.warning(msg)
