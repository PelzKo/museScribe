"""scripts/review_song.py: what the reader is told, which answers are used, limits and fallback (no calls)."""
import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import plan_usage as U  # noqa: E402
import review_song as R  # noqa: E402
from omrbench.project import Part  # noqa: E402


def book(name="Reed 1", staves=None, instruments=(), **meta):
    part = Part("8", name, Path(f"{name}.pdf"), {"pages": "3-4", **meta}, instruments=list(instruments))
    return R.Book(part, staves or [R.Staves("Flöte 1", "Flute", [3]), R.Staves("Oboe", "Oboe", [4])])


def job(tmp_path, b, name="reed-1-p3", answer=None):
    j = R.Job(b, [3, 4], tmp_path / name, "prompt", [])
    if answer is not None:
        j.stem.with_suffix(".txt").write_text(answer)
    return j


def test_describe():
    text = R.describe(book(instruments=["Flute", "Oboe"]), "anastasia")
    assert "staff 3 = Flöte 1 (printed: Flute); staff 4 = Oboe." in text and "printed label says" in text
    text = R.describe(book("PianoReduction", [R.Staves("Vlad", "Vlad", [1], low=True)], type="piano_reduction",
                           singer_groups={"Both": ["Vlad", "Dmitry"]}), "anastasia")
    assert "one octave lower" in text and '"Both" = Vlad, Dmitry.' in text and "not the piano" in text
    text = R.describe(book("Drums", [R.Staves("Triangel", "Triangle", [5])], type="drums"), "anastasia")
    assert "drum81 for normal heads, drum80(cross) for x heads" in text
    assert "no marks" in R.describe(book(staves=[R.Staves("Violine 2", "", [9], plain=True)]), "anastasia")


def test_missing_instruments():
    assert book(instruments=["Flute", "Oboe", "Piccolo"]).missing == ["Piccolo"]
    assert book(instruments=["Flute", "Piccolo"], doubling=True).missing == []


def test_collect_checks_staff_bar_and_house_rules(tmp_path):
    def line(s, b, k, new):
        return json.dumps({"s": s, "b": b, "k": k, "set": new})
    b = book(staves=[R.Staves("Flöte 1", "Flute", [3]), R.Staves("Oboe", "Oboe", [4], plain=True)],
             words="drop")
    j = job(tmp_path, b, answer="\n".join([
        line(3, 5, "dyn", [["p", 0]]), line(9, 5, "dyn", []), line(3, 41, "dyn", []), line(3, 5, "text", [["x", 0]]),
        line(4, 5, "dyn", []), line(4, 5, "tie", [1]), "{broken", "covered | 1-40 | unreadable: none"]))
    j.bars = list(range(1, 41))
    ops, refused = R.collect([j], 40)
    assert [(o["s"], o["b"], o["k"]) for o in ops] == [(3, 5, "dyn"), (4, 5, "tie")]
    assert [why for _, why in refused] == ["not understood", "not a staff of this book", "not a bar of these images",
                                           "house rule: this part has none", "house rule: this part has none"]
    j.bars = []             # no bar index: still no bar outside the song (41, and 0 or -1 would edit the last one)
    assert [(o, w) for o, w in R.collect([j], 4)[1] if w == R.OFF_PAGE and o["b"] == 5]
    assert "not a bar of these images" in [why for _, why in R.collect([j], 40)[1]]


def args(**k):
    return Namespace(**{"reader": "codex", "fallback": "claude", "wait": False, "model": None,
                        "effort": None, "jobs": 2, **k})


@pytest.fixture
def asked(monkeypatch):
    calls = []
    monkeypatch.setitem(R.ASK, "codex", lambda j, m, e: calls.append(("codex", j.stem.name)) or (
        (None, {}) if j.stem.name == "b" else ("covered | 1-2 | unreadable: none", {"output_tokens": 5})))
    monkeypatch.setitem(R.ASK, "claude", lambda j, m, e: calls.append(("claude", j.stem.name)) or (
        "covered | 1-2 | unreadable: none", {"output_tokens": 7, "list_price_usd": 0.02}))
    return calls


