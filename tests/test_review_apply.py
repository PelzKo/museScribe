"""scripts/review_apply.py: corrections on a tiny score, and the search for the one MuseScore refuses."""
import json
import sys
from pathlib import Path

import pytest
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import review_apply as A  # noqa: E402
import review_edit as E  # noqa: E402

XML = """<museScore><Score><Part><Staff/><Instrument/></Part><Staff id="1">
<Measure><voice><TimeSig><sigN>2</sigN><sigD>4</sigD></TimeSig>
  <Chord><durationType>quarter</durationType><Lyrics><syllabic>begin</syllabic><text>a</text></Lyrics>
    <Articulation><subtype>articAccentAbove</subtype></Articulation><Note><pitch>60</pitch><tpc>14</tpc></Note></Chord>
  <Chord><durationType>quarter</durationType><Lyrics><syllabic>end</syllabic><text>round</text></Lyrics>
    <Note><LaissezVib/><pitch>62</pitch><tpc>16</tpc></Note></Chord></voice></Measure>
<Measure><voice><Chord><durationType>half</durationType><Note><pitch>62</pitch><tpc>16</tpc></Note>
  <Note><pitch>65</pitch><tpc>13</tpc></Note></Chord></voice></Measure>
<Measure><voice><Chord><durationType>half</durationType><Note><pitch>62</pitch><tpc>16</tpc></Note>
  <Note><pitch>65</pitch><tpc>13</tpc></Note></Chord></voice></Measure>
</Staff></Score></museScore>"""


@pytest.fixture
def score():
    return etree.fromstring(XML).find("Score")


def op(b, k, new, **more):
    return {"s": 1, "b": b, "k": k, "set": new, **more}


def run(score, *ops):
    return A.apply(score, A.in_order(ops))


def ties(score):
    return [(b, n.getparent().findtext("pitch")) for n, b, _, start in E.spanners(score, 1, "Tie") if start]


def test_new_notes_keep_marks_and_lyrics_of_the_bar(score):
    done, bad = run(score, op(1, "notes", "C#4/4 D4/4"))
    assert len(done) == 1 and not bad
    a, z = E.chords(score, 1, 1)
    assert a.findtext("Note/pitch") == "61" and a.findtext("Articulation/subtype") == "articAccentAbove"
    assert [c.findtext("Lyrics/text") for c in (a, z)] == ["a", "round"]


def test_tie_is_the_complete_list_and_never_doubled(score):
    run(score, op(1, "tie", [2]), op(2, "tie", [1]))
    assert ties(score) == [(1, "62"), (2, "62"), (2, "65")]
    assert score.find(".//LaissezVib") is None                 # MuseScore crashes on a note with both
    done, bad = run(score, op(2, "tie", [1]))
    assert done and not bad and ties(score) == [(1, "62"), (2, "62"), (2, "65")]
    run(score, op(1, "tie", []))
    assert ties(score) == [(2, "62"), (2, "65")]


def test_tie_on_one_note_of_a_chord_and_from_the_bar_before(score):
    run(score, op(1, "tie", [2]))
    done, bad = run(score, op(2, "notes", "D4~+F4/2"))
    assert done and not bad
    assert ties(score) == [(1, "62"), (2, "62")]


def test_lyrics_set_the_word_parts(score):
    done, bad = run(score, op(1, "lyrics", [[1, "all"], [2, "to-"]]), op(2, "lyrics", [[1, "night"]]))
    assert len(done) == 2 and not bad
    got = [(c.findtext("Lyrics/text"), c.findtext("Lyrics/syllabic")) for b in (1, 2) for c in E.chords(score, 1, b)]
    assert got == [("all", None), ("to", "begin"), ("night", "end")]
    run(score, op(1, "lyrics", [[1, "all"]]))
    assert E.chords(score, 1, 1)[1].find("Lyrics") is None


def test_empty_second_voice_and_arpeggio(score):
    done, bad = run(score, op(2, "notes", "C4/4 r/4", v=2))
    assert done and not bad and len(E.bar(score, 1, 2).findall("voice")) == 2
    (o,), junk = A.read_answer('{"s":1,"b":2,"k":"notes","v":2,"set":[]}')
    done, bad = run(score, o, op(2, "artic", [[1, ["arpeggio", "accent"]]]))
    assert len(done) == 2 and not bad and not junk and len(E.bar(score, 1, 2).findall("voice")) == 1
    assert len(E.chords(score, 1, 2)[0].findall("Arpeggio")) == 1


def test_removing_one_of_two_hairpins_with_the_same_end(score):
    run(score, op(2, "hairpin", [["cresc", 0, 3, 0]]))
    done, bad = run(score, op(1, "hairpin", [["cresc", 0, 3, 0]]), op(2, "hairpin", []))
    assert len(done) == 2 and not bad
    starts, ends = E.spanner_ends(score, 1)
    assert [b for _, b, _ in starts] == [1] and [b for _, b, _ in ends] == [3]
    assert E.drop_orphans(score, 1, "HairPin") == 0


