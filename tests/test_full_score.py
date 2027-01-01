"""The full score as a second reading of the notes (pipeline/full_score.py)."""
from fractions import Fraction as F
from types import SimpleNamespace

from lxml import etree

from omrbench.pipeline import bars as B
from omrbench.pipeline import full_score as FS
from omrbench.pipeline import vector_notes as VN

D = 12
HEAD = object()


def ev(x, value, voice=1, heads=(HEAD,)):
    return (x, F(value), voice, list(heads), 10)


def test_values_fill_the_bar_in_one_voice():
    evs = [ev(0, 1), ev(30, 1, 2), ev(60, 2)]
    assert [on for on, _ in VN.by_values(evs, F(4))] == [0, 1, 2]
    assert VN.by_values(evs[:2], F(4)) is None


def test_a_held_note_stands_beside_the_moving_voice():
    evs = [ev(0, 4, 0), ev(1, 2), ev(60, 2)]
    assert sorted((on, e[1]) for on, e in VN.by_values(evs, F(4))) == [(0, 2), (0, 4), (2, 2)]


def test_a_voice_without_its_rests_takes_the_columns_of_the_full_one():
    evs = [ev(0, 1, 1), ev(30, 1, 1), ev(60, 1, 1), ev(61, 1, 2), ev(90, 1, 1)]
    assert [on for on, e in VN.by_values(evs, F(4)) if e[2] == 2] == [2]


def test_a_triplet_is_the_run_around_its_3():
    evs = VN.triplets([ev(0, 1), ev(30, F(1, 2)), ev(40, F(1, 2)), ev(50, F(1, 2)), ev(80, 2)], [42])
    assert [e[1] for e in evs] == [1, F(1, 3), F(1, 3), F(1, 3), 2]


def chord(on, value, *notes, voice=1):
    return FS.Chord(F(on), F(value), voice, tuple((s, o, 0, False) for s, o in notes))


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
    assert FS.place_notes([plan], score, {}, D) == ({(0, 0, 0)}, {1})
    assert read(bar) == [(0, "C", 1), (1, "D", 1), (2, "F", F(1, 3)), (2 + F(1, 3), "F", F(1, 3)),
                         (2 + F(2, 3), "F", F(1, 3))]
    assert sum(B.voice_lengths(bar).values()) == 4 * D                  # a rest fills beat 4
    marks = {(el.tag, on) for on, el in B.onsets(bar) if el.tag == "direction" or el.find("grace") is not None}
    assert marks == {("direction", 2 * D), ("note", 2 * D)}
    assert len([n for n in bar.notes() if n.find("notations/slur") is not None]) == 1
    assert len([n for n in bar.notes() if n.findtext("time-modification/actual-notes") == "3"]) == 3


def test_a_missed_dot_in_the_score_changes_nothing():
    plan, bar = plan_of(note("C", 1) + note("E", 3))
    assert FS.place_notes([plan], {(1, 1): [chord(0, 1, ("C", 4)), chord(1, 2, ("E", 4))]}, {}, D) == (set(), {1})
    assert read(bar) == [(0, "C", 1), (1, "E", 3)]


def test_the_book_wins_where_the_score_rests():
    for chords, doubt in ([], {1}), ("slash", set()), (None, {1}):
        plan, bar = plan_of(note("C", 4))
        assert FS.place_notes([plan], {(1, 1): chords}, {}, D) == (set(), doubt)
        assert read(bar) == [(0, "C", 4)]


def test_a_held_note_gets_a_voice_of_its_own():
    head = (0, 10, 5, "œ", 20, "MaestroPercussion")
    staff = ("P", 1, [0, 5, 10, 15, 20], 0, [], [])
    up, held = [(F(n), (10 * n, F(1), 1, [head], 5)) for n in range(4)], (F(0), (0, F(4), 0, [head], 5))
    chords, _ = FS._chords([held, *up], staff, [], 0, [], {})
    assert sorted((c.voice, c.value) for c in chords) == [(1, 1)] * 4 + [(2, 4)] or \
        sorted((c.voice, c.value) for c in chords) == [(1, 4)] + [(2, 1)] * 4


def test_two_voices_go_into_two_streams():
    plan, bar = plan_of(note("C", 4))
    FS.place_notes([plan], {(1, 1): [chord(0, 4, ("C", 4), voice=2), chord(0, 2, ("G", 4)), chord(2, 2, ("A", 4))]}, {}, D)
    assert B.voice_lengths(bar) == {("1", "1"): 4 * D, ("1", "2"): 4 * D}


def test_the_page_decides_between_book_and_score():
    c, d, e = ([chord(0, 4, (x, 4))] for x in "CDE")
    same = {(n, 1): c for n in (2, 3, 4)}
    for own, notes, doubt in (c, "C", set()), (d, "D", set()), (e, "E", {1}):
        plan, bar = plan_of(note("C", 4))
        plan.chosen[0] += [plan_of(note("C", 4))[1] for _ in range(3)]
        plan.times *= 4
        page = {(0, 0, 0, 1): own, **{(0, 0, n - 1, 1): c for n, _ in same}}
        FSout = FS.place_notes([plan], {(1, 1): d, **same}, page, D)
        assert (read(bar), FSout[1]) == ([(0, notes, 4)], doubt)
    # a page that contradicts the score in most bars stands for bars in the wrong place: the score's notes
    plan, bar = plan_of(note("C", 4))
    assert FS.place_notes([plan], {(1, 1): d}, {(0, 0, 0, 1): c}, D) == ({(0, 0, 0)}, {1})
    assert read(bar) == [(0, "D", 4)]