def test_fallback_reads_only_what_failed(tmp_path, asked, monkeypatch):
    monkeypatch.setattr(U, "claude", lambda: {"five_hour": 10, "week": 1})
    jobs = [job(tmp_path, book(), n) for n in "ab"]
    assert R.read_pages(jobs, args()) == []
    assert sorted(asked) == [("claude", "b"), ("codex", "a"), ("codex", "b"), ("codex", "b")]
    assert R.tokens(jobs) == {"codex": {"calls": 1, "output_tokens": 5},
                              "claude": {"calls": 1, "output_tokens": 7, "list_price_usd": 0.02}}
    assert all(j.answered() for j in jobs)
    jobs[0].prompt = "another prompt"              # the score changed: ask again
    assert not jobs[0].answered()
    image = tmp_path / "x.png"
    image.write_bytes(b"new cut")
    jobs[1].images = [image]                       # so did the page image
    assert not jobs[1].answered()


def test_no_fallback_when_claude_is_nearly_used_up(tmp_path, asked, monkeypatch):
    monkeypatch.setattr(U, "claude", lambda: {"five_hour": R.CLAUDE_STOP, "week": 1})
    jobs = [job(tmp_path, book(), n) for n in "ab"]
    assert R.read_pages(jobs, args()) == [jobs[1]]
    assert not any(r == "claude" for r, _ in asked)
    assert R.read_pages(jobs, args(fallback="none")) == [jobs[1]]


def test_wait_for_codex(monkeypatch):
    slept = []
    monkeypatch.setattr(R.time, "sleep", slept.append)
    monkeypatch.setattr(U, "codex", lambda: {"five_hour": 100, "week": 60, "resets": R.time.time() + 600})
    assert R.wait_for_codex() and 600 < slept[0] < 700
    monkeypatch.setattr(U, "codex", lambda: {"five_hour": 100, "week": 100, "resets": 0})
    assert not R.wait_for_codex()                  # the week is used up: waiting does not help
    monkeypatch.setattr(U, "codex", lambda: {})
    assert not R.wait_for_codex()


def test_report_by_part(tmp_path):
    b = book(instruments=["Flute", "Oboe", "Piccolo"])
    j = job(tmp_path, b, answer="covered | 1-40 | unreadable: 7")
    j.bars = list(range(1, 41))
    done = [{"s": 4, "b": n, "k": "dyn", "set": []} for n in (1, 2, 3, 9)]
    text = R.report("Song", [b], [j], [], done, [({"s": 3, "b": 6, "k": "tie", "set": [1]}, "no such pitch")],
                    {4: ["12: odd"]}, [], R.to_check([b], done, [], 9))
    assert text.index("## Flöte 1") < text.index("## Oboe")
    assert "Piccolo (Reed 1)" in text and "dyn in bars 1-3, 9" in text and "bar 12: odd" in text
    assert "Look at: 1-3, 9 (red); 4, 8 (orange)" in text
    assert "**Check bar 6:**" in text and "**Unreadable in the scan:** p. 3-4 bars 1-40: 7" in text


