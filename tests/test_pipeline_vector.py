from fractions import Fraction as F

from omrbench.pipeline import assemble as A
from omrbench.pipeline import bars as B
from omrbench.pipeline import vector as SL


def test_slash_bar_rhythm_ties_and_kept_directions():
    old = B.rest_bar(1, 8, 2)
    from lxml import etree
    old.items.insert(0, etree.fromstring("<harmony><root><root-step>F</root-step></root><kind>major</kind></harmony>"))
    sb = SL.SlashBar(1, 0, 100, 0, 20, [SL.Event(0, "rest", F(1)), SL.Event(10, "slash", F(3, 2)),
                                        SL.Event(20, "slash", F(1, 2), tie_start=True),
                                        SL.Event(30, "slash", F(1), tie_stop=True)])
    assert sb.length == 4
    bar = A.slash_bar(sb, old, 2)
    notes = bar.notes()
    assert bar.items[0].tag == "harmony" and len(notes) == 4
    assert [n.findtext("duration") for n in notes] == ["2", "3", "1", "2"]
    assert notes[1].findtext("type") == "quarter" and notes[1].find("dot") is not None
    assert notes[1].findtext("notehead") == "slash" and notes[0].find("rest") is not None
    assert notes[2].find("tie").get("type") == "start" and notes[3].find("notations/tied").get("type") == "stop"
    assert A.slash_bar(SL.SlashBar(1, 0, 1, 0, 1, [SL.Event(0, "slash", F(5, 4))]), old, 2) is None
    marked = A.slash_bar(SL.SlashBar(1, 0, 1, 0, 1, [SL.Event(0, "slash", F(4), marks=["accent", "accent"])]), old, 2)
    assert [a.tag for a in marked.notes()[0].find("notations/articulations")] == ["accent"]


def _bar(text=None, notes=("C4",)):
    from lxml import etree
    items = []
    if text:
        items.append(etree.fromstring(f"<direction><direction-type><words>{text}</words></direction-type></direction>"))
    for p in notes:
        items.append(etree.fromstring(f"<note><pitch><step>{p[0]}</step><octave>{p[1]}</octave></pitch>"
                                      "<duration>4</duration><voice>1</voice></note>"))
    return B.Bar(items, "crop")


def test_the_full_scores_letters_replace_the_parts():
    plan = A.SysPlan(None, 0, n=3)
    plan.chosen = {0: [_bar(), _bar(), _bar()]}
    A.set_letters([plan], {1: "A"})
    A.set_letters([plan], None)             # the score lacks the song: the letters stay
    A.set_letters([plan], {3: "B", 9: "C"})
    assert [[r.text for d in b.items for r in d.iter("rehearsal")] for b in plan.chosen[0]] == [[], [], ["B"]]


def test_patch_octaves_from_loco_8va_until_loco():
    plan = A.SysPlan(None, 0, n=4)
    plan.chosen = {0: [_bar(), _bar("STR. ENS. (loco &amp; 8va)"), _bar(), _bar("STR. ENS. (loco)")]}
    A.patch_octaves([plan], A.Stats())
    octs = [b.notes()[0].findtext("pitch/octave") for b in plan.chosen[0]]
    assert octs == ["4", "5", "5", "4"]
    shift = [[o.get("type") for d in b.items for o in d.findall("direction-type/octave-shift")] for b in plan.chosen[0]]
    assert shift[1] == ["down"] and shift[3] == ["stop"]
    plan.chosen = {0: [_bar("STR. ENS. (loco &amp; 8vb)"), _bar("STR. ENS. (loco &amp; 8va)"), _bar("+Vc. (8vb)")]}
    A.patch_octaves([plan], A.Stats())
    assert [b.notes()[0].findtext("pitch/octave") for b in plan.chosen[0]] == ["3", "5", "5"]
    assert [[o.get("type") for d in b.items for o in d.findall("direction-type/octave-shift")] for b in plan.chosen[0]] == [
        ["up"], ["stop", "down"], ["stop"]]        # MuseScore drops a line without an end (Ghost 22 Utility)
    plan.chosen = {0: [_bar("STR. ENS. (loco &amp; 8vb)"), _bar("REVERSE CYM."), _bar("OBOE (legato)")]}
    A.patch_octaves([plan], A.Stats())      # ends at the next patch name, not at an effect
    assert [b.notes()[0].findtext("pitch/octave") for b in plan.chosen[0]] == ["3", "3", "4"]


