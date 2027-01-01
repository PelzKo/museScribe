"""Second look at a reviewed score: what to check against the page, and marks scripts/review_edit.py has no helper for.

python scripts/second_look.py anastasia 10B        costs no tokens; bars are positions in the score (MuseScore: count from
                                                   the first bar), [n] the printed number where it differs

For corrections import it next to review_edit / review_apply: let_ring, pedals, tempo, tidy.
"""
import json
import re
import sys
import zipfile
from collections import defaultdict
from fractions import Fraction as F
from pathlib import Path

import openpyxl
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
import review_edit as E  # noqa: E402
from review_lint import gaps  # noqa: E402
from omrbench.project import bar_labels  # noqa: E402

SINGER = ("voice.", "vocal")


def score(mscz):
    with zipfile.ZipFile(mscz) as z:
        return etree.fromstring(z.read(next(n for n in z.namelist() if n.endswith(".mscx") and "/" not in n))).find("Score")


def files(show, song):
    """(unreviewed, reviewed) score of a song: '10B' -> 10b_..."""
    n, letter = re.fullmatch(r"(\d+)([A-Za-z]?)", song).groups()
    d = ROOT / "results" / show / "all_musescore"
    new = next(d.glob(f"{int(n):02d}{letter.lower()}_*_aireview.mscz"))
    return new.with_name(new.name.replace("_aireview", "")), new


def staves(sc):
    """[(name, is a singer, <Staff>)] in score order."""
    out, body = [], iter(sc.findall("Staff"))
    for p in sc.findall("Part"):
        kind = f"{p.findtext('Instrument/instrumentId')} {p.find('Instrument').get('id')}"
        n = len(p.findall("Staff"))
        out += [(p.findtext("trackName") + (f" (staff {i + 1})" if n > 1 else ""), any(s in kind for s in SINGER),
                 next(body)) for i in range(n)]
    return out


def notes(bar):
    return sum(not E.is_grace(c) for c in bar.iter("Chord"))


def deleted_slurs(answers):
    """{(staff id, bar)} whose slurs the review took away completely."""
    out = set()
    for f in answers:
        for line in f.read_text().splitlines():
            try:
                o = json.loads(line.strip().rstrip(","))
            except ValueError:
                continue
            if isinstance(o, dict) and o.get("k") == "slur" and o.get("set") == []:
                out.add((str(o["s"]), o["b"]))
    return out


def has_slur(bar):
    return any(s.get("type") == "Slur" and s.find("next") is not None for s in bar.iter("Spanner"))


def check(old, new, answers=()):
    """{heading: {staff name: [bar]}}, every list a place to compare with the page."""
    out = defaultdict(lambda: defaultdict(list))
    before = {s.get("id"): s.findall("Measure") for _, _, s in staves(old)}
    gone = deleted_slurs(answers)
    for name, singer, st in staves(new):
        was, bars = before.get(st.get("id"), []), st.findall("Measure")
        if not any(map(notes, bars)):
            out["staff without notes"][name] = []
        sig = F(1)
        for b, m in enumerate(bars, 1):
            for ts in m.iter("TimeSig"):
                sig = F(int(ts.findtext("sigN")), int(ts.findtext("sigD")))
            if E.voice_len(m.find("voice")) != F(m.get("len") or sig):
                out["bar too long or too short"][name].append(b)
            base = was[b - 1] if len(was) == len(bars) else None
            if base is not None and notes(base) and not notes(m):
                out["all notes removed by the review"][name].append(b)
            if (st.get("id"), b) in gone and not has_slur(m) and (base is None or has_slur(base)):
                out["slur removed by the review"][name].append(b)
            if gaps(m):
                out["blank gap (hidden rest)"][name].append(b)
            if not singer and any(h.findtext("direction") == "up" for h in m.iter("HairPin", "Dynamic")):
                out["dynamic or hairpin set above an instrument"][name].append(b)
            if m.find("voice/Tempo") is not None and st is new.find("Staff"):
                text = " | ".join("".join(t.find("text").itertext()) for t in m.iter("Tempo"))
                out["tempo marks (doubled? wrong unit?)"][text].append(b)
    return out


