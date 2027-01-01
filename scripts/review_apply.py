"""Put the JSON corrections of a review (scripts/review_song.py) into a score; drop what MuseScore cannot open.

python scripts/review_apply.py <base dir> <out dir> <answer.txt>...      dirs hold combined.mscx (review_tool.py extract)

A correction gives the COMPLETE printed content of one kind in one bar of one staff ("s" staff id, "b" bar number,
"v" voice, 1 if left out). Chords count from 1 in the bar (rests and grace notes not counted), beats are quarters
from the bar start:
    {"s":22,"b":41,"k":"notes","v":1,"set":"r/4 C5/2"}     whole voice, items as review_edit.set_voice takes them
    {"s":22,"b":59,"k":"artic","set":[[1,["accent"]]]}     {"s":22,"b":147,"k":"trem","set":[[1,3]]}   [chord, strokes]
        artic knows the names in ARTIC, trill and arpeggio; other marks on the notes stay
    {"s":22,"b":41,"k":"dyn","set":[["mp",0]]}             {"s":22,"b":42,"k":"hairpin","set":[["cresc",0,43,1]]}
    {"s":22,"b":96,"k":"slur","set":[[1,97,2]]}            {"s":22,"b":96,"k":"tie","set":[2]}
    {"s":22,"b":106,"k":"fermata","set":[0]}               {"s":22,"b":82,"k":"text","set":[["nat.",0]]}
    {"s":1,"b":13,"k":"lyrics","set":[[1,"a-"],[2,"round"]]}   "-" at the end: the word goes on
New notes keep the marks and lyrics the bar had, unless the answer gives that kind for the bar too.
"""
import contextlib
import io
import json
import re
import shutil
import sys
from fractions import Fraction as F
from pathlib import Path

from lxml import etree

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import review_edit as E  # noqa: E402
import review_tool as T  # noqa: E402
from omrbench.pipeline.text import MUTE_OFF, MUTE_ON, MUTE_PREP  # noqa: E402

ORDER = ["notes", "tie", "artic", "trem", "slur", "lyrics", "dyn", "hairpin", "fermata", "text"]
ARTIC = {**{k: f"artic{k.capitalize()}Above" for k in ("staccato", "tenuto", "accent", "marcato", "staccatissimo")},
         "upbow": "stringsUpBow", "downbow": "stringsDownBow", "open": "brassMuteOpen", "closed": "brassMuteClosed"}
KNOWN = {v.removesuffix("Above") for v in ARTIC.values()}       # any other mark on a note stays: the answer cannot name it
PLAYING = {"pizz", "arco", "offen", "gedämpft"}
MARKS = ("Lyrics", "Articulation", "Ornament", "TremoloSingleChord", "Arpeggio")


def key(o):
    return o["s"], o["b"], o["k"], o.get("v", 1)


def read_answer(text):
    """(corrections, unreadable lines) of one answer; a later correction of the same thing replaces the earlier."""
    ops, junk = {}, []
    for line in text.splitlines():
        line = line.strip().rstrip(",")
        if not line.startswith("{"):
            continue
        try:
            o = json.loads(line)
            if not (isinstance(o["s"], int) and isinstance(o["b"], int) and o["k"] in ORDER):
                raise ValueError
            if o["k"] == "notes" and o["set"] in ("", []):
                o["set"] = "rM"                      # nothing printed in this voice
            if not isinstance(o["set"], str if o["k"] == "notes" else list) or not isinstance(o.get("v", 1), int):
                raise ValueError
            ops[key(o)] = o
        except (ValueError, KeyError, TypeError):
            junk.append(line)
    return list(ops.values()), junk


def in_order(ops):
    """The order they are applied in: notes from the last bar to the first (a tie needs the next bar), then marks."""
    return sorted(ops, key=lambda o: (ORDER.index(o["k"]), -o["b"] if o["k"] == "notes" else o["b"]))


def _pos(x):
    return F(x).limit_denominator(48) / 4


def _voice(score, s, b, v=1):
    return E.bar(score, s, b).findall("voice")[v - 1]