def test_a_known_pickup_bar_is_not_dropped_before_the_first_number():
    from types import SimpleNamespace as NS
    rests = [B.rest_bar(1, 48, 12) for _ in range(2)] + [_bar(), _bar()]
    plan = A.SysPlan(NS(page=1, stacks=[]), 0, n=4, xs=[(i, i + 1) for i in range(4)], times=[("4", "4")] * 4)
    for pickup, n in ((True, 4), (False, 3)):
        plan.chosen, plan.n, plan.xs, plan.times, plan.printed = {0: list(rests)}, 4, [(i, i + 1) for i in range(4)], [("4", "4")] * 4, {2: 2, 3: 3}
        A.align_bars([plan], 12, A.Stats(), pickup=pickup)
        assert plan.n == n


def test_a_book_that_does_not_count_the_pickup_bar_stays_whole():
    from types import SimpleNamespace as NS
    plan = A.SysPlan(NS(page=1, stacks=[]), 0, n=8, xs=[(i, i + 1) for i in range(8)], times=[("4", "4")] * 8,
                     printed={2: 2, 4: 4, 6: 6}, chosen={0: [_bar() for _ in range(8)]})
    stats = A.Stats()
    A.align_bars([plan], 12, stats, song_end=8, pickup=False)
    assert plan.n == 8 and plan.printed == {2: 3, 4: 5, 6: 7} and not stats.surplus


def test_low_octaves_one_line_per_run():
    from types import SimpleNamespace as NS
    plan = A.SysPlan(None, 0, n=3)
    plan.chosen = {0: [_bar(notes=("C4", "D4")), _bar(notes=("E4",)), _bar(notes=("F4",))]}
    notes = [n for b in plan.chosen[0] for n in b.notes()]
    marks = [NS(page=1, top=0, events=[NS(x=k, low=k in (1, 2)) for k in range(4)])]
    A.low_octaves([plan], marks, {(1, 0, k): [n] for k, n in enumerate(notes)})
    assert [n.findtext("pitch/octave") for n in notes] == ["4", "3", "3", "4"]
    assert [[(o.get("type")) for d in b.items if d.tag == "direction" for o in d.iter("octave-shift")]
            for b in plan.chosen[0]] == [["up"], ["stop"], []]


def test_add_direction_keeps_order_so_hairpins_pair():
    from lxml import etree
    bar = _bar(notes=("C4",))
    for kind, on in (("crescendo", 0), ("stop", 2)):
        d = etree.Element("direction")
        etree.SubElement(etree.SubElement(d, "direction-type"), "wedge", type=kind)
        B.add_direction(bar, d, on, None)
    kinds = [w.get("type") for d in bar.items for w in d.findall("direction-type/wedge")]
    assert kinds == ["crescendo", "stop"]


def test_repeat_copies_the_bar_before_by_printed_number():
    plan = A.SysPlan(None, 0, n=4)
    plan.chosen = {0: [_bar(notes=("C4",)), _bar(notes=("D4",)), _bar("sim.", notes=()), _bar(notes=())]}
    A.apply_repeats([plan], [SL.Repeat(1, 0, 0, 1, number=3), SL.Repeat(1, 0, 0, 1, number=4)], A.Stats())
    bars = plan.chosen[0]
    assert [b.notes()[0].findtext("pitch/step") for b in bars] == ["C", "D", "D", "D"]
    assert bars[2].items[-1].tag == "direction"          # the bar keeps its own text


def test_barlines_dedupe_double_bars():
    v = [(50, 0, 40), (51.5, 0, 40), (100, 0, 40), (30, 5, 20)]        # double bar; a stem
    assert SL._barlines(v, 0, 40, 0, 200) == [50, 100]


def test_copy_ties_from_audiveris_by_onset_and_pitch():
    from lxml import etree
    aud = _bar(notes=("C4", "D4"))
    aud.items[0].insert(2, etree.Element("tie", type="start"))
    crop = _bar(notes=("C4", "D4"))
    assert B.copy_ties(crop, aud) == 1
    n = crop.notes()[0]
    assert [c.tag for c in n][:3] == ["pitch", "duration", "tie"] and n.find("notations/tied").get("type") == "start"
    assert crop.notes()[1].find("tie") is None


def test_copy_marks_from_audiveris_only_onto_unmarked_notes():
    from lxml import etree
    aud, crop = _bar(notes=("C4", "D4")), _bar(notes=("C4", "D4"))
    for n, marks in zip(aud.notes(), (["accent", "staccato"], ["tenuto"])):
        etree.SubElement(etree.SubElement(n, "notations"), "articulations").extend(etree.Element(m) for m in marks)
    etree.SubElement(etree.SubElement(crop.notes()[1], "notations"), "articulations").append(etree.Element("staccato"))
    assert B.copy_marks(crop, aud) == 1
    assert [[a.tag for a in n.find("notations/articulations")] for n in crop.notes()] == [["accent"], ["staccato"]]


