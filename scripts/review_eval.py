"""Bar-level precision / recall of a reviewer's answers (review_codex.py format) against the truth.

python scripts/review_eval.py <show> <bench id> <base work/combined.mscx> <answer dir> [<answer dir> ...] [--r2]

Labels: bars with edit cost > 0 per truth part (`edits.bad_bars` in <bench id>/scores.json, made by
`omrbench bench --run <run of the base score>`). Answers: <dir>/codex-p*.txt lines `bar | staff | has | shows | kind
| sure`; only bars inside the answers' `covered` ranges count for recall. --r2 also reads second passes (*.r2.txt).
Staff -> truth part by name (review_tool parts), so the base score must be the one the reviewer saw.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_tool as T  # noqa: E402

ALIAS = {"violoncello": "cello", "kontrabass": "bass", "hangendes becken": "becken", "pauken": "pauke"}


def _n(s: str) -> str:
    s = s.lower().replace("ä", "a").replace("ö", "o").replace("ü", "u")
    s = re.sub(r"\b(in [a-z]|in b)\b", "", s)
    return ALIAS.get(" ".join(s.split()), " ".join(s.split()))


def staff_parts(mscx: str) -> dict[int, str]:
    """staff id -> part name, from review_tool's score."""
    score = T._score(mscx)
    out, sid = {}, 0
    for part in score.findall("Part"):
        name = part.findtext("trackName") or part.findtext("Instrument/longName") or ""
        for _ in part.findall("Staff"):
            sid += 1
            out[sid] = name
    return out


def _bars(spec: str) -> set[int]:
    out = set()
    for r in re.findall(r"\d+\s*-\s*\d+|\d+", spec):
        a, _, b = r.partition("-")
        out |= set(range(int(a), int(b or a) + 1))
    return out


def read_answers(d: Path, r2: bool) -> tuple[set[int], dict[int, set[int]], set[int]]:
    """One reviewer folder: (staves it was given, staff -> flagged bars, covered bars)."""
    staves = {int(x) for f in d.glob("codex-p*.prompt") for x in re.findall(r"^== staff (\d+)", f.read_text(), re.M)}
    flagged: dict[int, set[int]] = {s: set() for s in staves}
    covered: set[int] = set()
    for f in sorted(d.glob("codex-p*.txt")):
        if ".r2." in f.name and not r2:
            continue
        for line in f.read_text(errors="replace").splitlines():
            cells = [c.strip() for c in line.split("|")]
            if cells[0].lower().startswith("covered") and len(cells) > 1:
                covered |= _bars(cells[1])
                continue
            if len(cells) < 5:
                continue
            m, s = re.match(r"\d+", cells[0]), re.search(r"\d+", cells[1])
            if m and s and int(s.group()) in flagged:
                flagged[int(s.group())].add(int(m.group()))
    return staves, flagged, covered


def evaluate(show: str, bench_id: str, mscx: str, dirs: list[Path], r2: bool = False) -> dict:
    scores = json.loads((Path("results") / show / "bench" / bench_id / "scores.json").read_text())
    bad = {_n(r["truth"]): {int(b) for b in r["edits"]["bad_bars"]} for r in scores["rows"]}
    names = staff_parts(mscx)
    by_part: dict[str, dict] = {}
    for d in dirs:
        staves, flagged, covered = read_answers(d, r2)
        for sid in staves:
            key = _n(names.get(sid, ""))
            if key not in bad:
                continue
            p = by_part.setdefault(key, {"flagged": set(), "covered": set(), "staves": set()})
            p["flagged"] |= flagged[sid] & covered
            p["covered"] |= covered
            p["staves"].add(sid)
    rows = []
    for key, p in by_part.items():
        truth, pred = bad[key] & p["covered"], p["flagged"]
        tp = len(pred & truth)
        rows.append({"part": key, "staves": sorted(p["staves"]), "flagged": len(pred), "bad": len(truth), "tp": tp,
                     "precision": tp / len(pred) if pred else None, "recall": tp / len(truth) if truth else None})
    tp, fl, bd = (sum(r[k] for r in rows) for k in ("tp", "flagged", "bad"))
    return {"rows": rows,
            "total": {"tp": tp, "flagged": fl, "bad": bd, "precision": tp / fl if fl else None,
                      "recall": tp / bd if bd else None}}


def _f(x):
    return "-" if x is None else f"{x:.2f}"


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    if len(a) < 4:
        raise SystemExit(__doc__)
    res = evaluate(a[0], a[1], a[2], [Path(d) for d in a[3:]], "--r2" in sys.argv)
    for r in res["rows"]:
        print(f"{r['part']:<16} staves {r['staves']}: flagged {r['flagged']:>3} bad {r['bad']:>3} tp {r['tp']:>3} "
              f"P {_f(r['precision'])} R {_f(r['recall'])}")
    t = res["total"]
    print(f"TOTAL flagged {t['flagged']} bad {t['bad']} tp {t['tp']} P {_f(t['precision'])} R {_f(t['recall'])}")