def test_check_bars_get_their_colour_and_lose_it(tmp_path):
    bars = "<Measure><voice><Chord><Note><pitch>60</pitch></Note></Chord><Rest/></voice></Measure>" * 4
    mscx = tmp_path / "combined.mscx"
    mscx.write_text(f"<museScore><Score><Staff id='3'>{bars}</Staff><Staff id='4'>{bars}</Staff></Score></museScore>")
    b = book()
    b.staves = [R.Staves("Klavier", "Piano", [3, 4])]
    b.index = [{"bar": 4, "check": True}, {"bar": 3, "check": False}, {"bar": 9, "check": True}]
    R.colour_bars(mscx, [b], R.to_check([b], [{"s": 4, "b": 1, "k": "dyn", "set": []}], [], 4))
    tree, score = R.E.load(str(mscx))
    of = lambda s, n: {tuple(int(c.get(k)) for k in "rgb") for c in R.E.bar(score, s, n).iter("color")}  # noqa: E731
    red, orange = R.E.CHECK
    assert [of(3, n) for n in range(1, 5)] == [of(4, n) for n in range(1, 5)] == [{red}, {orange}, set(), {orange}]
    score.find(".//Note").append(R.E.etree.Element("color", r="0", g="0", b="255", a="255"))
    assert R.E.uncolour(score, R.E.CHECK) == 12 and [c.get("b") for c in score.iter("color")] == ["255"]


def test_a_correction_that_did_not_fit_is_a_check_bar():
    b = book()
    s = b.staves[0]
    refused = [({"s": s.ids[0], "b": 5, "k": "tie", "set": [1]}, "no such pitch"),
               ({"s": s.ids[0], "b": 7, "k": "artic", "set": []}, R.HOUSE_RULE), ("junk", "not understood")]
    assert R.to_check([b], [], refused, 9)[s.ids[0]] == (set(), {5})


def test_hand_corrected_file_is_kept(tmp_path):
    work, target, state = tmp_path / "work", tmp_path / "combined_checked.mscz", tmp_path / "sha"
    work.mkdir()
    (work / "combined.mscx").write_text("one")
    R.save_checked(work, target, state)
    R.save_checked(work, target, state)
    assert len(list(tmp_path.glob("*.mscz"))) == 1
    target.write_bytes(b"corrected by hand")
    R.save_checked(work, target, state)
    kept = [f for f in tmp_path.glob("*.mscz") if f != target]
    assert len(kept) == 1 and kept[0].read_bytes() == b"corrected by hand"


def test_parse_claude_usage():
    text = "Current session: 29% used · 3h 2m of 5h\nCurrent week (all models): 4% used · day 7 of 7"
    assert U.parse_claude(text) == {"five_hour": 29, "week": 4} and U.parse_claude("offline") == {}


def test_hints_name_only_odd_bars_of_the_call():
    found = {3: ["4: [length] voice 1 fills 3 of 4 quarters", "5: [text] solo", "90: [length] far away"], 9: ["4: [tie] x"]}
    assert R.hints(found, [3], [4, 5]) == \
        "Our own rules find these bars odd, look at them twice: staff 3 bar 4 [length] voice 1 fills 3 of 4 quarters.\n"
    assert R.hints(found, [3], [6]) == ""


def test_codex_flags_only_what_this_version_knows(monkeypatch):
    monkeypatch.setattr(R.subprocess, "run", lambda *a, **k: Namespace(stdout="apps stable true\nnew_thing stable true\n"))
    R.codex_flags.cache_clear()
    flags = R.codex_flags()
    R.codex_flags.cache_clear()
    assert flags[:2] == ["--disable", "apps"] and flags.count("--disable") == 1 and "-c" in flags


def test_a_system_is_cut_above_its_beams_not_through_the_stems():
    import numpy as np
    import review_image as I
    dark = np.zeros((1000, 1000), bool)
    for top in (100, 600):                      # two staves of 60 rows
        dark[top:top + 61:15, 50:950] = True
    dark[380:600, 200:400:40] = True            # stems up to a beam far above the lower staff
    dark[370:380, 200:361] = True
    found = [I.System(1, [], [(t / 1000, (t + 60) / 1000)], (t / 1000, (t + 60) / 1000)) for t in (100, 600)]
    (_, upper_end), (lower_start, _) = I.cuts(dark, found, 60)
    assert 160 < lower_start.min() and lower_start[200:361].max() < 370 and (upper_end <= lower_start).all()
    assert not dark[lower_start, np.arange(1000)].any()