def test_the_piano_reductions_music_font_is_read_as_the_other_books():
    from types import SimpleNamespace as NS

    def text(chars, font="AAAA+EngraverFontSet"):
        span = {"font": font, "chars": [{"c": c} for c in chars]}
        SL.text_spans(NS(get_text=lambda kind: {"blocks": [{"lines": [{"spans": [span]}]}]}))
        return "".join(c["c"] for c in span["chars"])
    assert text("ÏúÎ·À>Õ") == "œ˙Œ∑¿>’"
    assert text("œ·ß") == "œ·ß"                             # a diamond and sfz in the other books
    assert text("Ï", font="AAAA+TimesNewRoman") == "Ï"
    assert text("Û’&") == "Û’&"                             # a page of the other books with slashes only


def test_read_marks_from_glyphs():
    import pymupdf
    from types import SimpleNamespace as NS

    def ch(c, x, y, w=7.2):
        return {"c": c, "bbox": (x, y - 10, x + w, y + 10), "origin": (x, y)}
    lines = [{"type": "s", "rect": None, "width": 0.5,
              "items": [("l", pymupdf.Point(50, y), pymupdf.Point(450, y))]} for y in (100, 105, 110, 115, 120)]
    lines.append({"type": "s", "rect": None, "width": 1.2,
                  "items": [("l", pymupdf.Point(250, 100), pymupdf.Point(250, 120))]})    # barline
    chars = [ch("œ", 100, 110), ch(">", 100, 125), ch(".", 102.4, 128, 2.4),     # accent + staccato below
             ch("œ", 150, 110), ch(".", 160, 107.5, 2.4),                         # augmentation dot
             ch("œ", 300, 130), ch("-", 300, 125),                                # ledger line
             ch("œ", 350, 105), ch("ﬂ", 350, 92, 14.4)]                           # accent + staccato (wide)
    page = NS(rect=NS(width=500), get_drawings=lambda: lines,
              get_text=lambda kind: {"blocks": [{"lines": [{"spans": [
                  {"font": "EngraverFontSet", "size": 20, "chars": chars}]}]}]})
    bars = SL.read_marks(page, NS(number=1, width=1000))
    assert [b.x0 for b in bars] == [100, 500]
    assert [[(e.marks, e.under) for e in b.events] for b in bars] == [
        [([], ["accent", "staccato"]), ([], [])], [([], []), (["accent", "staccato"], [])]]


def test_cue_text_of_instrument_parts():
    from types import SimpleNamespace as NS
    pl = NS(line=NS(right=500), staff=NS(left=100))
    for t in ["DMITRY:", "GLEB: (cont)", "+ Kbd", "w/ Hn, Tbn", "Cl 2/Bsn", "[to] 29", "attacca", "Fast applause Segue",
              "We hear you, comrades, the Revolution hears you."]:
        assert A._cue_text(t, pl), t
    for t in ["arco", "pizz.", "solo 1", "cresc.", "STR. ENS. (loco & 8va)", "Moderato"]:
        assert not A._cue_text(t, pl), t
    assert A._cue_text("Util.", NS(line=NS(right=90), staff=NS(left=100)))     # left of the staff


def test_single_tremolos():
    from lxml import etree
    bar = _bar(notes=("C4", "C4"))
    for n, kind in zip(bar.notes(), ("start", "stop")):
        orn = etree.SubElement(etree.SubElement(n, "notations"), "ornaments")
        etree.SubElement(orn, "tremolo", type=kind).text = "3"
    assert B.single_tremolos([bar]) == 2
    assert [t.get("type") for t in bar.items[0].iter("tremolo")] == ["single"]


def test_slash_bar_drum_voices():
    old = B.rest_bar(1, 8, 2)
    sb = SL.SlashBar(1, 0, 100, 0, 20, [SL.Event(0, "drum", F(2), voice=1, pos=("C5", "G5"), marks=["accent"]),
                                        SL.Event(50, "drum", F(2), voice=1, pos=("C5",)),
                                        SL.Event(0, "drum", F(3), voice=2, pos=("F4",)),
                                        SL.Event(70, "rest", F(1), voice=2)])
    assert sb.length == 4
    bar = A.slash_bar(sb, old, 2)
    assert [e.tag for e in bar.items] == ["note", "note", "note", "backup", "note", "note"]
    assert bar.items[3].findtext("duration") == "8"
    n = bar.items[1]
    assert n.find("chord") is not None and n.findtext("unpitched/display-step") == "G"
    assert bar.items[0].find("notations/articulations/accent") is not None and n.find("notations") is None
    assert bar.items[4].findtext("voice") == "2" and bar.items[4].findtext("stem") == "down"
    assert bar.items[4].find("dot") is not None and bar.items[5].find("rest") is not None


