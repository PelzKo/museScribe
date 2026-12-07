"""Read a finished run's pipeline crops with another crop recognizer, without re-running Audiveris.

    python scripts/read_crops.py anastasia --from h71 --to lg --songs 4 --reader legato [--engine pipeline-legato-chain]
    python scripts/reassemble.py anastasia --from lg --to lg-rep --engine pipeline-legato --songs 4

Copies the work dirs results/<show>/runs/<from>/pipeline/<sid>/ to runs/<to>/pipeline/<sid>/ (once) and reads
their main crops (sNN-gN.png, same images the reference reader saw) into <workdir>/crops-<out>/
(default crops-<reader>). The reader's options come from the --engine bench.yaml entry (e.g. `legato: {chain:
true}`). Assemble with `crop_source: crops-<out>` (replace) or `ensemble: [<reader>]` (vote).
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omrbench import config as config_mod  # noqa: E402
from omrbench import dataset, log as logmod  # noqa: E402
from omrbench.monitor import RunStats  # noqa: E402
from omrbench.pipeline import layout, recognizer as R  # noqa: E402
from omrbench.transcribe import project_jobs  # noqa: E402

LOG = logmod.get("read_crops")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("show")
    ap.add_argument("--from", dest="src", required=True)
    ap.add_argument("--to", dest="dst", required=True)
    ap.add_argument("--reader", required=True, help=f"crop recognizer ({', '.join(R.KNOWN)})")
    ap.add_argument("--engine", default="pipeline", help="bench.yaml pipeline entry with the reader's options")
    ap.add_argument("--out", help="crops-<out> folder name (default: the reader)")
    ap.add_argument("--songs")
    ap.add_argument("--parts")
    ap.add_argument("--force", action="store_true", help="re-read crops already read")
    ap.add_argument("-c", "--config", default="bench.yaml")
    a = ap.parse_args()
    cfg = config_mod.load(Path(a.config))
    root = Path(cfg["results_dir"]) / a.show
    logmod.setup(root / "runs" / a.dst)
    eng = config_mod.engines(cfg, [a.engine])[0]
    rec = R._one(a.reader, eng.name, eng.cfg, cfg)
    ok, ver = rec.check()
    if not ok:
        LOG.error(f"{a.reader}: {ver}")
        return 1
    _, _, jobs, problems = project_jobs(cfg, a.show, a.songs.split(",") if a.songs else None,
                                        a.parts.split(",") if a.parts else None)
    failed = len(problems)
    for job in jobs:
        src = root / "runs" / a.src / "pipeline" / job.sid
        wd = root / "runs" / a.dst / "pipeline" / job.sid
        if not (src / "crops").is_dir():
            LOG.error(f"{job.sid}: no crops in {src}")
            failed += 1
            continue
        if not wd.exists():
            shutil.copytree(src, wd, ignore=shutil.ignore_patterns("crops-*"), symlinks=True)
        edir = wd / f"crops-{a.out or a.reader}"
        if edir.exists() and not a.force and any(edir.glob("s*-g*.musicxml")):
            LOG.info(f"{job.sid}: {edir.name} already read")
            continue
        shutil.rmtree(edir, ignore_errors=True)
        edir.mkdir()
        pages = layout.load(wd / "audiveris" / "out")
        pdf = wd / "subset.pdf" if (wd / "subset.pdf").exists() else job.pdf
        eng.regroup(dataset.Sample(job.sid, job.pdf.parent, pdf, None, job.meta), pages)
        systems = [sy for p in pages for sy in p.systems]
        crops = []
        for img in sorted((wd / "crops").glob("s*-g*.png")):
            m = re.fullmatch(r"s(\d+)-g(\d+)", img.stem)
            if not m:
                continue   # margin retries (-m4) and homr's debug images
            k, gi = int(m.group(1)) - 1, int(m.group(2)) - 1
            if k >= len(systems) or gi >= len(systems[k].groups()):
                continue
            n = len(systems[k].groups()[gi])
            if rec.staves is None or n in rec.staves:
                shutil.copyfile(img, edir / img.name)
                crops.append((k, gi, n, edir / img.name))
        t0 = time.perf_counter()
        res = rec.recognize(crops, edir, wd / f"{edir.name}.log", RunStats(), float(cfg.get("timeout_s", 1800)))
        bad = [j[3].name for j, err in res if err]
        LOG.info(f"{job.sid}: {a.reader} read {len(crops) - len(bad)}/{len(crops)} crops in "
                 f"{time.perf_counter() - t0:.0f}s{' (failed: ' + ', '.join(bad) + ')' if bad else ''}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