def _chords(score, s, b, v=1):
    """[(chord, position)] without grace notes."""
    return [(c, t) for c, t in E.timeline(_voice(score, s, b, v)) if c.tag == "Chord" and not E.is_grace(c)]


def _index(score, s, b, v, pos):
    """Number of the chord at pos among all chords of the voice: review_edit counts grace notes too."""
    chords = [(c, t) for c, t in E.timeline(_voice(score, s, b, v)) if c.tag == "Chord"]
    return next(i for i, (c, t) in enumerate(chords) if t == pos and not E.is_grace(c))


def _drop(score, s, b, *tags):
    for v in E.bar(score, s, b).findall("voice"):
        for el in [c for c in v if c.tag in tags]:
            v.remove(el)


def _tie_start(note):
    return note.find("Spanner[@type='Tie']/next") is not None


def _tie(score, s, b, i, v, pitches=None):
    """Tie the notes (all, or these MIDI pitches) of chord i (from 1) to the same pitches of the next chord; notes
    that are tied already stay as they are."""
    here = _chords(score, s, b, v)
    c, t = here[i - 1]
    b2, (c2, t2) = (b, here[i]) if i < len(here) else (b + 1, _chords(score, s, b + 1, v)[0])
    later = {n.findtext("pitch") for n in c2.findall("Note")}
    want = [n for n in c.findall("Note") if pitches is None or n.findtext("pitch") in pitches]
    hit = [n for n in want if n.findtext("pitch") in later]
    if not hit:
        raise ValueError("the next chord has no such pitch to tie to")
    for n in hit:
        if not _tie_start(n):
            E.tie_note(score, s, b, _index(score, s, b, v, t), int(n.findtext("pitch")), b2,
                       _index(score, s, b2, v, t2), v - 1)


def _untie(score, s, chord):
    for n in chord.findall("Note"):
        for sp in n.findall("Spanner[@type='Tie']"):
            if sp.find("next") is not None:
                n.remove(sp)
    E.drop_orphans(score, s, "Tie")


def _slur(score, s, start, end, v=1):
    """Slur between two (bar, position) of a voice."""
    (b1, t1), (b2, t2) = start, end
    E.add_slur_voice(score, s, (b1, _index(score, s, b1, v, t1)), (b2, _index(score, s, b2, v, t2)), vi=v - 1)


def _loosen(score, s, b, v):
    """Take the slurs and ties off the chords of a voice; returns them as (kind, start, end, pitch) to put back."""
    kept, kinds = [], set()
    vs = E.bar(score, s, b).findall("voice")
    if len(vs) < v:
        return kept
    for c, t in E.timeline(vs[v - 1]):
        for sp in list(c.iter("Spanner")) if c.tag == "Chord" else []:
            l = sp.find("next/location") if sp.find("next") is not None else sp.find("prev/location")
            far = (b + int(l.findtext("measures") or 0), t + F(l.findtext("fractions") or 0)) if l is not None else (b, t)
            ends = ((b, t), far) if sp.find("next") is not None else (far, (b, t))
            up = sp.getparent()
            kept.append((sp.get("type"), *ends, up.findtext("pitch") if up.tag == "Note" else None))
            kinds.add(sp.get("type"))
            up.remove(sp)
    for k in kinds:
        E.drop_orphans(score, s, k)
    return kept