def test_place_sim_from_text_layer_into_the_bar_above():
    from types import SimpleNamespace as NS
    st = NS(id=1, top=100, bottom=140, interline=10, part=1)
    plan = A.SysPlan(NS(page=1, staves=[st], groups=lambda: [[st]]), 0, n=2)
    plan.xs = [(0, 100), (100, 200)]
    plan.chosen = {0: [_bar(), _bar()]}
    A.place_sim([plan], [(1, 150, 150, "sim."), (1, 150, 400, "sim.")])     # the second is no staff's
    assert [len(b.items) for b in plan.chosen[0]] == [1, 2]
    assert plan.chosen[0][1].items[0].findtext("direction-type/words") == "sim."


def test_apply_sim_uniform_pattern_goes_on_over_longer_bars():
    from lxml import etree
    pat = _bar(notes=("E2", "E2"))
    for n in pat.notes():
        etree.SubElement(etree.SubElement(n, "notations"), "articulations").append(etree.Element("accent"))
    bars = [pat, _bar("sim.", notes=("E2", "E2")), _bar(notes=("E2",) * 4), _bar(notes=())]
    assert B.apply_sim(bars) == 2
    assert all(n.find("notations/articulations/accent") is not None for b in bars[1:3] for n in b.notes())


def test_tie_curves_pair_a_head_with_the_same_height_in_the_next_column():
    from omrbench.pipeline.vector import _ties
    st = [100, 105, 110, 115, 120]                         # staff lines, space 5
    a, b = (10, 112.5, 5, "œ"), (10, 102.5, 5, "œ")        # a chord: two heads
    c = (40, 112.5, 5, "œ")                                # next column: only the lower one
    groups = [[a, b], [c], [(70, 110, 5, "œ")]]
    curves = [(16, 39, 114, 117),                          # a -> c: a tie
              (16, 39, 98, 101),                           # b -> nothing at its height: no tie
              (76, 199, 106, 109)]                         # last column off the system end
    found = list(_ties(curves, groups, st, right=200))
    assert [f[:2] for f in found] == [(0, a), (2, groups[2][0])]
    wide = [[(210, 133.2, 9, "w")], [(296, 133.2, 9, "w")]]     # Ghost 13 Reed 98: 8.7 high over a whole bar
    lines = [128.2, 133.2, 138.2, 143.2, 148.2]
    assert [f[0] for f in _ties([(217, 298.8, 120.9, 129.6)], wide, lines, 500)] == [0]
    chords = [[(278, 122, 9, "w"), (278, 140, 9, "w")], [(416, 122, 7, "œ"), (416, 140, 7, "œ")]]
    tall = [(285, 417.7, 106.7, 118.6), (285, 417.7, 143.8, 154.7)]     # Ghost 13 Piano 190: over 2 spaces high
    assert [f[1][1] for f in _ties(tall, chords, lines, 500)] == [122, 140]
    slur = [(282.5, 419.5, 143.8, 154.7)]      # ends at the middle of the head
    assert not list(_ties(slur, chords, lines, 500))
    off = [[(448, 141, 7, "œ")]]                # a slur to the next system, 8 over its head: no tie (Ghost 13 Reed 167)
    assert not list(_ties([(455, 499, 126, 133)], off, lines, 500))
    held = [[(400, 122, 9, "w"), (400, 140, 9, "w")], [(450, 150, 7, "œ")]]     # another voice goes on (13 Piano 136)
    assert [f[:2] for f in _ties([(406, 499, 107, 118.5), (412, 499, 126, 137)], held, lines, 500)] == \
        [(0, held[0][0]), (0, held[0][1])]
    assert not list(_ties([(403.5, 499, 107, 118.5)], held, lines, 500))        # from the middle: a slur


def test_a_label_of_who_plays_along_is_no_octave_patch():
    for label in "+Vc. (8va)", "Cl. (8va)", "(+vln 8va)", "Vc. (loco), Util: (loco &amp; 8va)":
        plan = A.SysPlan(None, 0, n=2)
        plan.chosen = {0: [_bar(), _bar(label)]}
        A.patch_octaves([plan], A.Stats())
        assert [n.findtext("pitch/octave") for n in plan.chosen[0][1].notes()] == \
            [n.findtext("pitch/octave") for n in plan.chosen[0][0].notes()]


