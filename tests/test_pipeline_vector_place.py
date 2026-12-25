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


def test_drawn_curves_replace_the_read_slurs():
    from types import SimpleNamespace as O
    from omrbench.pipeline import assemble as A
    from omrbench.pipeline.vector import Event, SlashBar
    read = _note(extra='<notations><slur type="start" number="1"/></notations>')      # read there, not drawn
    notes = {(1, 10, 5.0): [read], (1, 10, 30.0): [_note()], (2, 10, 5.0): [_note()], (2, 10, 30.0): [_note()]}
    line = O(top=10, interline=5)
    plans = [O(system=O(page=n, logical=[1], groups=lambda: [[line]]), chosen={0: []}) for n in (1, 2)]
    ev = lambda x, **k: Event(x, "head", 0, **k)  # noqa: E731
    marks = [SlashBar(1, 0, 40, 10, 30, [ev(5.0), ev(30.0, slurs=[(None, True)])]),        # runs over the system end ...
             SlashBar(2, 0, 40, 10, 30, [ev(5.0, slurs_in=[True], slurs=[(30.0, True)]), ev(30.0)])]     # ... to the next first note
    assert A.place_slurs(plans, marks, notes) == 2
    found = [[(s.get("type"), s.get("number")) for s in n[0].findall("notations/slur")] for n in notes.values()]
    assert found == [[], [("start", "1")], [("stop", "1"), ("start", "2")], [("stop", "2")]]


def test_chord_added_degree_and_bass_only():
    m = chords.parse("Bbm7(add4)")[0][1]
    assert m[4] == "4" and chords.parse("E m") and chords.BASS.fullmatch("/F")
    h = chords.harmony(chords.Symbol(1, 0, 0, 1, 1, "C", 0, "major", "", add="9"))
    assert h.findtext("degree/degree-value") == "9"


def test_repeat_signs_are_two_dots_beside_a_line():
    st = [100, 105, 110, 115, 120]
    lines = [(50, 100, 120), (52, 100, 120), (200, 100, 120)]
    def dots(x):
        return [(x, 107.5, 2, ".", 19), (x, 112.5, 2, ".", 19)]
    glyphs = dots(55) + dots(194) + dots(120) + [(48, 107.5, 2, ".", 19)]       # 120: a chord of dotted notes; one dot alone
    assert VP.repeat_signs(glyphs, lines, st) == [(56, "repeat-start"), (195, "repeat-end")]


def test_a_multi_bar_rest_keeps_its_barlines():
    from types import SimpleNamespace as NS
    from omrbench.pipeline import assemble as A
    rest = B.rest_bar(1, 48, 12)
    rest.barlines = frozenset({"repeat-start", "repeat-end"})
    plan = A.SysPlan(NS(page=1, stacks=[], staves=[], groups=lambda: [[1]]), 0, n=1, xs=[(0, 100)], times=[("4", "4")],
                     chosen={0: [rest]}, mr={0: ("count", 3, 3)}, evidence=[(50, "count", 3, 3)])
    plan.drawn = True
    A.expand_multirests([plan], {}, 12, A.Stats())
    assert [set(b.barlines) for b in plan.chosen[0]] == [{"repeat-start"}, set(), {"repeat-end"}]


def test_the_lines_of_a_start_repeat_are_no_double_barline():
    def part():
        p = etree.fromstring("<part><measure/><measure/><measure/></part>")
        for i, xml in ((0, '<barline location="right"><bar-style>light-light</bar-style></barline>'),
                       (1, '<barline location="left"><repeat direction="forward"/></barline>'),
                       (1, '<barline location="right"><repeat direction="backward"/></barline>')):
            p[i].append(etree.fromstring(xml))
        return p
    parts = [part(), part()]
    M.share_barlines([[p] for p in parts], 3)
    assert [sorted(M._barline_marks(m)) for m in parts[0]] == [[], ["repeat-end", "repeat-start"], []]


def test_a_drawn_roll_goes_to_its_note_and_replaces_the_read_ones(monkeypatch):
    from types import SimpleNamespace as NS
    a, b = _note(dur=8, unpitched=True), _note(dur=8, unpitched=True)
    b.append(etree.fromstring('<notations><ornaments><tremolo type="single">3</tremolo></ornaments></notations>'))
    st = NS(top=100, bottom=120, interline=5)
    plan = NS(n=2, xs=[(0, 100), (100, 200)], chosen={0: [B.Bar([a], "crop"), B.Bar([b], "crop")]},
              system=NS(staves=[st], groups=lambda: [[st]]))
    monkeypatch.setattr(VP, "_pages", lambda *_: [(None, None, 1, [(48, 98, 6, "æ", 19)], 19)])
    monkeypatch.setattr(VP, "_on_page", lambda *_: [plan])
    monkeypatch.setattr(VP.V, "_system_of", lambda page, plans, y: plan)
    monkeypatch.setattr(VP.V, "_positions", lambda plan, gi, i, *_: [(50 + 100 * i, 0, None)])
    monkeypatch.setattr(VP.SL, "_drawings", lambda p: ([], [], [], [], [(52, 148, 122, 126)]))       # a tie from bar to bar
    assert VP.place_rolls([plan], [], None, 2, drums=True) == 1
    assert [n.findtext("notations/ornaments/tremolo") for n in (a, b)] == ["3", None]
    assert [n.find("notations/tied").get("type") for n in (a, b)] == ["start", "stop"]