def _set_notes(score, o, later):
    s, b, v = o["s"], o["b"], o.get("v", 1)
    if v > 1 and o["set"].strip() == "rM":           # an empty second voice is left out, as MuseScore does
        vs = E.bar(score, s, b).findall("voice")
        if len(vs) != v:
            raise ValueError(f"voice {v} of {len(vs)} cannot be emptied")
        _loosen(score, s, b, v)
        vs[-1].getparent().remove(vs[-1])
        return
    toks, partial, n = [], [], 0
    text = re.sub(r"\br(\d+\.*)(?=\s|$)", r"r/\1", re.sub(r"\[[^\]]*\]", "", o["set"]))       # "r8" = "r/8"
    for tok in text.split():
        if "/" in tok and not tok.startswith(("r/", "grace:")):
            n += 1
            head, _, d = tok.partition("/")
            names = head.split("+")
            tied = [x.strip("~") for x in names if x.endswith("~")]
            if tied and len(tied) == len(names):
                d = d.rstrip("~") + "~"
            elif tied:                              # only some notes of the chord: tied when every bar is written
                partial.append((n, tied))
            tok = head.replace("~", "") + "/" + d
        toks.append(tok)
    last = max((i for i, t in enumerate(toks) if "/" in t), default=0)
    if toks and toks[last].endswith("~"):           # over the barline: tied when every bar is written, so that a
        toks[last] = toks[last][:-1]                # wrong tie does not cost the notes
        partial.append((n, None))
    st = E.staff(score, s)
    before = etree.tostring(st)
    try:
        vs = E.bar(score, s, b).findall("voice")
        old = _chords(score, s, b, v) if len(vs) >= v else []
        kept = _loosen(score, s, b, v)
        E.set_voice(score, s, b, " ".join(toks), vi=v - 1)
    except Exception:
        st.getparent().replace(st, etree.fromstring(before))
        raise
    new = _chords(score, s, b, v)
    at = {t: c for c, t in new}
    for i, (c, t) in enumerate(old):                # marks and lyrics: same chord number, else same position
        to = new[i][0] if len(old) == len(new) else at.get(t)
        for m in [m for m in c if m.tag in MARKS] if to is not None else []:
            if m.tag in ("Lyrics", "Articulation", "Ornament"):
                to.find("Note").addprevious(m)
            else:
                to.append(m)
    for kind, a, z, pitch in kept:
        with contextlib.suppress(ValueError, IndexError, StopIteration):
            if kind == "Slur":
                _slur(score, s, a, z, v)
            elif kind == "Tie" and z == (b, F(0)) and a[0] == b - 1:     # held over from the bar before
                _tie(score, s, b - 1, len(_chords(score, s, b - 1, v)), v, {pitch})
    trans = E.transposition(score, s)
    for i, names in partial:
        later.append((s, b, i, v, names and {str(E.pc(x)[0] + trans[0]) for x in names}))


def _set_lyrics(score, o):
    s, b, v = o["s"], o["b"], o.get("v", 1)
    want = {int(i): str(t).strip() for i, t in o["set"]}
    chords = [c for c, _ in _chords(score, s, b, v)]
    if want and max(want) > len(chords):
        raise IndexError(f"lyric on chord {max(want)} of {len(chords)}")
    for i, c in enumerate(chords, 1):
        if text := want.get(i):
            E.set_lyric(c, text.rstrip("-"), "begin" if text.endswith("-") else None)
        else:
            for ly in [x for x in c.findall("Lyrics") if not x.findtext("no")]:
                c.remove(ly)


def syllables(score, s):
    """begin / middle / end of every verse-1 syllable of a staff, from which ones end with a hyphen."""
    goes_on = {}
    for m in E.staff(score, s).findall("Measure"):
        for i, v in enumerate(m.findall("voice")):
            for ly in [x for c in v.findall("Chord") for x in c.findall("Lyrics") if not x.findtext("no")]:
                before, now = goes_on.get(i, False), ly.findtext("syllabic") in ("begin", "middle")
                kind = {(0, 0): None, (0, 1): "begin", (1, 1): "middle", (1, 0): "end"}[(int(before), int(now))]
                for x in ly.findall("syllabic"):
                    ly.remove(x)
                if kind:
                    ly.insert(0, etree.Element("syllabic"))
                    ly[0].text = kind
                goes_on[i] = now