def test_only_a_signature_between_two_barlines_is_no_bar():
    from omrbench.pipeline.vector import _only_signature
    st = [0, 5, 10, 15, 20]
    key = [(0, 15, "&"), (12, 0, "b"), (16, 7, "b"), (20, 3, "b"), (24, 10, "b")]
    assert _only_signature(key, st, 0, 40)
    assert not _only_signature(key + [(34, 10, "œ")], st, 0, 40)        # a note
    assert not _only_signature(key, st, 0, 120)                         # room for a bar
    assert not _only_signature([], st, 0, 40)
    assert not _only_signature([(3, 10, "4"), (3, 20, "4"), (20, -3, "2")], st, 0, 40)      # 4/4 and a two-bar rest


def test_slurs_join_columns_and_run_over_the_system_break():
    from omrbench.pipeline.vector import _slurs
    st = [100, 105, 110, 115, 120]
    groups = [[(x, y, 5, "œ")] for x, y in ((30, 110), (60, 105), (90, 105), (120, 100))]
    curves = [(5, 32.5, 90, 95), (33, 92, 85, 95), (63, 92, 85, 100), (122.5, 198, 85, 95), (5, 31, 90, 95), (124, 198, 85, 95)]
    #          from before        a slur            a tall tie          off the end          ties over the two breaks
    assert list(_slurs(curves, groups, st, 0, 200)) == [(None, 0, True), (0, 2, True), (3, None, True)]
    # from the note before the last to the end of the line: over it, or down to it
    assert list(_slurs([(92.5, 129, 80, 85), (92.5, 129, 80, 95)], groups, st, 0, 130)) == [(2, None, True), (2, 3, True)]


def test_a_curve_between_two_staves_belongs_to_the_heads_it_touches():
    from omrbench.pipeline.vector import _own_curves
    up, low = [100, 105, 110, 115, 120], [160, 165, 170, 175, 180]
    heads = {100: [[(30, 145, 5, "œ")], [(60, 145, 5, "œ")]], 160: [[(30, 190, 5, "œ")], [(60, 190, 5, "œ")]]}
    under = (32, 62, 149, 154)          # below the upper staff's low notes, nearer to the lower staff
    assert _own_curves([under], heads, [up, low]) == {100: [under], 160: []}


def test_continue_patterns_repeats_a_short_groove_over_a_longer_slash_bar():
    # R44: a 2/4 groove goes on over the 2/4 and 4/4 slash bars after it
    from types import SimpleNamespace as NS
    plan = A.SysPlan(NS(logical={0: 0}), 0, n=3, times=[("2", "4"), ("2", "4"), ("4", "4")])
    groove = _bar(notes=("D5", "F4"))                      # two quarters at D=4
    plan.chosen = {0: [groove, B.Bar([], "slash"), B.Bar([], "slash")]}
    A.continue_patterns([plan], 4, A.Stats())
    assert [len(b.notes()) for b in plan.chosen[0]] == [2, 2, 4]
    assert plan.chosen[0][2].source == "pattern"


def test_read_systems_skips_repeat_gaps_and_staff_end_signatures():
    # R44d: staff 0..400 (space 2): start repeat at 10 (clef / time before it), ":||:" at 200 / 202.5,
    # last barline 395 (courtesy time after it): two bars, 10-200 and 202.5-395
    from types import SimpleNamespace as NS
    pt = lambda x, y: NS(x=x, y=y)                                          # noqa: E731
    lines = [{"type": "s", "rect": NS(height=0, width=400), "width": 0.3,
              "items": [("l", pt(0, y), pt(400, y))]} for y in (100, 102, 104, 106, 108)]
    lines += [{"type": "s", "rect": NS(height=8, width=0), "width": 0.3,
               "items": [("l", pt(x, 100), pt(x, 108))]} for x in (10, 200, 202.5, 395)]
    page = NS(get_drawings=lambda: lines, rect=NS(width=400), get_text=lambda kind: {"blocks": []})
    [(top, bars, times)] = SL.read_systems(page, NS(width=400))
    assert bars == [(0, 200), (202.5, 395)] and times == []         # the first bar has the staff start (letters over the clef)


def test_scan_slash_bars_of_drum_books():
    from lxml import etree
    rest = lambda t: etree.fromstring(f"<note><rest/><duration>2</duration><type>{t}</type></note>")  # noqa: E731
    assert A._scan_slash(B.Bar([], "audiveris"))                                  # nothing read at all
    assert A._scan_slash(B.Bar([rest("quarter") for _ in range(4)], "crop"))      # homr: slashes as rests
    assert not A._scan_slash(B.Bar([rest("whole")], "crop"))                      # a printed rest
    assert not A._scan_slash(B.Bar([rest("quarter") for _ in range(4)], "audiveris"))
    assert not A._scan_slash(B.Bar([], "rest"))                                   # multi-rest filler
    assert not A._scan_slash(_bar())


