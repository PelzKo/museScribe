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
