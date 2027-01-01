from fractions import Fraction as F

from lxml import etree

from omrbench.pipeline import bars as B
from omrbench.pipeline import vector_notes as VN

SP, TOP = 5.0, 100.0        # staff space and top line; glyph = (x, y, width, char, size)


def _head(x, y=110, ch="œ"):
    return (x, y, 6, ch, 20)


def _up(x, y=110):
    return (x + 6, y - 17, y)       # stem (x, top, bottom) right of the head


def test_read_bar_durations_from_flags_dots_and_rests():
    heads = [_head(10), _head(50), _head(80)]
    rest = (100, 110, 5, "Ó", 20)
    glyphs = heads + [rest, (18, 110, 2, ".", 20), (56, 93, 5, "j", 20)]
    stems = [_up(10), _up(50), _up(80)]
    evs = VN.read_bar(heads, [rest], glyphs, stems, [], TOP, SP, F(5))
    assert [(e[1], e[2]) for e in evs] == [(F(3, 2), 1), (F(1, 2), 1), (F(1), 1), (F(2), 1)]
    assert VN.read_bar(heads, [rest], glyphs, stems, [], TOP, SP, F(4)) is None      # does not fill the bar
    assert VN.read_bar(heads, [rest], glyphs, stems[1:], [], TOP, SP, F(5)) is None  # a head without a stem


def test_read_bar_two_voices():
    heads = [_head(10, 105), _head(10, 118, "˙"), _head(50, 105)]
    stems = [_up(10, 105), (10, 118, 135), _up(50, 105)]
    evs = VN.read_bar(heads, [], heads, stems, [], TOP, SP, F(2))
    assert sorted((e[1], e[2]) for e in evs) == [(F(1), 1), (F(1), 1), (F(2), 2)]


def test_key_signature_is_no_accidental():
    glyphs = [(0, 115, 8, "&", 20), (12, 110, 4, "b", 20), (16, 102, 4, "b", 20), (40, 110, 4, "#", 20), _head(46)]
    assert VN.key_signatures(glyphs, glyphs[:1], SP) == [(0, 0), (12, -2)]
    naturals = [(60, 0, 3, "n", 20, ""), (64, 0, 3, "n", 20, "")]
    assert VN.key_signatures(glyphs + naturals, glyphs[:1], SP)[-1] == (60, 0)      # the old key ends


def test_stacked_flats_of_a_chord_are_no_key():
    clef = (0, 115, 8, "&", 20)
    key, chord = [(12, 110, 4, "b", 20), (16, 102.5, 4, "b", 20)], [(40, 120, 4, "b", 20), (44, 112.5, 4, "b", 20)]     # Bb Eb; F Ab
    assert VN.key_signatures([clef, *key, *chord], [clef], SP, TOP) == [(0, 0), (12, -2)]


def test_crosses_and_slashes_in_one_bar():
    heads = [_head(10, 110, "Û"), _head(50, 102, "¿"), _head(80, 102, "¿")]
    stems = [(10, 115, 130), _up(50, 102), _up(80, 102)]        # the stem of a slash starts at its lower end
    assert [e[1] for e in VN.read_bar(heads, [], heads, stems, [], TOP, SP, F(3))] == [1, 1, 1]
    assert [e[1] for e in VN.read_bar(heads[1:2], [], heads, stems, [], TOP, SP, F(2))] == [2]       # drawn like a quarter
    assert [e[1] for e in VN.read_bar(heads[1:2], [], heads, [], [], TOP, SP, F(4))] == [4]


def test_slashes_without_stems_share_the_bar():
    beats = [_head(x, 110, "’") for x in (10, 40, 70, 100)]
    assert [e[1] for e in VN.read_bar(beats, [], beats, [], [], TOP, SP, F(4))] == [1] * 4
    assert [e[1] for e in VN.read_bar(beats[:2], [], beats, [], [], TOP, SP, F(4))] == [2, 2]       # 2/2
    chord = [_head(5, 105), _head(20, 105)]                 # two quarters, then slashes for the rest of the bar
    assert [e[1] for e in VN.read_bar(chord + beats[1:3], [], beats, [_up(5, 105), _up(20, 105)], [], TOP, SP, F(4))] == [1] * 4


