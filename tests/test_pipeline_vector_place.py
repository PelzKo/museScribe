from lxml import etree

from omrbench import musicxml as M
from omrbench.pipeline import bars as B
from omrbench.pipeline import chords
from omrbench.pipeline import vector_place as VP


def _note(step="B", octave=4, head="", dur=2, staff=1, extra="", unpitched=False):
    pitch = (f"<unpitched><display-step>{step}</display-step><display-octave>{octave}</display-octave></unpitched>"
             if unpitched else f"<pitch><step>{step}</step><octave>{octave}</octave></pitch>")
    return etree.fromstring(f"<note>{pitch}<duration>{dur}</duration><voice>{staff}</voice>"
                            + (f"<notehead>{head}</notehead>" if head else "") + f"<staff>{staff}</staff>{extra}</note>")


def _words(text):
    return etree.fromstring(f"<direction><direction-type><words>{text}</words></direction-type></direction>")


def _tags(bar):
    return [[m.tag for t in B._marks(n) for m in t] for n in bar.notes()]


def test_slash_style_only_around_slashes():
    root = etree.fromstring("<score><part><measure/></part></score>")
    m = root.find("part/measure")
    m.extend([_note("G"), _note(head="slash"), _note(head="diamond"), _note("F", 5, "diamond"), _note(head="slash")])
    assert M.slash_style(root) == 2
    assert [x.find("measure-style/slash").get("type") if x.tag == "attributes" else x.findtext("notehead") for x in m] \
        == [None, "start", "slash", "diamond", "stop", "diamond", "start", "slash", "stop"]


def test_hihat_marks_go_on_over_a_fill_until_another_sound():
    def bar(*texts, marks=("", "")):
        ns = [_note("G", 5, unpitched=True) for _ in range(2)]
        for n, k in zip(ns, marks):
            if k:
                B.put_marks(n, [k])
        return B.Bar([_words(t) for t in texts] + ns, "drums")
    bars = [bar(marks=("stopped", "open")), bar("sim."), bar("Fill"), bar(), bar("Open H.H."), bar()]
    B.apply_sim(bars)
    assert [_tags(b) for b in bars] == [[["stopped"], ["open"]]] * 4 + [[[], []]] * 2


def test_sim_per_staff_ignores_rests_in_the_other_hand():
    def bar(mark, *items):
        right = [_note() for _ in range(2)]
        for n in right:
            if mark:
                B.put_marks(n, [mark])
        back = etree.fromstring("<backup><duration>4</duration></backup>")
        left = etree.fromstring("<note><rest/><duration>4</duration><voice>5</voice><staff>2</staff></note>")
        return B.Bar([*items, *right, back, left], "crop", 2)
    bars = [bar("staccato"), bar("", _words("sim.")), bar("")]
    B.apply_sim(bars)
    assert all(_tags(b)[:2] == [["staccato"]] * 2 for b in bars)


def test_double_lines_need_two_full_height_lines():
    v = [(100, 10, 30), (150, 10, 30), (152.5, 10, 30), (200, 10, 30), (202, 10, 20)]
    assert VP.double_lines(v, 10, 30) == [152.5]


def test_spell_by_clef_key_and_accidental():
    clef, carried, key = [(0, 25, 8, "&", 20)], {}, VP._key_alters(-1)
    head = lambda x, y: (x, y, 6, "œ", 20)      # noqa: E731
    assert VP._spell(head(50, 20), clef, [], 10, 5, carried, key) == ("B", 4, -1, False)      # key of F
    natural = [(43, 20, 4, "n", 20)]
    assert VP._spell(head(50, 20), clef, natural, 10, 5, carried, key) == ("B", 4, 0, True)
    assert VP._spell(head(80, 20), clef, [], 10, 5, carried, key) == ("B", 4, 0, False)       # carried on


def test_close_slurs_only_open_ones():
    a = _note(extra='<notations><slur type="start" number="1"/></notations>')
    b, c = _note(), _note(extra='<notations><slur type="stop" number="1"/></notations>')
    assert VP.close_slurs([("a", "c")], {"a": [a], "c": [c]}) == 0
    assert VP.close_slurs([("a", "b")], {"a": [a], "b": [b]}) == 1
    assert b.find("notations/slur").get("type") == "stop"


def test_chord_added_degree_and_bass_only():
    m = chords.parse("Bbm7(add4)")[0][1]
    assert m[4] == "4" and chords.parse("E m") and chords.BASS.fullmatch("/F")
    h = chords.harmony(chords.Symbol(1, 0, 0, 1, 1, "C", 0, "major", "", add="9"))
    assert h.findtext("degree/degree-value") == "9"
