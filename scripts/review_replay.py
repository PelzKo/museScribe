"""Replay saved review_codex.py calls (same prompt, same page images) on a local llama-server.

python scripts/review_replay.py <out dir> <codex dir> [<codex dir> ...] [--llama http://127.0.0.1:8080] [--r2]

For each <codex dir>/codex-p<a>-<b>.prompt (and the pages it names in <codex dir>/img/) writes
<out dir>/<codex dir name>/codex-p<a>-<b>.txt / .log / .prompt, so scripts/review_eval.py scores it like Codex.
Calls that already have an answer with a `covered` line are skipped (resume).
"""
import re
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_codex as C  # noqa: E402


def main(argv):
    url = argv[argv.index("--llama") + 1] if "--llama" in argv else "http://127.0.0.1:8080"
    args = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] != "--llama")]
    if len(args) < 2:
        raise SystemExit(__doc__)
    C.LLAMA = url
    out = Path(args[0])
    for src in map(Path, args[1:]):
        dst = out / src.name
        dst.mkdir(parents=True, exist_ok=True)
        for pf in sorted(src.glob("codex-p*.prompt")):
            if ".r2." in pf.name and "--r2" not in argv:
                continue
            stem = pf.name[:-len(".prompt")]
            ans = dst / f"{stem}.txt"
            if ans.exists() and any(x.lower().startswith("covered") for x in ans.read_text().splitlines()):
                continue
            prompt = pf.read_text()
            names = re.match(r".*?The images? (.+?) (?:are|is) page", prompt, re.S).group(1)
            images = [src / "img" / n.strip() for n in names.split(",")]
            shutil.copy(pf, dst / pf.name)
            t = time.time()
            ok = C._call_llama(prompt, images, ans, dst / f"{stem}.log")
            n = sum(1 for x in ans.read_text().splitlines() if x.count("|") >= 4) if ans.exists() else 0
            print(f"{src.name}/{stem}: {'ok' if ok else 'NO covered line'} {n} lines {time.time() - t:.0f}s",
                  flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