def hold_lines(score, s):
    """The line after a word's last syllable up to the last note that carries on without text (the truths: 123 of 130
    such notes have it); a syllable followed by a rest or by the next one has none."""
    bars, start = E.staff(score, s).findall("Measure"), F(0)
    last, length = {}, F(1)             # voice -> (lyric, its start)
    for m in bars:
        if (ts := m.find(".//TimeSig")) is not None:
            length = F(int(ts.findtext("sigN")), int(ts.findtext("sigD")))
        for v, voice in enumerate(m.findall("voice")):
            for c, t in E.timeline(voice):
                if c.tag == "Rest":
                    last.pop(v, None)
                if c.tag != "Chord" or E.is_grace(c):
                    continue
                mine = [x for x in c.findall("Lyrics") if not x.findtext("no")]
                if mine:
                    last[v] = (mine[0], start + t)
                    for x in mine[0].findall("ticks_f") + mine[0].findall("ticks"):
                        mine[0].remove(x)
                    if mine[0].findtext("syllabic") in ("begin", "middle"):
                        del last[v]
                elif v in last:
                    ly, at = last[v]
                    if ly.find("ticks_f") is None:
                        ly.insert(0, etree.Element("ticks_f"))
                    span = start + t - at
                    ly.find("ticks_f").text = f"{span.numerator}/{span.denominator}"
        start += F(m.get("len")) if m.get("len") else length


def _apply_one(score, o, later):
    s, b, k, v, new = o["s"], o["b"], o["k"], o.get("v", 1), o["set"]
    if k == "notes":
        _set_notes(score, o, later)
    elif k == "lyrics":
        _set_lyrics(score, o)
    elif k in ("artic", "trem", "tie"):
        chords = [c for c, _ in _chords(score, s, b, v)]
        want = {int(i): None for i in new} if k == "tie" else {int(i): m for i, m in new}
        if want and not 1 <= min(want) <= max(want) <= len(chords):
            raise IndexError(f"chord {max(want)} of {len(chords)}")
        if k == "artic" and (unknown := {m for ms in want.values() for m in ms} - {*ARTIC, "arpeggio", "trill"}):
            raise ValueError(f"unknown articulation {', '.join(unknown)}")
        for i, c in enumerate(chords, 1):
            if k == "artic":
                for a in [a for a in c if a.tag in ("Articulation", "Ornament")
                          and re.sub("(Above|Below)$", "", a.findtext("subtype") or "") in {*KNOWN, "ornamentTrill"}]:
                    c.remove(a)
                for m in want.get(i, []):
                    if m == "trill":
                        o_ = etree.Element("Ornament")
                        E.E(o_, "subtype").text = "ornamentTrill"
                        c.find("Note").addprevious(o_)
                    elif m != "arpeggio":
                        E.artic(c, ARTIC[m])
                    elif c.find("Arpeggio") is None:
                        E.add_arpeggio(c)
            elif k == "trem":
                for t in c.findall("TremoloSingleChord"):
                    c.remove(t)
                if want.get(i):
                    E.E(E.E(c, "TremoloSingleChord"), "subtype").text = f"r{4 * 2 ** int(want[i])}"
            elif i in want:
                _tie(score, s, b, i, v)
            elif any(_tie_start(n) for n in c.findall("Note")):
                _untie(score, s, c)
    elif k == "slur":
        ends = [(_chords(score, s, b, v)[int(i) - 1][1], int(eb), _chords(score, s, int(eb), v)[int(j) - 1][1])
                for i, eb, j in new]
        for _, sb, st, is_start in E.spanners(score, s, "Slur"):
            if is_start and sb == b:
                E.del_spanner(score, s, "Slur", b, st)
        for a, eb, z in ends:
            _slur(score, s, (b, a), (eb, z), v)
    elif k == "dyn":
        _drop(score, s, b, "Dynamic")
        for t, p in new:
            E.add_dynamic(score, s, b, _pos(p), t)
    elif k == "hairpin":
        for _, sb, st in E.spanner_ends(score, s)[0]:
            if sb == b:
                E.del_hairpin(score, s, b, st)
        for t, p, eb, ep in new:
            E.add_hairpin(score, s, (b, _pos(p)), (int(eb), _pos(ep)), cresc=t.startswith("cresc"))
    elif k == "fermata":
        _drop(score, s, b, "Fermata")
        for p in new:
            E.add_fermata(score, s, b, _pos(p))
    elif k == "text":
        _drop(score, s, b, "StaffText", "PlayTechAnnotation")
        for t, p in new:
            t = "" if MUTE_PREP.match(t) else "gedämpft" if MUTE_ON.match(t) else "offen" if MUTE_OFF.match(t) else t
            if not t:                                # "to St. Mute": a preparation, left out
                continue
            E.add_text(score, s, b, _pos(p), t,
                       "PlayTechAnnotation" if t.lower().strip(".") in PLAYING else "StaffText")


