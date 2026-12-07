"""Perception probe: can the local model read single bars? Evaluation only (reads the truth).

python scripts/review_probe.py <truth.mscx> <truth staff> <base.mscx> <base staff> "<book pdf>" <pages> <bars.json>
       <out dir> [--n 25 | --n all] [--ask dynamics] [--dpi 300] [--llama http://127.0.0.1:8080] [--think 1]

For up to n bars with notes in the truth: a crop of that bar alone; the model writes the notes it sees; its pitch
sequence (written pitch, as dump prints it) is compared with the truth's, and so is the pipeline's (base).
"""
import contextlib
import io
import json
import random
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_codex as C  # noqa: E402
import review_tool as T  # noqa: E402

ASK = """The image shows one bar of music ({clef} clef, key signature as printed at the start of the system, not
shown here: {key}). Write the notes and rests of this bar in order, space-separated, as pitch with octave and
duration: C4 = middle C, accidental as # or b after the letter (F#4, Bb3), /4 = quarter, /8 = eighth, /2. = dotted
half, r4 = quarter rest. Chords: notes joined with + (C4+E4/4). Write only the notes, nothing else."""
ASK_DYN = """The image shows one bar of music. Is a dynamic marking (ppp, pp, p, mp, mf, f, ff, fff, sfz, fp, ...) printed
in or under this bar? Answer with the marking(s) left to right, space-separated, or "none". Nothing else."""
DYN = re.compile(r"<([a-z]+)>")
PITCH = re.compile(r"\b([A-G])([#b]?)(-?\d)")


def bar_lines(mscx, staff):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        T.dump(mscx, staff)
    out = {}
    for line in buf.getvalue().splitlines():
        m = re.match(r"(\d+)(?:\[[^]]*\])?: (.*)", line)
        if m:
            out.setdefault(int(m.group(1)), m.group(2))
    return out


def pitches(text):
    return [a + b + c for a, b, c in PITCH.findall(re.sub(r'"[^"]*"', "", text))]


def main(argv):
    args, opts = [], {}
    it = iter(argv)
    for x in it:
        if x.startswith("--"):
            opts[x[2:]] = next(it)
        else:
            args.append(x)
    tmscx, tstaff, bmscx, bstaff, pdf, pages, index, out = args
    C.LLAMA = opts.get("llama", "http://127.0.0.1:8080")
    C.THINK = opts.get("think", "0") != "0"
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    truth, base = bar_lines(tmscx, tstaff), bar_lines(bmscx, bstaff)
    idx = {b["bar"]: b for b in json.loads(Path(index).read_text())}
    book_pages = C._pages(pages)
    dyn = opts.get("ask") == "dynamics"
    if opts.get("n") == "all":
        cand = [b for b in truth if b in idx and idx[b]["x"]]
    elif dyn:    # half the bars with a dynamic in the truth, half without
        yes = [b for b, t in truth.items() if DYN.search(t) and b in idx and idx[b]["x"]]
        no = [b for b, t in truth.items() if not DYN.search(t) and b in idx and idx[b]["x"]]
        random.Random(0).shuffle(yes), random.Random(1).shuffle(no)
        k = int(opts.get("n", 25)) // 2
        cand = yes[:k] + no[:k]
    else:
        cand = [b for b, t in truth.items() if pitches(t) and b in idx and idx[b]["x"]]
        random.Random(0).shuffle(cand)
    # bars that share one x range (inside a printed multi-bar rest) show no bar of their own: not probed
    shared = {b for b in idx for c in idx if c != b and idx[b]["x"] and idx[b]["x"] == idx[c]["x"]
              and idx[b]["sheet"] == idx[c]["sheet"]}
    cand = [b for b in cand if b not in shared]
    rows = []
    for bar in sorted(cand if opts.get("n") == "all" else cand[:int(opts.get("n", 25))]):
        e = idx[bar]
        (t, u), = e["staves"][:1]
        h = u - t
        x0, x1 = e["x"]
        img = out / f"bar{bar}.png"
        with contextlib.redirect_stdout(io.StringIO()):
            T.render(pdf, book_pages[e["sheet"] - 1], img, dpi=int(opts.get("dpi", 300)),
                     clip=f"{max(0, t - 1.2 * h):.4f},{min(1, u + 2 * h):.4f},{max(0, x0 - 0.01):.4f},{min(1, x1 + 0.01):.4f}")
        clef = "bass" if "clefF" in base.get(1, "") else "treble"
        key = re.search(r"key(-?\d+)", base.get(1, "")).group(1) if "key" in base.get(1, "") else "?"
        ans = out / f"bar{bar}.txt"
        t0 = time.time()
        C._call_llama(ASK_DYN if dyn else ASK.format(clef=clef, key=f"{key} sharps (negative = flats), concert pitch"),
                      [img], ans,
                      out / f"bar{bar}.log", max_tokens=8192 if C.THINK else 300)
        text = ans.read_text() if ans.exists() else ""
        if dyn:
            got = [w for w in re.findall(r"[a-z]+", text.lower()) if w != "none"]
            tp, bp = DYN.findall(truth[bar]), DYN.findall(base.get(bar, ""))
        else:
            got, tp, bp = pitches(text), pitches(truth[bar]), pitches(base.get(bar, ""))
        rows.append({"bar": bar, "truth": tp, "model": got, "base": bp, "model_ok": got == tp, "base_ok": bp == tp,
                     "s": round(time.time() - t0, 1)})
        print(f"{bar:>4} truth {' '.join(tp):<30} model {' '.join(got):<30} {'OK' if got == tp else '--'} "
              f"base {'OK' if bp == tp else '--'}", flush=True)
    n = len(rows)
    print(f"model exact {sum(r['model_ok'] for r in rows)}/{n}, base exact {sum(r['base_ok'] for r in rows)}/{n}, "
          f"{sum(r['s'] for r in rows) / max(n, 1):.1f} s/bar")
    (out / "probe.json").write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