def test_beams_across_two_staves_count_together():
    st = [0, 5, 10, 15, 20]
    calls = {"a": [ev(x, F(1, 2)) for x in (0, 40, 80, 120)], "b": [ev(x, F(1, 2), 2) for x in (20, 60, 100, 140)]}
    glyph = lambda c: (1, 1, 5, c, 20, "EngraverFontSet")  # noqa: E731
    sy = {"words": [], "curves": [], "staves": [("P", 1, st, 0, [glyph("œ")], ["a"]), ("P", 2, st, 0, [glyph("œ")], ["b"])]}
    order, seen = iter("ab"), {}
    keep = FS._events, FS._chords
    FS._events = lambda *_: calls[next(order)]
    FS._chords = lambda placed, staff, *_: (seen.setdefault(staff[1], [on for on, _ in placed]), {})
    try:
        FS._read_bar(sy, 0, 200, F(4), lambda *_: 0, lambda _: 0, {})
    finally:
        FS._events, FS._chords = keep
    assert seen == {1: [0, 1, 2, 3], 2: [F(1, 2), F(3, 2), F(5, 2), F(7, 2)]}


def test_a_wrong_octave_is_corrected():
    score = {(1, 1): [chord(n, 1, (s, 3)) for n, s in enumerate("CDEF")]}
    plan, bar = plan_of("".join(note(s, 1) for s in "CDEF"))
    FS.place_notes([plan], score, {}, D)
    assert [n.findtext("pitch/octave") for n in bar.notes()] == ["3"] * 4


def two_bars(first):
    """A plan of `first` and a bar where score and page agree, which shows that the bars stand in the right place."""
    plan, bar = plan_of(first)
    plan.chosen[0].append(plan_of(note("G", 4))[1])
    plan.times, plan.n = plan.times * 2, 2
    return plan, bar, [chord(0, 4, ("G", 4))]


def test_notes_neither_print_has_go():
    plan, bar, same = two_bars("".join(note(s, 1) for s in "CDEF"))
    assert FS.place_notes([plan], {(1, 1): [], (2, 1): same}, {(0, 0, 0, 1): [], (0, 0, 1, 1): same}, D) == ({(0, 0, 0)}, set())
    [rest] = bar.notes()
    assert rest.find("rest").get("measure") == "yes" and rest.findtext("duration") == str(4 * D)


def test_a_singers_cue_in_the_drum_book_goes_when_the_score_has_a_rest():
    plan, bar = plan_of(note("C", 4))
    assert FS.place_notes([plan], {(1, 1): []}, {}, D, drums=True) == ({(0, 0, 0)}, set())
    assert bar.notes()[0].find("rest") is not None
    plan, bar = plan_of(note("C", 4))
    bar.notes()[0].remove(bar.notes()[0].find("pitch"))         # a kit note stays, to be checked
    assert FS.place_notes([plan], {(1, 1): []}, {}, D, drums=True) == (set(), {1})



def test_a_page_reading_that_does_not_fill_the_bar_loses():
    plan, bar, same = two_bars("".join(note(s, 1) for s in "CDEF"))
    full, short = [chord(n, 1, ("A", 4)) for n in range(4)], [chord(n, F(1, 2), ("A", 4)) for n in range(4)]
    assert FS.place_notes([plan], {(1, 1): full, (2, 1): same}, {(0, 0, 0, 1): short, (0, 0, 1, 1): same}, D)[1] == {1}
    assert read(bar) == [(n, "A", 1) for n in range(4)]


def test_a_passage_a_bar_beside_the_score_is_moved():
    from omrbench.pipeline import assemble as A
    system = SimpleNamespace(piano_group=None, groups=lambda: [[None]])
    steps = iter("CDEFGABC")

    def plan(k, *kinds):
        bars = [B.rest_bar(1, 4 * D, D) if r == "r" else B.Bar(list(etree.fromstring(
            f"<measure>{note(next(steps), 4)}</measure>")), "crop", 1) for r in kinds]
        return A.SysPlan(system, k, len(bars), [(0, 1)] * len(bars), {0: bars}, [("4", "4")] * len(bars))

    def steps_of(plans):
        return "".join(b.notes()[0].findtext("pitch/step") or "-" for p in plans for b in p.chosen[0])
    # printed: C D, then rest, E F G, rest; in the output the rest between them stands after G
    plans = [plan(0, "n", "n"), plan(1, "n", "n", "n"), plan(2, "r", "r", "n")]
    assert steps_of(plans) == "CDEFG--A"
    score = {(bar, 1): [chord(0, 4, (s, 4))] if s != "-" else [] for bar, s in enumerate("CD-EFG-A", 1)}
    page = {(k, 0, i, 1): [chord(0, 4, (b.notes()[0].findtext("pitch/step"), 4))] if b.notes()[0].find("pitch") is not None
            else [] for k, p in enumerate(plans) for i, b in enumerate(p.chosen[0])}
    found = FS.offsets(plans, score, page)
    assert {k: v[0] for k, v in found.items()} == {0: 0, 1: 1, 2: 0}
    assert A.move_systems(plans, found, D) == 1
    assert steps_of(plans) == "CD-EFG-A" and sum(p.n for p in plans) == 8
    # no empty bar to give up on the other side: nothing moves
    assert A.move_systems(plans[:1], {0: (1, 0, 1)}, D) == 0


def test_a_double_sharp_is_written():
    from omrbench.pipeline import vector_notes as VN
    for alter, name in ((2, "double-sharp"), (-2, "flat-flat")):
        el = VN._note(("F", 5, alter, True), F(1), D, "1", 1, False, None)
        assert el.findtext("pitch/alter") == str(alter) and el.findtext("accidental") == name