def test_time_sigs_on_staff_lines():
    # R50a: staff lines 100..120 (space 5); "4" over "4" at x 50, "12" over "8" at x 200, a multi-rest "2" above
    st = [100, 105, 110, 115, 120]
    chars = [(50, 105, 4, "4"), (50, 115, 4, "4"), (200, 105, 4, "1"), (204, 105, 4, "2"), (202, 115, 4, "8"),
             (300, 95, 4, "2")]
    assert SL._time_sigs(chars, st) == [(50, ("4", "4")), (200, ("12", "8"))]
    shifted = [(200, st[1], 5, "0"), (205, st[1], 5, "1"), (202, st[3], 5, "7"), (300, st[2], 8, "C")]
    assert SL._time_sigs(shifted, st) == [(200, ("12", "8")), (300, ("2", "2"))]     # a font with shifted codes (Ghost 7)


def test_drawn_rest_counts_replace_the_ocr_ones():
    # Ghost 13 Trumpet: "16" over a multi-bar rest, read as 10 by the OCR; "4" is a time signature on the staff
    from types import SimpleNamespace as NS
    st = [100, 105, 110, 115, 120]
    chars = [(50, 105, 4, "4"), (50, 115, 4, "4"), (148, 95, 4, "1"), (152, 95, 4, "6"), (248, 95, 4, "2"), (300, 60, 4, "9")]
    counts = SL._counts(chars, st)
    assert counts == [(152, 16), (250, 2)]
    plan = A.SysPlan(NS(page=1, staves=[NS(top=100, interline=5)]), 0, n=3, xs=[(60, 100), (100, 250), (250, 400)],
                     mr={0: ("count", 7, 7), 1: ("count", 10, 10), 2: ("range", 5, 9)}, evidence=[(152, "count", 10, 10)])
    A.exact_counts([plan], {1: [(100, x, n, True) for x, n in counts]}, 12)
    assert plan.mr == {1: ("count", 16, 16), 2: ("range", 5, 9)}        # the "2" over a barline: a two-bar repeat
    assert plan.evidence == [(152, "count", 16, 16)]
    A.exact_counts([plan], {1: []}, 12)                                     # nothing drawn: the OCR's stay
    assert plan.mr[1] == ("count", 16, 16)


def test_dynamics_glyphs_merge_into_one_token():
    from types import SimpleNamespace as NS
    from omrbench.pipeline import vector

    def ch(c, x):
        return {"c": c, "bbox": (x, 100, x + 8, 110), "origin": (x, 110)}
    spans = [{"font": "EngraverFontSet", "size": 20, "chars": [ch("f", 10), ch("p", 18), ch("œ", 60)]},
             {"font": "EngraverFontSet", "size": 20, "chars": [ch("P", 200)]},
             {"font": "EngraverFontSet", "size": 20, "chars": [ch("s", 500), ch(" ", 508), ch("Í", 509)]},
             {"font": "EngraverFontSet", "size": 14, "chars": [ch("F", 300)]},           # cue size
             {"font": "MaestroTimes", "size": 20, "chars": [ch("s", 400)]}]           # text font
    page = NS(get_text=lambda kind: {"blocks": [{"lines": [{"spans": spans}]}]}, rect=NS(width=100))
    got = vector.read_dynamics_page(page, NS(width=200))
    assert [t for *_, t in got] == ["fp", "mp", "sfp"] and got[0][0] == (10 + 26) / 2 * 2


def test_hairpin_lines_tip_gives_the_kind():
    from types import SimpleNamespace as NS
    from omrbench.pipeline import vector
    P = lambda x, y: NS(x=x, y=y)  # noqa: E731
    dim = {"type": "s", "items": [("l", P(343, 500), P(447, 503.8)), ("l", P(447, 503.8), P(343, 507.5))]}
    cresc = {"type": "s", "items": [("l", P(470, 335.8), P(385, 339.5)), ("l", P(385, 339.5), P(470, 343.3))]}
    beam = {"type": "s", "items": [("l", P(10, 10), P(50, 10)), ("l", P(50, 10), P(50, 30))]}
    page = NS(get_drawings=lambda: [dim, cresc, beam], rect=NS(width=100))
    got = vector.read_hairpins_page(page, NS(width=100))
    assert [k for *_, k in got] == ["DIMINUENDO", "CRESCENDO"] and got[1][:2] == (385, 470)