def test_dots_that_lengthen_and_dots_that_do_not():
    second = [_head(10, 110), _head(16, 112.5)]
    dots = [(24, 107.5, 2, ".", 20), (24, 112.5, 2, ".", 20)]
    assert VN.value_dots(second + dots, second, TOP, SP) == dots                  # the dots of a second
    assert VN.value_dots(second + [(80, *d[1:]) for d in dots], second, TOP, SP) == []       # of a repeat barline
    assert VN.value_dots([_head(16, 110)] + dots, [_head(16, 110)], TOP, SP) == []           # close behind the last slash
    assert VN.value_dots([_head(10), (12, 120, 2, ".", 20)], [_head(10)], TOP, SP) == []     # staccato


def test_a_triplet_a_held_note_and_a_voice_without_its_rests():
    heads = [_head(x, 105) for x in (10, 20, 30, 50, 70, 90)]
    glyphs = heads + [(h[0] + 6, 88, 5, "j", 20) for h in heads[:3]]
    stems = [_up(h[0], 105) for h in heads]
    assert VN.read_bar(heads, [], glyphs, stems, [], TOP, SP, F(4)) is None
    evs = VN.read_bar(heads, [], glyphs, stems, [], TOP, SP, F(4), [22])
    assert [e[1] for e in evs] == [F(1, 3)] * 3 + [1] * 3
    held, late = _head(10, 120, "w"), _head(70, 118)
    evs = VN.read_bar(heads[3:] + [held], [], heads, stems, [], TOP, SP, F(4))
    assert evs is None                                      # the upper voice has three quarters only
    four = [_head(x, 105) for x in (10, 30, 50, 70)]
    evs = VN.read_bar(four + [held], [], four, [_up(h[0], 105) for h in four], [], TOP, SP, F(4))
    assert sorted((e[2], e[1]) for e in evs) == [(1, 1)] * 4 + [(2, 4)] or sorted((e[2], e[1]) for e in evs) == [(1, 4)] + [(2, 1)] * 4
    evs = VN.read_bar(four + [late], [], four, [_up(h[0], 105) for h in four] + [(70, 118, 135)], [], TOP, SP, F(4))
    assert [(e[1], bool(e[3])) for e in evs if e[2] == 2] == [(2, False), (1, False), (1, True)]      # rests nobody printed


def test_the_box_of_a_long_tie_reaches_away_from_the_head():
    head = _head(50, 110)
    assert VN.tied(head, [(0, 49, 111, 122)], SP) and not VN.tied(head, [(0, 49, 111, 130)], SP)
    assert not VN.tied(head, [(0, 30, 111, 114)], SP)


def test_rebuild_keeps_the_other_staff_and_the_marks():
    m = etree.fromstring(
        "<measure><note><pitch><step>C</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice><staff>1</staff>"
        "<notations><fermata/></notations></note><backup><duration>8</duration></backup>"
        "<note><pitch><step>C</step><octave>3</octave></pitch><duration>8</duration><voice>5</voice><staff>2</staff></note></measure>")
    bar = B.Bar(list(m), "crop", 2)
    VN.rebuild(bar, 1, [(F(1), 1, [("C", 5, 1, True), ("E", 5, 0, False)]), (F(1), 1, [])], 4)
    assert [(on, n.findtext("staff"), n.findtext("pitch/step"), n.findtext("duration")) for on, n in B.onsets(bar) if n.tag == "note"] \
        == [(0, "1", "C", "4"), (0, "1", "E", "4"), (4, "1", None, "4"), (0, "2", "C", "8")]
    first = bar.notes()[0]
    assert first.find("notations/fermata") is not None and first.findtext("accidental") == "sharp"