def let_ring(sc, sid, b, idx=0, vi=0):
    """Laissez-vibrer tie on every note of a chord. Not on a note that is tied onward: MuseScore crashes on both."""
    chord = [c for c in E.bar(sc, sid, b).findall("voice")[vi] if c.tag == "Chord" and not E.is_grace(c)][idx]
    for n in chord.findall("Note"):
        if any(s.get("type") == "Tie" and s.find("next") is not None for s in n.findall("Spanner")):
            raise ValueError(f"staff {sid} bar {b}: the note is tied onward")
        if n.find("LaissezVib") is None:
            n.insert(1 if n[0].tag == "eid" else 0, etree.Element("LaissezVib"))


def pedals(sc, sid, at):
    """"Ped." signs without a line at the positions [(bar, Fraction of a whole note)], each held to the next; the last
    position only ends the one before."""
    for (b, p), (b2, p2) in zip(at, at[1:]):
        s = etree.Element("Spanner", type="Pedal")
        ped = E.E(s, "Pedal")
        E.E(ped, "lineVisible").text = "0"
        E.E(ped, "endText").text = ""
        E.loc(s, "next", b2 - b, p2 - p)
        E.insert_at(E.bar(sc, sid, b).find("voice"), p, s)
        e = etree.Element("Spanner", type="Pedal")
        E.loc(e, "prev", b - b2, p - p2)
        v = E.bar(sc, sid, b2).find("voice")
        v.insert(0, e) if p2 == 0 else E.insert_at(v, p2, e)


def tempo(sc, b, word, unit, bpm, quarters):
    """Text and speed of the tempo mark in bar b on all staves that show it, e.g. (1, 'Magical', 'metNoteHalfUp', 60, 2)."""
    n = 0
    for st in sc.findall("Staff"):
        for t in st.findall("Measure")[b - 1].iter("Tempo"):
            t.find("tempo").text = f"{float(F(bpm) * F(quarters) / 60):g}"
            old, new = t.find("text"), etree.Element("text")
            if word:
                E.E(new, "b").text = word + " "
            E.E(new, "sym").text = unit
            E.E(new, "b").text = f" = {bpm}"
            new.tail = old.tail
            t.replace(old, new)
            n += 1
    return n


def tidy(sc):
    """Rests back to their normal place, instruments' dynamics and hairpins below the staff. Returns the count."""
    n = 0
    for _, singer, st in staves(sc):
        for r in st.iter("Rest"):
            for x in r.findall("offset"):
                r.remove(x)
                n += 1
        for h in () if singer else st.iter("HairPin", "Dynamic"):
            if h.findtext("direction") == "up":
                h.find("direction").text = "down"
                n += 1
    return n


def main(show, song):
    old, new = files(show, song)
    d = ROOT / "results" / show / song.upper() / "review/oneshot"
    sheet = openpyxl.load_workbook(ROOT / "data" / show / "songs.xlsx", read_only=True)[song.upper()]
    rows = {r[0]: r[1] for r in sheet.iter_rows(max_col=2, values_only=True) if r and r[0] in ("letters", "time")}
    sc = score(new)
    labels = enumerate(bar_labels(rows, len(sc.find("Staff").findall("Measure"))), 1)
    num = {b: x for b, x in labels if x and str(x) != str(b)}
    print(f"{new.relative_to(ROOT)}: {len(sc.find('Staff').findall('Measure'))} bars, "
          f"{len(list(d.glob('img/*.png')))} page images in {(d / 'img').relative_to(ROOT)}")
    for head, found in check(score(old), sc, sorted(d.glob("*.txt"))).items():
        print(f"\n{head}:")
        for name, bars in found.items():
            print(f"  {name}: " + ", ".join(f"{b}[{num[b]}]" if b in num else str(b) for b in bars))
    report = d / "report.md"
    if report.exists():
        print("\n" + "\n".join(x for x in report.read_text().splitlines() if x.startswith("**No staff")))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