def test_hollow_slashes_hold_the_chord_instead_of_the_pattern():
    def slashes(*evs):
        return A.slash_bar(SL.SlashBar(1, 0, 1, 0, 1, list(evs)), B.rest_bar(1, 16, 4), 4)
    pattern = _bar(notes=("C4", "D4"))
    for n in pattern.notes():
        n.find("duration").text = "8"
    held = slashes(SL.Event(0, "slash", F(4), hollow=True))
    strummed = slashes(*[SL.Event(k, "slash", F(1)) for k in range(4)])
    plan = A.SysPlan(type("S", (), {"logical": [0]})(), 0, n=3)
    plan.times, plan.chosen = [("4", "4")] * 3, {0: [pattern, held, strummed]}
    A.continue_patterns([plan], 4, A.Stats())
    assert [n.findtext("notehead") for n in plan.chosen[0][1].notes()] == ["diamond"]
    assert [n.findtext("pitch/step") for n in plan.chosen[0][2].notes()] == ["C", "D"]


def test_chord_symbol_just_left_of_the_barline_belongs_to_the_next_bar():
    from types import SimpleNamespace as NS

    from omrbench.pipeline import chords as CH
    st = NS(id=1, top=100, bottom=140, left=0, right=200, interline=10, part=1)
    plan = A.SysPlan(NS(page=1, staves=[st], groups=lambda: [[st]]), 0, n=2, times=[("4", "4")] * 2)
    plan.xs = [(0, 100), (100, 200)]
    plan.chosen = {0: [_bar(), _bar()]}
    page = NS(number=1, texts=[], chords=[])
    syms = [CH.Symbol(1, x, 80, 10, 10, "C", 0, "major", "") for x in (60, 90)]
    A.place_chords([plan], [page], syms, 4, A.Stats())
    assert [sum(e.tag == "harmony" for e in b.items) for b in plan.chosen[0]] == [1, 1]


def test_ties_and_marks_of_slashes_on_a_two_staff_part():
    from types import SimpleNamespace as NS
    from lxml import etree

    def slash(more=""):
        return etree.fromstring("<note><pitch><step>B</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice>"
                                f"<type>half</type><staff>1</staff><notehead>slash</notehead>{more}</note>")

    notes = [slash("<notations><articulations><accent/></articulations></notations>"),
             slash("<notations><slur type='start' number='1'/></notations>")]
    staves = [NS(id=1, top=100, interline=10), NS(id=2, top=200, interline=10)]
    plan = A.SysPlan(NS(page=1, staves=staves, groups=lambda: [staves]), 0, n=1)
    plan.xs, plan.chosen = [(0, 300)], {0: [B.Bar(notes, "vector", staves=2)]}
    bar = SL.SlashBar(1, 0, 300, 100, 140, [SL.Event(20, "slash", F(2)), SL.Event(150, "slash", F(2), tie_start=True, marks=["staccato"])])
    assert A.place_slash_marks([plan], [bar]) == 1
    assert notes[0].find("notations/articulations") is None                     # an accent only the reader saw
    assert notes[1].find("tie").get("type") == "start" and notes[1].find("notations/slur") is None
    assert notes[1].find("notations/articulations/staccato") is not None


def test_a_staff_with_a_bracket_line_over_it_is_a_staff():
    staff = [(40, 560, y) for y in (243.2, 248.2, 253.2, 258.2, 263.1)]
    assert SL._staves([(80, 240, 238.2), *staff]) == [[243.2, 248.2, 253.2, 258.2, 263.1]]
    assert SL._staves([(300, 380, 242.8), *staff]) == SL._staves(staff)
    assert SL._staves(staff[:4]) == []


def test_no_phantom_bar_between_two_repeat_signs():
    from omrbench.pipeline.vector import _barlines, _only_signature
    lines = [(x, 100, 120) for x in (60, 116.8, 120.7, 124.6, 180)]         # ":|:" of a drum book: three lines, 7.8 wide
    assert _barlines(lines, 100, 120, 0, 240) == [60, 116.8, 180]
    st = [100, 105, 110, 115, 120]
    assert _only_signature([(195, 105, "#")], st, 188, 208)                 # ":|" key change "|:" (Ghost 10 PianoReduction)
    assert not _only_signature([(195, 105, "#"), (202, 105, "∑")], st, 188, 208)


