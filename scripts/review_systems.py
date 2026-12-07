"""Local review, one printed system per call: the system's image plus the dump of only its bars.

python scripts/review_systems.py <work/combined.mscx> <staff ids> "<book pdf>" <pages> <bars.json> <out dir>
       [--label "staff 22 = Violine 2"] [--song 5] [--dpi 200] [--llama http://127.0.0.1:8080] [--systems 3] [--think 1]

pages: the book's workbook `pages` (sheet n of bars.json = n-th of these PDF pages). bars.json: the pipeline's
bar index (work dir of the book, written by assembly). Answers go to <out dir>/codex-p<page>s<system>.txt in the
review_codex.py line format, each ending with a `covered` line for the bars sent (scripts/review_eval.py scores
them). --systems N: only the first N systems (quick tests). Answers that exist are kept (resume).
"""
import contextlib
import io
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_codex as C  # noqa: E402
import review_tool as T  # noqa: E402

INTRO = """Do not use any tools; use only the attached image and the text below.

The image is one printed system (bars {a}-{b}) from page {page} of a scanned part book "{book}" of the musical
Anastasia{song}. Below is our transcription of these bars. Compare it with the printed system bar by bar and list
every place where the transcription differs from the print. Read the image carefully; do not assume the
transcription is right. If a bar matches, write nothing for it.
Staves: {label}

"""


def systems(index: list[dict]) -> list[tuple[int, int, list[dict]]]:
    out: dict[tuple[int, int], list[dict]] = {}
    for b in index:
        out.setdefault((b["sheet"], b["system"]), []).append(b)
    return [(s, y, bars) for (s, y), bars in out.items()]


def crop(bars: list[dict]) -> str:
    """y0,y1 band (page fractions) around the system's staves, with room for marks above and below."""
    top = min(t for b in bars for t, _ in b["staves"])
    bot = max(u for b in bars for _, u in b["staves"])
    h = max(u - t for b in bars for t, u in b["staves"])
    return f"{max(0, top - 2.5 * h):.4f},{min(1, bot + 2.5 * h):.4f}"


def _differs(line: str) -> bool:
    """False for a line whose `has` and `shows` cells are the same (small models echo matching bars)."""
    c = [x.strip().lower() for x in line.split("|")]
    return len(c) < 4 or c[2] != c[3]


def main(argv):
    args, opts = [], {}
    it = iter(argv)
    for x in it:
        if x.startswith("--"):
            opts[x[2:]] = next(it)
        else:
            args.append(x)
    if len(args) != 6:
        raise SystemExit(__doc__)
    mscx, ids, pdf, pages, index, out = args
    C.LLAMA = opts.get("llama", "http://127.0.0.1:8080")
    if not C.LLAMA.startswith(("http://127.0.0.1", "http://localhost")):
        raise SystemExit("--llama must be a local server")
    C.THINK = "think" in opts and opts["think"] != "0"
    out = Path(out)
    (out / "img").mkdir(parents=True, exist_ok=True)
    book_pages = C._pages(pages)
    rules = C.PROMPT[C.PROMPT.index("Transcription format:"):C.PROMPT.index("{dump}")]
    rules = rules.replace("Report only bars printed on these pages.", "Report only the bars of this system.")
    todo = systems(json.loads(Path(index).read_text()))[:int(opts.get("systems", 10 ** 6))]
    t_all = time.time()
    for sheet, sid, bars in todo:
        page = book_pages[sheet - 1]
        a, b = bars[0]["bar"], bars[-1]["bar"]
        stem = f"codex-p{page}s{sid}"
        ans = out / f"{stem}.txt"
        if ans.exists():
            continue
        img = out / "img" / f"{stem}.png"
        with contextlib.redirect_stdout(io.StringIO()):
            T.render(pdf, page, img, dpi=int(opts.get("dpi", 200)), clip=crop(bars))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            T.dump(mscx, ids, f"{a}-{b}")
        prompt = INTRO.format(a=a, b=b, page=page, book=Path(pdf).stem, song=f", song {opts['song']}"
                              if opts.get("song") else "", label=opts.get("label", f"staff ids {ids}")) \
            + rules.replace("{{", "{").replace("}}", "}") + buf.getvalue()
        (out / f"{stem}.prompt").write_text(prompt)
        t = time.time()
        tmp = out / f"{stem}.raw"
        C._call_llama(prompt, [img], tmp, out / f"{stem}.log", max_tokens=8192 if C.THINK else 1024)
        lines = [x for x in (tmp.read_text().splitlines() if tmp.exists() else [])
                 if x.count("|") >= 4 and not x.lower().startswith(("covered", "bar |"))
                 and _differs(x)]
        ans.write_text("\n".join(lines + [f"covered | {a}-{b} | unreadable: none"]) + "\n")
        print(f"p{page} s{sid} bars {a}-{b}: {len(lines)} lines {time.time() - t:.0f}s", flush=True)
    print(f"wall {time.time() - t_all:.0f}s")


if __name__ == "__main__":
    main(sys.argv[1:])