def test_a_wrong_correction_leaves_the_staff_alone(score):
    before = etree.tostring(E.staff(score, 1))
    done, bad = run(score, op(1, "notes", "C4/4"), op(1, "artic", [[1, ["wiggle"]]]), op(1, "trem", [[7, 3]]),
                    op(9, "dyn", [["p", 0]]), {"s": 5, "b": 1, "k": "dyn", "set": []})
    assert not done and len(bad) == 5
    assert etree.tostring(E.staff(score, 1)) == before


def test_read_answer_keeps_the_last_and_reports_junk():
    ops, junk = A.read_answer("\n".join([
        json.dumps(op(1, "dyn", [["p", 0]])), json.dumps(op(1, "dyn", [["f", 0]])) + ",", '{"s":1,"b":2,"k":"dyn"',
        '{"s":1,"b":2,"k":"colour","set":[]}', '{"s":1,"b":"2","k":"dyn","set":[]}', "covered | 1-3 | unreadable: none"]))
    assert [o["set"] for o in ops] == [[["f", 0]]] and len(junk) == 3


def test_drum_names():
    drums = {"Snare": (38, "normal")}
    assert E._drum("Snare", drums) == (38, "normal")
    assert E._drum("Snare(cross)", drums) == (38, "cross")
    assert E._drum("drum55", drums) == (55, None) and E._drum("drum80(cross)", drums) == (80, "cross")
    with pytest.raises(KeyError):
        E._drum("C4", drums)


def test_apply_checked_drops_only_what_breaks_the_file(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    (base / "combined.mscx").write_text(XML)
    ops = [op(1, "dyn", [["p", 0]]), op(2, "dyn", [["ff", 0]]), op(3, "dyn", [["mf", 0]]), op(3, "fermata", [0]),
           op(2, "text", [["boom", 0]])]

    def health(mscx):                                  # stands in for MuseScore
        text = mscx.read_text()
        return (2 if "<subtype>ff<" in text or "boom" in text else 0), 0
    done, bad = A.apply_checked(base, tmp_path / "work", ops, health=health)
    assert sorted((o["b"], o["k"]) for o in done) == [(1, "dyn"), (3, "dyn"), (3, "fermata")]
    assert sorted((o["b"], o["k"]) for o, _ in bad) == [(2, "dyn"), (2, "text")]
    assert "mf" in (tmp_path / "work" / "combined.mscx").read_text() and "mf" not in (base / "combined.mscx").read_text()


def test_marks_the_answer_cannot_name_stay_and_words_get_their_line(score):
    chord = E.chords(score, 1, 1)[0]
    E.artic(chord, "stringsHarmonic")
    done, bad = run(score, op(1, "artic", [[1, ["closed"]]]), op(1, "lyrics", [[1, "ah"]]), op(2, "lyrics", [[1, "night"]]))
    assert len(done) == 3 and not bad
    assert [a.findtext("subtype") for a in chord.findall("Articulation")] == ["stringsHarmonic", "brassMuteClosed"]
    assert chord.findtext("Lyrics/ticks_f") == "1/4"                            # "ah" held to the second quarter
    assert E.chords(score, 1, 2)[0].findtext("Lyrics/ticks_f") == "1/2"         # "night" to the last bar
    run(score, op(2, "lyrics", [[1, "night"]]), op(3, "lyrics", [[1, "falls"]]))
    assert E.chords(score, 1, 2)[0].find("Lyrics/ticks_f") is None              # the next note has its own word


def test_drum_from_the_kit_file():
    """A hit the part has no drum for is written with a drum of its own; the name comes from drumkit.yaml."""
    assert E._drum("Open_Hi-Hat", {"Snare": (38, "normal")}) == (46, "xcircle")
    score = etree.fromstring(
        '<Score><Part><Staff id="1"/><Instrument><Drum pitch="38"><head>normal</head><line>3</line><voice>0</voice>'
        '<name>Snare</name><stem>1</stem></Drum></Instrument></Part><Staff id="1"><Measure><voice><Chord>'
        '<durationType>whole</durationType><Note><pitch>46</pitch></Note></Chord></voice></Measure></Staff></Score>')
    E.complete_kit(score, 1)
    assert E.drum_map(score, 1) == {"Snare": (38, "normal"), "Open Hi-Hat": (46, "xcircle")}
    assert score.findtext(".//Drum[@pitch='46']/line") == "-1"


def test_a_wrong_tie_over_the_barline_does_not_cost_the_notes(score):
    done, bad = run(score, op(1, "notes", "r4 C#4/4~"))
    assert len(done) == 1 and [b[0]["k"] for b in bad] == ["tie"] and not ties(score)
    assert E.chords(score, 1, 1)[0].findtext("Note/pitch") == "61"


def test_playing_words_are_german_like_in_the_pipeline(score):
    done, bad = run(score, op(1, "text", [["Cup Mute", 0], ["to St. Mute", 1]]), op(3, "text", [["pizz.", 0]]), op(2, "text", [["Open", 0], ["dolce", 0]]))
    assert len(done) == 3 and not bad
    assert [(x.findtext("text"), x.findtext("playTechType")) for x in score.iter("PlayTechAnnotation")] == [
        ("gedämpft", "mute"), ("offen", "open"), ("pizz.", "pizzicato")]
    assert [x.findtext("text") for x in score.iter("StaffText")] == ["dolce"]