def test_a_thick_line_is_a_rest_whatever_was_read():
    from types import SimpleNamespace as NS
    st = NS(top=100, interline=5)
    for thick, rest in ((True, True), (False, False)):          # a triplet's "3" has no line
        plan = A.SysPlan(NS(page=1, staves=[st], groups=lambda: [[st]]), 0, n=1, xs=[(0, 100)], times=[("4", "4")])
        plan.chosen = {0: [_bar()]}
        plan.chosen[0][0].barlines = frozenset({"double"})
        A.exact_counts([plan], {1: [(100, 50, 16, thick)]}, 12)
        assert plan.chosen[0][0].rest_only == rest and plan.chosen[0][0].barlines == {"double"}


def test_arpeggio_is_a_column_of_turned_waves():
    from omrbench.pipeline.vector_place import arpeggios

    def line(x, ys, dy, font="Maestro"):
        return {"dir": (0.0, dy), "spans": [{"font": font, "size": 20, "chars": [
            {"c": "~", "origin": (x, y + 6), "bbox": (x - 16, y, x + 4, y + 6)} for y in ys]}]}

    class Page:
        def get_text(self, _):
            return {"blocks": [{"lines": [line(200, (180, 186, 192), -1.0), line(300, (180,), -1.0), line(300, (400, 406), 1.0),
                                          {**line(50, (180, 180), 0.0), "dir": (1.0, 0.0)}]}]}   # a trill's line lies flat
    assert sorted(arpeggios(Page())) == [(200, 180, 198), (300, 180, 186), (300, 400, 412)]


def test_lyric_font_is_never_the_music_font():
    class Page:
        def __init__(self, *spans):
            self.spans = [{"font": f, "size": z, "text": t} for f, z, t in spans]

        def get_text(self, _):
            return {"blocks": [{"lines": [{"spans": self.spans}]}]}
    music = [("Petrucci", 18.5, "œœœœ")] * 5
    assert SL._lyric_font([Page(*music, ("Miller-Text", 9.2, "Anastasia"), ("FinaleLyrics", 9.24, "Ah"),
                                ("FinaleLyrics", 9.36, "ya"))]) == [("FinaleLyrics", 9.2), ("FinaleLyrics", 9.4)]
    assert SL._lyric_font([Page(*music, ("Times-Roman", 10, "Nacht"), ("Times-Roman", 10, "Tag"), ("Arial", 8, "Vamp"))]) == [
        ("Times-Roman", 10)]
    # Ghost 13A: the cue's small lyrics are the most, the hyphens name both sizes
    assert SL._lyric_font([Page(*music, ("Times-Roman", 7, "Lone"), ("Times-Roman", 7, "-"), ("Times-Roman", 7, "rivers"),
                                ("Times-Roman", 9, "dar"), ("Times-Roman", 9, "-"))]) == [("Times-Roman", 7), ("Times-Roman", 9)]


def test_a_syllable_glued_to_note_glyphs_is_read_from_its_span():
    """Ghost 12: get_text("words") gives "Klick!jÏÏß" whose box reaches down to the next staff."""
    font = "Times-Roman"

    class Page:
        def get_text(self, what):
            if what == "words":
                return [(10, 100, 30, 110, "Tanz!", 0, 0, 0), (50, 90, 72, 164, "Klick!jÏÏß", 0, 0, 0)]
            spans = [(font, 9.2, (10, 100, 30, 110), "Tanz!"), (font, 9.2, (50, 100, 72, 110), "Klick!"), (font, 9.2, (90, 100, 95, 110), "E")]
            return {"blocks": [{"lines": [{"spans": [{"font": f, "size": z, "bbox": b, "text": t} for f, z, b, t in spans]}]}]}
    assert [w[4] for w in SL._lyric_words(Page(), [(font, 9.2)])] == ["Tanz!", "Klick!"]


def test_a_stage_direction_is_no_patch_name():
    from omrbench.pipeline.assemble import PATCH
    assert PATCH.fullmatch("STR. ENS. (loco)") and PATCH.fullmatch("VIBES") and PATCH.fullmatch("CAR HORN on cue") and not PATCH.fullmatch("CUT OFF AT ANY POINT") and not PATCH.fullmatch("POINT")


def test_a_mark_inside_a_rebuilt_bar_has_its_place_once():
    from lxml import etree
    from omrbench.pipeline import bars as B
    from omrbench.pipeline import vector_notes as VN
    d = etree.fromstring("<direction><direction-type><dynamics><f/></dynamics></direction-type></direction>")
    bar = B.Bar([etree.fromstring("<note><rest/><duration>4</duration><voice>1</voice></note>")], "crop")
    B.add_direction(bar, d, 2, 1)
    VN.rebuild(bar, 1, [(F(4), 1, [])], 1)
    assert [on for on, el in B.onsets(bar) if el.tag == "direction"] == [2]
