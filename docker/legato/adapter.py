"""LEGATO 2 adapter: legato --out DIR [--device cpu|cuda] [--fp16] [--beam N] [--chain | --pages] IMAGE.png...

Loads $LEGATO_MODEL once. Per image writes DIR/<stem>.abc and DIR/<stem>.musicxml (repo's cleanup_abc +
abc2xml.py; the published pipeline's MuseScore 3 rewrite is left out).

Modes:
  (default)  every image is one system / staff-group crop, read on its own (empty ABC prefix).
  --chain    the images are consecutive systems of one book, in order: each is read conditioned on the
             ABC of the ones before (as Legato reads a page); its file gets the first system's header.
  --pages    the images are whole pages of one book, in order: Legato's YOLO segmenter cuts systems,
             all systems of the book are read chained (as the repo reads a PDF); per page the merged ABC.
A failed image is reported on stderr and skipped.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path

import torch

from legato.pipeline import Legato2  # noqa: E402
from utils.convert import cleanup_abc  # noqa: E402
from utils.merge_abc import merge_abc  # noqa: E402

RUNAWAY_BYTES = 1900   # saved ABC this long hit the length limit (others stay under 1 500 bytes)
SRC = Path(os.environ.get("PYTHONPATH", "/opt/legato/src").split(":")[0])


def header_of(abc: str) -> str:
    """The first system's header: its leading field lines (X:, M:, K:, V: declarations) and %% directives."""
    out = []
    for ln in abc.splitlines(keepends=True):
        if not re.match(r"[A-Za-z]:|%%", ln):
            break
        out.append(ln)
    return "".join(out)


def standalone(first: str, seg: str) -> str:
    """A chained system's ABC as a file of its own: the first system's header if it has none."""
    if re.search(r"^K:", seg, flags=re.M):
        return seg
    # a header line the model put after the body (e.g. a trailing "%%score 1") goes up front
    body = "".join(ln for ln in seg.splitlines(keepends=True) if not ln.startswith("%%"))
    return header_of(first) + body


def to_xml(abc: str, out: Path) -> None:
    clean = cleanup_abc(abc)
    r = subprocess.run([sys.executable, str(SRC / "utils" / "abc2xml.py"), "-"], input=clean.encode(),
                       capture_output=True, cwd=SRC, timeout=300)
    xml = r.stdout.decode("utf-8", errors="replace")
    if r.returncode != 0 or "<score-partwise" not in xml:
        raise RuntimeError(f"abc2xml failed: {r.stderr.decode(errors='replace')[-300:]}")
    out.write_text(xml, encoding="utf-8")


