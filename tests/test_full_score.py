"""The full score as a second reading of the notes (pipeline/full_score.py)."""
from fractions import Fraction as F
from types import SimpleNamespace

from lxml import etree

from omrbench.pipeline import bars as B
from omrbench.pipeline import full_score as FS

D = 12
HEAD = object()


def ev(x, value, voice=1, heads=(HEAD,)):
    return (x, F(value), voice, list(heads), 10)


def test_values_fill_the_bar_in_one_voice():
    evs = [ev(0, 1), ev(30, 1, 2), ev(60, 2)]
    assert [on for on, _ in FS._by_values(evs, F(4))] == [0, 1, 2]
    assert FS._by_values(evs[:2], F(4)) is None


def test_a_held_note_stands_beside_the_moving_voice():
    evs = [ev(0, 4, 0), ev(1, 2), ev(60, 2)]
    assert sorted((on, e[1]) for on, e in FS._by_values(evs, F(4))) == [(0, 2), (0, 4), (2, 2)]


def test_a_voice_without_its_rests_takes_the_columns_of_the_full_one():
    evs = [ev(0, 1, 1), ev(30, 1, 1), ev(60, 1, 1), ev(61, 1, 2), ev(90, 1, 1)]
    assert [on for on, e in FS._by_values(evs, F(4)) if e[2] == 2] == [2]


def test_a_triplet_is_the_run_around_its_3():
    evs = FS._triplets([ev(0, 1), ev(30, F(1, 2)), ev(40, F(1, 2)), ev(50, F(1, 2)), ev(80, 2)], [42])
    assert [e[1] for e in evs] == [1, F(1, 3), F(1, 3), F(1, 3), 2]


def chord(on, value, *notes, voice=1):
    return FS.Chord(F(on), F(value), voice, tuple((s, o, 0, False) for s, o in notes), ())


def plan_of(xml: str, staves=1):
    bar = B.Bar(list(etree.fromstring(f"<measure>{xml}</measure>")), "crop", staves)
    system = SimpleNamespace(piano_group=None, groups=lambda: [[None] * staves])
    return SimpleNamespace(system=system, chosen={0: [bar]}, times=[("4", "4")], n=1), bar


def note(step, dur, extra="", tail=""):
    return (f"<note>{extra}<pitch><step>{step}</step><octave>4</octave></pitch><duration>{dur * D}</duration>"
            f"<voice>1</voice>{tail}</note>")


def read(bar):
    return [(F(on, D), n.findtext("pitch/step"), F(int(n.findtext("duration")), D)) for on, n in B.onsets(bar)
            if n.tag == "note" and n.find("rest") is None and n.find("grace") is None]


def test_the_scores_notes_replace_a_bar_that_differs_and_keep_its_marks():
    slur = '<notations><slur type="start" number="1"/></notations>'
    grace = "<note><grace/><pitch><step>B</step><octave>4</octave></pitch><voice>1</voice></note>"
    mark = "<direction><direction-type><dynamics><f/></dynamics></direction-type></direction>"
    plan, bar = plan_of(note("C", 1, tail=slur) + note("D", 1) + mark + grace + note("E", 2))
    score = {(1, 1): [chord(0, 1, ("C", 4)), chord(1, 1, ("D", 4)), chord(2, F(1, 3), ("F", 4)),
                      chord(2 + F(1, 3), F(1, 3), ("F", 4)), chord(2 + F(2, 3), F(1, 3), ("F", 4))]}
    assert FS.place_notes([plan], score, D) == ({(0, 0, 0)}, set())
    assert read(bar) == [(0, "C", 1), (1, "D", 1), (2, "F", F(1, 3)), (2 + F(1, 3), "F", F(1, 3)),
                         (2 + F(2, 3), "F", F(1, 3))]
    assert sum(B.voice_lengths(bar).values()) == 4 * D                  # a rest fills beat 4
    marks = {(el.tag, on) for on, el in B.onsets(bar) if el.tag == "direction" or el.find("grace") is not None}
    assert marks == {("direction", 2 * D), ("note", 2 * D)}
    assert len([n for n in bar.notes() if n.find("notations/slur") is not None]) == 1
    assert len([n for n in bar.notes() if n.findtext("time-modification/actual-notes") == "3"]) == 3


def test_the_book_wins_where_the_score_rests_or_is_an_octave_off():
    for chords, doubt in ([], {1}), ([chord(0, 4, ("C", 5))], set()), ("slash", set()), (None, {1}):
        plan, bar = plan_of(note("C", 4))
        assert FS.place_notes([plan], {(1, 1): chords}, D) == (set(), doubt)
        assert read(bar) == [(0, "C", 4)]


def test_two_voices_go_into_two_streams():
    plan, bar = plan_of(note("C", 4))
    FS.place_notes([plan], {(1, 1): [chord(0, 4, ("C", 4), voice=2), chord(0, 2, ("G", 4)), chord(2, 2, ("A", 4))]}, D)
    assert B.voice_lengths(bar) == {("1", "1"): 4 * D, ("1", "2"): 4 * D}
