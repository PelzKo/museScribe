"""What a review gained: hand-edit penalty per part before and after, for songs with a truth file.

python scripts/review_score.py <show> <song> [<reviewed.mscz> ...]

Compares the song's score in all_musescore/ and each given file (default: its _aireview.mscz) with the truth. Both go
through the same MuseScore export, so the numbers differ a little from `omrbench bench`, which scores the pipeline's
own MusicXML. Use the result only to judge the method: never tune a review on the song it is scored on.
"""
import collections
import contextlib
import io
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import review_song as R  # noqa: E402
import review_tool as T  # noqa: E402
from omrbench import bench, config, musicxml, project, truth  # noqa: E402
from omrbench.metrics import edits  # noqa: E402
from omrbench.transcribe import SCORES_DIR  # noqa: E402


def export(mscz, folder):
    xml = Path(folder) / "score.musicxml"
    subprocess.run([T.MS, "-f", "-o", T.win(xml), T.win(mscz)], capture_output=True, timeout=600)
    return musicxml.load(xml)


def penalties(mscz, books, tparts, sys_words, unfinished):
    """{(first staff, truth part): (penalty, {category: penalty})}"""
    with tempfile.TemporaryDirectory(dir=Path(mscz).resolve().parent) as t:      # a place Windows can write to
        parts = export(mscz, t).findall("part")
    order = sorted((s.ids[0], id(s)) for b in books for s in b.staves)
    if len(parts) != len(order):
        raise SystemExit(f"{mscz} has {len(parts)} parts, the song {len(order)}")
    element = {k: p for (_, k), p in zip(order, parts)}
    out = {}
    for b in books:
        if not b.part.truth:
            continue
        # the workbook names the parts as the book's own output does, or by instrument
        named = bench._unique([(s.label, element[id(s)], s) for s in b.staves])
        mapping, _, problems = bench.resolve(b.part, [(n, p) for n, p, _ in named])
        for p in problems:
            print("  ", p)
        for tname, onames in mapping.items():
            if bench._norm(tname) in unfinished or bench._norm(tname) not in tparts:
                continue
            mine = [(p, s) for n, p, s in named if n in onames]
            e = edits.penalty([p for p, _ in mine], tparts[bench._norm(tname)], sys_words)
            out[min((s.ids[0] for _, s in mine), default=999), tname] = e["penalty"], e["by_cat"]
    return out


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    cfg = config.load(None)
    proj = project.load(project.find(Path(cfg["data_dir"]), argv[0]))
    song, results = proj.songs[argv[1]], Path(cfg["results_dir"])
    if not song.truth:
        raise SystemExit(f"{song.id} has no truth file")
    score = results / proj.name / SCORES_DIR / f"{song.score_name}.mscz"
    with tempfile.TemporaryDirectory() as t:
        with contextlib.redirect_stdout(io.StringIO()):
            T.extract(score, t)
        books = R.plan(proj, song, results, Path(t) / "combined.mscx")
    troot = truth.load(song.truth_files, results / "cache", cfg.get("musescore_cli"))
    tparts = {bench._norm(n): p for n, p in truth.parts(troot)}
    for n in {bench._norm(n) for p in song.parts for n in p.plain} & tparts.keys():
        musicxml.strip_marks(tparts[n])
    unfinished, words = {bench._norm(n) for n in song.unfinished}, edits.system_words(troot)
    files = [score, *(map(Path, argv[2:]) if argv[2:] else [score.with_name(f"{song.score_name}_aireview.mscz")])]
    scores = [penalties(f, books, tparts, words, unfinished) for f in files]
    for i, f in enumerate(files):
        print(f"[{i}] {f}")
    print(f"{'part':<28}" + "".join(f"{f'[{i}]':>8}" for i in range(len(files))))
    for k in sorted(scores[0]):
        print(f"{k[1]:<28}" + "".join(f"{s[k][0]:>8}" for s in scores))
    totals = [sum(p for p, _ in s.values()) for s in scores]
    print(f"{'all parts':<28}" + "".join(f"{t:>8}" for t in totals))
    cats = [collections.Counter() for _ in scores]
    for c, s in zip(cats, scores):
        for _, by in s.values():
            c.update(by)
    print("\nby kind")
    for k, _ in cats[0].most_common():
        print(f"{k:<28}" + "".join(f"{c[k]:>8}" for c in cats))
    for i, t in enumerate(totals[1:], 1):
        print(f"\n[{i}] saves {totals[0] - t} of {totals[0]} edits ({(totals[0] - t) / max(1, totals[0]):.0%})")


if __name__ == "__main__":
    main(sys.argv[1:])