def apply(score, ops):
    """Apply the corrections in the given order (in_order()); returns (applied, [(correction, why not)]). A correction
    that fails leaves its staff as it was."""
    done, bad, later = [], [], []

    def attempt(o, step):
        try:
            st = E.staff(score, o["s"])
        except Exception:  # noqa: BLE001 - a staff id the score does not have
            bad.append((o, "no such staff"))
            return False
        before = etree.tostring(st)
        try:
            step()
            return True
        except Exception as e:  # noqa: BLE001 - one wrong correction never stops the others
            st = E.staff(score, o["s"])
            st.getparent().replace(st, etree.fromstring(before))
            bad.append((o, f"{type(e).__name__}: {e}"[:150]))
            return False

    def partial_ties():
        for s, b, i, v, pitches in later:
            attempt({"s": s, "b": b, "k": "tie", "v": v, "set": [i]}, lambda: _tie(score, s, b, i, v, pitches))
        later.clear()

    for o in ops:
        if o["k"] != "notes" and later:
            partial_ties()
        if attempt(o, lambda: _apply_one(score, o, later)):
            done.append(o)
    partial_ties()
    for s in {o["s"] for o in done if o["k"] in ("lyrics", "notes")}:
        syllables(score, s)
        hold_lines(score, s)
        E.complete_kit(score, s)
    return done, bad


def health(mscx):
    """(0 = MuseScore opens it cleanly, 1 = only with -f, 2 = not at all; bars of the wrong length)."""
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            T.check(mscx)
    except SystemExit as e:
        if isinstance(e.code, str):
            return 2, 10 ** 6
    text = out.getvalue()
    wrong = re.findall(r"^(?:.*bars, )?(\d+) (?:wrong length|whole-bar rests)", text, re.M)
    return 0 if "export: clean" in text else 1, sum(map(int, wrong))


def apply_checked(base, out, ops, health=health, rounds=20):
    """Copy the base dir to out and apply the corrections. While MuseScore likes the result less than the base, find
    the first correction that breaks it (bisection over the order they are applied in), drop it and go on.
    Returns (applied, [(correction, why not)])."""
    base, out, ops, dropped = Path(base), Path(out), in_order(ops), []
    want = health(base / "combined.mscx")

    def good(n):
        nonlocal last
        shutil.rmtree(out, ignore_errors=True)
        shutil.copytree(base, out)
        tree, score = E.load(str(out / "combined.mscx"))
        last = apply(score, ops[:n])
        E.save(tree, str(out / "combined.mscx"))
        return all(a <= b for a, b in zip(health(out / "combined.mscx"), want))

    last, lo = ([], []), 0                          # the first lo corrections are fine
    for _ in range(rounds):
        if good(len(ops)):
            return last[0], last[1] + dropped
        hi = len(ops)
        while hi - lo > 1:
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if good(mid) else (lo, mid)
        dropped.append((ops.pop(hi - 1), "MuseScore does not open the score with it"))
    raise RuntimeError(f"MuseScore still refuses the score after {rounds} dropped corrections")


def main(argv):
    if len(argv) < 3:
        raise SystemExit(__doc__)
    ops, junk = read_answer("\n".join(Path(a).read_text() for a in argv[2:]))
    done, bad = apply_checked(argv[0], argv[1], ops)
    print(f"{len(done)} applied, {len(bad)} rejected, {len(junk)} lines not understood")
    for o, why in bad:
        print("  ", json.dumps(o, ensure_ascii=False), "->", why)


if __name__ == "__main__":
    main(sys.argv[1:])