def test_a_bar_without_a_drawn_note_is_a_rest(monkeypatch):
    from types import SimpleNamespace as NS
    st = NS(top=100, bottom=120, interline=5)
    plan = NS(n=3, xs=[(0, 100), (100, 200), (200, 300)], times=[("3", "4")] * 3,
              chosen={0: [B.Bar([_words("solo"), _note()], "crop") for _ in range(3)]}, system=NS(groups=lambda: [[st]]))
    glyphs = [(20, 105, 5, "3", 19), (20, 115, 5, "4", 19), (50, 105, 5, "∑", 19), (150, 135, 6, "œ", 19), (250, 110, 6, "·", 19)]
    monkeypatch.setattr(VP, "_pages", lambda *_: [(None, None, 1, glyphs, 19)])
    monkeypatch.setattr(VP, "_on_page", lambda *_: [plan])
    assert VP.clear_empty_bars([plan], [], None, 12) == 1
    assert [b.rest_only for b in plan.chosen[0]] == [True, False, False]        # a head on a ledger line; a diamond
    assert plan.chosen[0][0].items[0].tag == "direction"
    glyphs[-1] = (250, 110, 4, "¿", 15)         # a cue
    assert VP.clear_empty_bars([plan], [], None, 12) == 0 and VP.clear_empty_bars([plan], [], None, 12, cues=True) == 1


def test_drawn_crosses_and_diamonds_become_note_heads(monkeypatch):
    from types import SimpleNamespace as NS
    st = NS(top=100, bottom=120, interline=5)
    bar = B.Bar([_note("G", 4), _note("E", 5), _note("G", 4), _note("B", 4)], "crop")
    bar.items[1].insert(0, etree.Element("chord"))
    plan = NS(xs=[(0, 100)], chosen={0: [bar]}, system=NS(groups=lambda: [[st]]))
    glyphs = [(20, 115, 6, "¿", 19), (20, 102, 6, "œ", 19), (50, 115, 6, "œ", 19), (80, 110, 6, "·", 19)]
    monkeypatch.setattr(VP, "_pages", lambda *_: [(None, NS(), 1, glyphs, 19)])
    monkeypatch.setattr(VP, "_on_page", lambda *_: [plan])
    monkeypatch.setattr(VP.SL, "_drawings", lambda p: ([],))
    monkeypatch.setattr(VP.SL, "_staves", lambda h: [[100, 105, 110, 115, 120]])
    assert VP.place_heads([plan], [], None) == 2
    assert [n.findtext("notehead") for n in bar.notes()] == ["x", None, None, "diamond"]     # only the crossed note of the chord
    # slashes only onto as many notes: a written-out pattern stands over them (4 Guitar 16)
    glyphs[:] = [(20, 115, 13, "’", 19), (30, 115, 13, "’", 19), (50, 115, 13, "’", 19)]
    bar.items[:] = [_note("G", 4), _note("E", 5), _note("G", 4)]
    assert VP.place_heads([plan], [], None) == 3 and all(n.findtext("notehead") == "slash" for n in bar.notes())
    bar.items[:] = [_note("G", 4) for _ in range(8)]
    monkeypatch.setattr(VP, "match_columns", lambda plan, gi, i, si, events, at, page: zip(events, sorted(at)))
    assert VP.place_heads([plan], [], None) == 0


def test_a_head_beside_a_chord_finds_its_accidental_left_of_the_chord():
    clef, chord, moved = (0, 115, 8, "&", 20), (40, 120, 9, "w", 20), (49, 112.5, 6, "˙", 20)       # F, Ab
    flat = (30, 112.5, 4, "b", 20)
    assert VP._spell(moved, [clef], [clef, chord, moved, flat], 100, 5, {}, {}) == ("A", 4, -1, True)
    assert VP._spell(moved, [clef], [clef, moved, flat], 100, 5, {}, {})[2] == 0


def test_a_mark_between_two_staves_belongs_to_the_nearer_voice_or_to_both_hands():
    from omrbench.pipeline import vocal
    from omrbench.pipeline.layout import Staff, System
    staves = [Staff(1, 0, 100, 140, 0, 900), Staff(2, 0, 300, 340, 0, 900)]
    voices = System(page=1, id=1, staves=staves, stacks=[])
    voices.groups = lambda: [[staves[0]], [staves[1]]]
    assert vocal._owner(voices, 180) == (0, 1, "below")     # Ghost: under its singer
    assert vocal._owner(voices, 280) == (1, 1, "above")     # Anastasia: over its singer
    voices.groups = lambda: [staves]
    assert vocal._owner(voices, 280) == (0, 1, "below")     # a keyboard: between the hands


def test_small_dynamics_count_at_the_piano_only():
    """Ghost 1 bar 1: the harp's mf at the piano is the piano part's, the cue staff's ff is not."""
    from types import SimpleNamespace as NS

    from omrbench.pipeline import assemble as A
    cue, right, left = (NS(top=t, bottom=t + 40, interline=10) for t in (100, 200, 300))
    system = NS(page=1, piano_group=1, all_staves=[cue, right, left], staves=[cue, right, left], top=100, bottom=340,
                groups=lambda: [[cue], [right, left]])
    plan = NS(system=system, n=1, chosen={1: [None]}, xs=[(0, 500)])
    page = NS(number=1, systems=[system])
    assert A.piano_cue_dynamics([plan], page, [(50, 150, "ff"), (50, 255, "mf"), (900, 255, "p")]) == [(50, 255, "mf")]