def write(out_dir: Path, stem: str, abc: str) -> None:
    (out_dir / f"{stem}.abc").write_text(abc, encoding="utf-8")
    to_xml(abc, out_dir / f"{stem}.musicxml")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    ap.add_argument("--fp16", action="store_true")
    ap.add_argument("--beam", type=int, default=1)
    ap.add_argument("--yolo-conf", type=float, default=0.7)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--chain", action="store_true")
    mode.add_argument("--pages", action="store_true")
    mode.add_argument("--reconvert", action="store_true",
                      help="no model: rebuild <stem>.musicxml from the chained <stem>.abc in --out (sorted)")
    ap.add_argument("images", type=Path, nargs="*")
    a = ap.parse_args()
    if a.reconvert:   # the .abc of a --chain run hold the raw system ABC
        files = sorted(a.out.glob("s*-g*.abc"))
        segs = [f.read_text(encoding="utf-8") for f in files]
        bad = 0
        for f, seg in zip(files, segs):
            try:
                if len(seg.encode()) >= RUNAWAY_BYTES:
                    f.with_suffix(".musicxml").unlink(missing_ok=True)
                    raise RuntimeError("runaway output")
                to_xml(standalone(segs[0], seg), f.with_suffix(".musicxml"))
            except Exception as e:
                bad += 1
                print(f"{f.name}: FAILED {e}", file=sys.stderr)
        print(f"reconverted {len(files) - bad}/{len(files)}", file=sys.stderr)
        return 0
    dev = "cuda:0" if a.device == "cuda" else a.device
    t0 = time.perf_counter()
    omr = Legato2.from_pretrained(os.environ["LEGATO_MODEL"], device=dev, fp16=a.fp16, beam_size=a.beam,
                                  yolo_conf=a.yolo_conf)
    print(f"model loaded on {dev} in {time.perf_counter() - t0:.1f}s", file=sys.stderr, flush=True)
    a.out.mkdir(parents=True, exist_ok=True)

    from PIL import Image
    from transformers import GenerationConfig
    gen = GenerationConfig(max_length=omr.max_length, num_beams=a.beam, repetition_penalty=omr.repetition_penalty)

    def read_one(p, prev):
        """ABC of system image p, conditioned on the systems before it (as transcribe_segments)."""
        with Image.open(p) as img:
            inputs = omr.processor(images=[img], prefixes=["".join(prev)], return_tensors="pt",
                                   padding=True, truncation=True)
        inputs.pop("token_type_ids", None)
        inputs = {k: v.to(dev) for k, v in inputs.items()}
        with torch.no_grad():
            outs = omr.model.generate(**inputs, generation_config=gen, use_model_defaults=False)
        if len(outs[0]) >= omr.max_length:
            # runaway: on rest-only systems Legato repeats "z8 |" up to the length limit
            raise RuntimeError(f"runaway output (hit max_length {omr.max_length})")
        return omr.processor.tokenizer.decode(outs[0][len(inputs["input_ids"][0]):], skip_special_tokens=True)

    def read(paths, prev=(), skip_runaway=False):
        segs = list(prev)
        for p in paths:
            try:
                segs.append(read_one(p, segs))
            except RuntimeError as e:
                if not skip_runaway:
                    raise
                print(f"{Path(p).name}: {e}, system skipped", file=sys.stderr, flush=True)
        return segs[len(prev):]

    failed = 0
    if a.pages:
        seg_dir = a.out / "segments"
        segs_all, per_page = [], []
        for p in a.images:
            paths = omr.segment(p, str(seg_dir))
            t1 = time.perf_counter()
            got = read(paths, segs_all, skip_runaway=True) if paths else []
            segs_all += got
            per_page.append((p, got))
            print(f"{p.name}: {len(paths)} systems {time.perf_counter() - t1:.1f}s", file=sys.stderr, flush=True)
        (a.out / "segments.json").write_text(json.dumps(
            {p.name: got for p, got in per_page}, ensure_ascii=False, indent=1), encoding="utf-8")
        first = segs_all[0] if segs_all else ""
        for p, got in per_page:
            try:
                if not got:
                    raise RuntimeError("no systems found")
                write(a.out, p.stem, merge_abc([standalone(first, got[0]), *got[1:]]))
            except Exception:
                failed += 1
                print(f"{p.name}: FAILED\n{traceback.format_exc()}", file=sys.stderr, flush=True)
        try:   # the whole book as one score (the repo's PDF mode)
            write(a.out, "book", merge_abc(segs_all))
        except Exception:
            print(f"book: FAILED\n{traceback.format_exc()}", file=sys.stderr, flush=True)
        return 1 if failed == len(a.images) else 0

    prev = []
    first = None
    for p in a.images:
        t1 = time.perf_counter()
        try:
            seg = read([p], prev if a.chain else ())[0]
            (a.out / f"{p.stem}.abc").write_text(seg, encoding="utf-8")   # raw (chained: no header)
            if a.chain:
                prev.append(seg)
                first = first or seg
            to_xml(standalone(first, seg) if a.chain else seg, a.out / f"{p.stem}.musicxml")
            print(f"{p.name}: ok {time.perf_counter() - t1:.1f}s", file=sys.stderr, flush=True)
        except Exception:
            failed += 1
            print(f"{p.name}: FAILED\n{traceback.format_exc()}", file=sys.stderr, flush=True)
    return 1 if failed == len(a.images) else 0


if __name__ == "__main__":
    sys.exit(main())
