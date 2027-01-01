from omrbench.pipeline import assemble as A
from omrbench.project import bar_map


def test_bar_map_and_positions():
    spec = bar_map("1: 4/4, 68: 2/4, 69: 4/4, 132B: 3/4")
    assert spec[1] == (68, "", "2/4") and spec[-1] == (132, "B", "3/4")
    pos = A.song_positions(spec, [(131, "A"), (132, "A"), (132, "B")], False, 140)
    assert pos[66:69] == ["4/4", "2/4", "4/4"]
    assert pos[131 + 1] == "4/4" and pos[132 + 2] == "3/4"     # 131A and 132A take positions too
    cut = A.song_positions(bar_map("1: 4/4, 2C: 3/4, 3: 2/4"), [(2, "C")], False, 4)
    assert cut == ["4/4", "4/4", "3/4", "2/4"]      # a cut to 2C: 1, 2, 2C, 3 (no 2A, 2B)
    assert A.song_positions(spec, [], True, 3) == ["4/4", "4/4", "4/4"]     # pickup = position 0
    assert A._main_time(spec) == ("4", "4")
    assert A._main_time([(0, "", "3/8"), (1, "", "4/4")], 63) == ("4", "4")       # the pickup is one bar (Ghost 24)


def test_written_key():
    assert A.written_key(0, 0) == 0 and A.written_key(-3, -2) == -1      # Eb concert: F for a Bb clarinet
    assert A.written_key(0, -9) == 3 and A.written_key(-5, -2) == -3     # A for an Eb alto sax; Db -> Eb
    assert A.written_key(0, -12) == 0 and A.written_key(6, -2) == -4     # octave only; F# + 2 -> Ab (not G#)
    assert A.written_key(5, -2) == -5 and A.written_key(-7, 0) == -7     # B for a Bb clarinet: Db (not C#)


def test_apply_song_time_fixes_rest_bars_of_a_misread_time():
    from omrbench.pipeline import bars as B
    plan = A.SysPlan(None, 0, n=2)
    plan.times = [("2", "4"), ("4", "4")]
    plan.chosen = {0: [B.rest_bar(1, 4, 2), B.rest_bar(1, 8, 2)]}       # 2/4 rest bar, D = 2
    stats = A.Stats()
    A.apply_song_time([plan], bar_map("1: 4/4"), 2, stats)
    assert plan.times == [("4", "4"), ("4", "4")] and stats.times_set == 1
    assert plan.chosen[0][0].notes()[0].findtext("duration") == "8"


def test_measure_rest_gets_the_bar_length():
    from omrbench.pipeline import bars as B
    bar = B.rest_bar(2, 8, 2)          # 4/4 rest bar, two staves
    B.fit_measure_rests(bar, 6)        # written into a 3/4 bar
    assert [e.findtext("duration") for e in bar.items] == ["6", "6", "6"]


def test_rest_only_voice_becomes_a_measure_rest():
    from lxml import etree
    from omrbench.pipeline import bars as B
    x = [etree.fromstring(s) for s in (
        "<note><pitch><step>C</step><octave>5</octave></pitch><duration>3</duration><voice>1</voice></note>",
        "<backup><duration>3</duration></backup>",
        "<note><rest/><duration>12</duration><voice>2</voice></note>",          # whole rest in 3/4
        "<backup><duration>9</duration></backup>",
        "<note><pitch><step>D</step><octave>5</octave></pitch><duration>6</duration><voice>1</voice></note>",
        "<note><rest/><duration>6</duration><voice>3</voice></note>",           # 2 + 2 quarters of rests
        "<note><rest/><duration>6</duration><voice>3</voice></note>")]
    bar = B.Bar(x, "crop")
    B.fit_measure_rests(bar, 9)
    assert [e.findtext("duration") for e in bar.items] == ["3", "3", "9", "6", "6", "9"]
    assert bar.items[2].find("rest").get("measure") == "yes"


def test_sim_copies_the_pattern_articulations():
    from lxml import etree
    from omrbench.pipeline import bars as B

    def bar(marked, word=None):
        items = []
        if word:
            items.append(etree.fromstring(f"<direction><direction-type><words>{word}</words></direction-type></direction>"))
        for _ in range(2):
            n = etree.fromstring("<note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration></note>")
            if marked:
                etree.SubElement(etree.SubElement(n, "notations"), "articulations").append(etree.Element("accent"))
            items.append(n)
        return B.Bar(items, "crop")

    bars = [bar(True), bar(False, "sim."), bar(False), bar(True)]
    assert B.apply_sim(bars) == 2
    assert all(len(B._marked(b)) == 2 for b in bars)


def test_sim_copies_a_slur_inside_the_pattern_bar():
    from lxml import etree
    from omrbench.pipeline import bars as B

    def bar(slur, word=None):
        items = [etree.fromstring(f"<direction><direction-type><words>{word}</words></direction-type></direction>")] \
            if word else []
        for t in ("start", "stop"):
            n = etree.fromstring("<note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration></note>")
            if slur:
                etree.SubElement(etree.SubElement(n, "notations"), "slur", type=t)
            items.append(n)
        return B.Bar(items, "crop")

    bars = [bar(True), bar(False, "sim."), bar(False)]
    assert B.apply_sim(bars) == 2
    assert [s.get("type") for s in bars[2].items[0].iter("slur")] == ["start"]


def test_letter_list():
    from omrbench.project import letter_list
    assert letter_list("131A, 132C, 148A-C") == [(131, "A"), (132, "C"), (148, "A"), (148, "B"), (148, "C")]


def test_doublings_one_part():
    from omrbench.project import part_meta
    row = {"file": "Reed", "pages": "14", "skip": "", "instruments": "Flute, Clarinet", "extra": ""}
    show = {"instruments": {"Clarinet": {"transpose": "Bb"}}}
    assert part_meta(row, show, {})["split_instruments"] is True
    meta = part_meta(row, {**show, "doublings": "one_part"}, {})
    assert meta["doubling"] is True and "split_instruments" not in meta


def test_short_bar_gets_a_rest_after_its_last_chord():
    from lxml import etree
    from omrbench.pipeline import bars as B
    x = [etree.fromstring(s) for s in (
        "<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice></note>",
        "<note><chord/><pitch><step>E</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice></note>",
        "<backup><duration>4</duration></backup>",
        "<note><pitch><step>C</step><octave>3</octave></pitch><duration>2</duration><voice>2</voice></note>")]
    bar = B.Bar(x, "crop")
    B.pad_short_bar(bar, 8)                     # 2 of 4 quarters filled
    assert [(e.tag, e.findtext("duration")) for e in bar.items] == [
        ("note", "4"), ("note", "4"), ("note", "4"), ("backup", "8"), ("note", "2")]
    assert bar.items[2].find("rest") is not None and bar.items[2].findtext("voice") == "1"


def test_long_bar_loses_the_overshoot_from_its_longest_note():
    from lxml import etree
    from omrbench.pipeline import bars as B
    x = [etree.fromstring(s) for s in (
        "<note><pitch><step>C</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice></note>",
        "<note><pitch><step>D</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice>"
        "<type>whole</type></note>",
        "<note><chord/><pitch><step>F</step><octave>5</octave></pitch><duration>8</duration><voice>1</voice></note>",
        "<backup><duration>10</duration></backup>",
        "<note><pitch><step>C</step><octave>3</octave></pitch><duration>8</duration><voice>2</voice></note>")]
    bar = B.Bar(x, "crop")
    B.cut_long_bar(bar, 8)                      # 5 quarters in a 4/4 bar
    assert [e.findtext("duration") for e in bar.items] == ["2", "6", "6", "8", "8"]
    assert bar.items[1].find("type") is None


def test_voice_after_another_voice_without_backup_rewinds_in_a_long_bar():
    from lxml import etree
    from omrbench.pipeline import bars as B

    def n(step, dur, voice, staff):
        return etree.fromstring(f"<note><pitch><step>{step}</step><octave>4</octave></pitch><duration>{dur}"
                                f"</duration><voice>{voice}</voice><staff>{staff}</staff></note>")
    bar = B.Bar([n("C", 6, 5, 2), n("E", 3, 1, 1), n("F", 3, 1, 1)], "crop", staves=2)
    B.rewind_voices(bar, 6)                     # 3/4: voice 1 starts at the bar start, not after voice 5
    assert [(e.tag, e.findtext("duration")) for e in bar.items] == [
        ("note", "6"), ("backup", "6"), ("note", "3"), ("note", "3")]
    ok = B.Bar([n("C", 3, 1, 1), n("E", 3, 2, 1)], "crop")
    B.rewind_voices(ok, 6)                      # a voice change mid-bar that fits stays
    assert len(ok.items) == 2


def test_long_bar_of_equal_notes_loses_its_last_notes():
    from lxml import etree
    from omrbench.pipeline import bars as B
    bar = B.Bar([etree.fromstring(f"<note><pitch><step>E</step><octave>3</octave></pitch><duration>2</duration>"
                                  f"<voice>1</voice></note>") for _ in range(4)], "crop")
    while B.cut_long_bar(bar, 4):               # 4 quarters in a 2/4 bar
        pass
    assert [e.findtext("duration") for e in bar.items] == ["2", "2"]


def test_staff_of_rests_keeps_one_full_bar_rest():
    from lxml import etree
    from omrbench.pipeline import bars as B

    def r(d, v):
        return etree.fromstring(f"<note><rest/><duration>{d}</duration><voice>{v}</voice></note>")
    bar = B.Bar([r(8, 1), etree.fromstring("<backup><duration>8</duration></backup>"),
                 r(2, 2), r(2, 2), r(4, 2)], "crop")
    B.fit_measure_rests(bar, 8)                 # 4/4: a whole rest and a voice of 1 + 1 + 2 quarters of rests
    assert [(e.tag, e.findtext("duration")) for e in bar.items] == [("note", "8")]
    assert bar.items[0].find("rest").get("measure") == "yes"


def test_bar_of_rests_on_two_interleaved_staves_gets_one_measure_rest_each():
    from lxml import etree
    from omrbench.pipeline import bars as B
    x = [etree.fromstring(s) for s in (
        "<note><rest/><duration>4</duration><voice>1</voice><staff>1</staff></note>",
        "<backup><duration>4</duration></backup>",
        "<note><rest/><duration>4</duration><voice>5</voice><staff>2</staff></note>",
        "<note><rest/><duration>4</duration><voice>1</voice><staff>1</staff></note>",
        "<backup><duration>4</duration></backup>",
        "<note><rest/><duration>4</duration><voice>5</voice><staff>2</staff></note>")]
    bar = B.Bar(x, "crop", staves=2)
    B.fit_measure_rests(bar, 8)
    assert [(e.tag, e.findtext("duration"), e.findtext("staff")) for e in bar.items] == [
        ("note", "8", "1"), ("backup", "8", None), ("note", "8", "2")]


def test_hairpins_hang_on_the_nearest_note():
    from lxml import etree
    from omrbench.pipeline import bars as B

    def n(d):
        return etree.fromstring(f"<note><pitch><step>C</step><octave>4</octave></pitch>"
                                f"<duration>{d}</duration><voice>1</voice></note>")
    bar = B.Bar([n(2), n(2), n(4)], "crop")
    B.add_direction(bar, etree.fromstring('<direction><direction-type><wedge type="crescendo"/>'
                                          '</direction-type></direction>'), 1, None)
    B.add_direction(bar, etree.fromstring('<direction><direction-type><wedge type="stop"/>'
                                          '</direction-type></direction>'), 7, None)
    B.attach_wedges(bar)                        # start at 1 -> the note at 0 or 2, stop at 7 -> bar end
    assert [e.tag if e.tag == "note" else e.find("direction-type/wedge").get("type") for e in bar.items] == \
        ["crescendo", "note", "note", "note", "stop"]
    assert not any(e.find("offset") is not None for e in bar.items)


def test_song_override_and_unpitched_sound():
    from lxml import etree
    from omrbench.musicxml import set_sounds
    from omrbench.project import part_meta
    show = {"instruments": {"Cymbal": {"sound": "metal.cymbal.splash"}, "Glock": {"sound": "g"}}}
    row = {"file": "Drums", "pages": "1", "skip": "", "instruments": "Cymbal, Glock", "extra": "type: drums"}
    assert part_meta(row, show, {"song": "1"})["instruments"][0]["sound"] == "metal.cymbal.splash"
    row["instruments"] = "Cymbal (sound: metal.cymbal.crash, ms_name: Suspended Cymbal), Glock"   # song 5's cell
    cym = part_meta(row, show, {"song": "5"})["instruments"][0]
    assert cym["sound"] == "metal.cymbal.crash" and cym["ms_name"] == "Suspended Cymbal"
    root = etree.fromstring(
        "<score-partwise><part-list><score-part id='P1'><part-name>Cymbal</part-name></score-part></part-list>"
        "<part id='P1'><measure><note><unpitched><display-step>E</display-step><display-octave>4"
        "</display-octave></unpitched><duration>4</duration><voice>1</voice></note></measure></part>"
        "</score-partwise>")
    assert set_sounds(root, {"Cymbal": cym}) == 1
    assert root.findtext(".//score-instrument/instrument-name") == "Suspended Cymbal"
    assert root.findtext(".//midi-instrument/midi-unpitched") == "58"
    assert [c.tag for c in root.find(".//note")][2] == "instrument"


def test_hide_empty_staves(tmp_path):
    import zipfile
    from omrbench.transcribe import hide_empty_staves
    f = tmp_path / "x.mscz"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("x.mscx", "<Score>\n  <Part id=\"1\">\n    <trackName>A</trackName>\n    <Instrument/>\n  </Part>\n"
                             "  <Part id=\"2\">\n    <trackName>B</trackName>\n  </Part>\n</Score>\n")
        z.writestr("score_style.mss", "<Style>\n  <hideEmptyStaves>1</hideEmptyStaves>\n    </Style>\n")
    assert hide_empty_staves(f) == 2
    assert hide_empty_staves(f) == 0       # once only
    with zipfile.ZipFile(f) as z:
        mscx, mss = z.read("x.mscx").decode(), z.read("score_style.mss").decode()
    assert mscx.count("<hideWhenEmpty>on</hideWhenEmpty>") == 2
    assert "<hideEmptyStaves>0<" in mss and "<dontHideStavesInFirstSystem>1<" in mss


def test_german_names_take_the_book_number():
    from lxml import etree
    from omrbench.musicxml import set_sounds
    from omrbench.project import part_meta
    show = {"instruments": {"Clarinet": {"sound": "c", "german": "Klarinette in B {n}"},
                            "Oboe": {"sound": "o", "german": "Oboe"}}}
    row = {"file": "Reed 2", "pages": "1", "skip": "", "instruments": "Clarinet, Oboe", "extra": ""}
    ins = part_meta(row, show, {})["instruments"]
    assert [i["german"] for i in ins] == ["Klarinette in B 2", "Oboe"]
    assert part_meta({**row, "instruments": "Clarinet"}, show, {})["german"] == "Klarinette in B 2"
    show["parts"] = {"Reed 2": {"german": "Reed", "sound": "r"}}        # the book's name gives way to a song's only instrument
    assert part_meta({**row, "instruments": "Oboe"}, show, {})["german"] == "Oboe"
    assert part_meta(row, show, {})["german"] == "Reed"
    root = etree.fromstring("<score-partwise><part-list><score-part id='P1'><part-name>Clarinet</part-name>"
                            "</score-part></part-list><part id='P1'/></score-partwise>")
    set_sounds(root, {"Clarinet": ins[0]})
    assert root.findtext(".//part-name") == "Clarinet"          # bench / workbook name stays
    assert root.findtext(".//part-name-display/display-text") == "Klarinette in B 2"
    assert root.findtext(".//instrument-name") == "Klarinette in B 2"


def test_piano_part_false_keeps_the_piano_for_the_vote_only(tmp_path):
    from omrbench.transcribe import output_names, output_paths
    meta = {"type": "piano_reduction", "piano_part": False}
    assert output_names("PianoReduction", meta) == ["PianoReduction - Voices.musicxml"]
    assert output_paths(tmp_path, "PianoReduction", meta) == [
        tmp_path / "PianoReduction - Voices.musicxml", tmp_path / "vote" / "PianoReduction - Piano.musicxml"]
    assert len(output_names("PianoReduction", {"type": "piano_reduction"})) == 2


def test_gap_closed_by_a_mid_system_number_fills_at_the_system_break():
    # U12 (Anastasia 5A): bars 1-5, unread "[to] 16" cut at the break, "17" read at system 2 bar 2
    from types import SimpleNamespace as NS
    from lxml import etree
    from omrbench.pipeline import bars as B

    def plan(k, n, printed):
        p = A.SysPlan(NS(page=1, stacks=[]), k, n=n, times=[("4", "4")] * n, xs=[(0, 1)] * n, printed=printed)
        note = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice></note>"
        p.chosen = {0: [B.Bar([etree.fromstring(note)], "crop") for _ in range(n)]}
        return p

    plans = [plan(0, 5, {0: 1}), plan(1, 6, {1: 17, 4: 20})]
    A.align_bars(plans, 1, A.Stats())
    assert plans[0].n == 15 and all(b.rest_only for b in plans[0].chosen[0][5:])
    assert plans[1].n == 6 and not plans[1].chosen[0][0].rest_only     # printed 16 stays output bar 16
    plans = [plan(0, 5, {0: 1}), plan(1, 6, {0: 6, 1: 17, 4: 20})]  # Violin 1: "[to] 16" read as "6"
    A.align_bars(plans, 1, A.Stats())
    assert plans[0].n == 15 and plans[1].n == 6


def test_a_bar_too_many_is_found_by_the_printed_numbers():
    from types import SimpleNamespace as NS
    from lxml import etree
    from omrbench.pipeline import bars as B

    def plan(k, widths, printed, rests=(), lettered=()):
        n, xs, x = len(widths), [], 0
        for w in widths:
            xs.append((x, x := x + w))
        p = A.SysPlan(NS(page=1, stacks=[]), k, n=n, times=[("4", "4")] * n, xs=xs, printed=printed, lettered=dict(lettered))
        note = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice></note>"
        p.chosen = {0: [B.rest_bar(1, 4, 1) if i in rests else B.Bar([etree.fromstring(note)], "crop") for i in range(n)]}
        return p

    # Anastasia 19A Violin 1: the courtesy key at the line's end goes, not the rest bar before it
    plans = [plan(0, [9, 9, 9, 2], {0: 1, 1: 2}, rests=[2]), plan(1, [9, 9], {0: 4, 1: 5})]
    A.align_bars(plans, 1, A.Stats())
    assert plans[0].n == 3 and plans[0].chosen[0][2].rest_only
    # 19 Reed 1: the same before bar 1, after lettered bars
    plans = [plan(0, [9, 9, 2], {}, lettered={0: (0, "A"), 1: (0, "B")}), plan(1, [9, 9], {0: 1, 1: 2})]
    A.align_bars(plans, 1, A.Stats(), letters=[(0, "A"), (0, "B")], pickup=False)
    assert plans[0].n == 2 and plans[1].n == 2
    # 17 Trombone: five bars on Audiveris' four, so the line's numbers sit at the wrong bars; the lines around it agree
    plans = [plan(0, [9, 9], {0: 1, 1: 2}), plan(1, [9] * 5, {2: 4, 3: 5, 4: 6}, rests=[0]), plan(2, [9, 9], {0: 8, 1: 9})]
    plans[1].counts, plans[1].system.stacks = (5, frozenset({4, 5})), [NS(left=x, right=x + 9) for x in range(0, 36, 9)]
    A.align_bars(plans, 1, A.Stats())
    assert [p.n for p in plans] == [2, 5, 2]
    assert [b.rest_only for b in plans[1].chosen[0]] == [True] + [False] * 4      # none dropped here, none added after it
    # 26 Drums: one bar more than two printed numbers leave room for
    plans = [plan(0, [9] * 5, {0: 1, 1: 2, 3: 3, 4: 4})]
    A.align_bars(plans, 1, A.Stats())
    assert plans[0].n == 4 and plans[0].printed == {0: 1, 1: 2, 2: 3, 3: 4}
    # 26 Keyboard 2: "20A" is a misread 29A when the song's lettered bars are known
    plans = [plan(0, [9] * 5, {0: 28, 1: 29, 3: 30, 4: 31}, lettered={2: (20, "A")})]
    A.align_bars(plans, 1, A.Stats(), letters=[(29, "A")])
    assert plans[0].n == 32


def test_duet_and_group_labels_go_to_the_known_singers():
    known = {"VLAD", "DMITRY", "ANYA"}
    assert A._singers_of("VLAD & DIMITRY", known) == ["VLAD", "DMITRY"]
    assert A._singers_of("BOTH", known, {"Both": ["Vlad", "Dmitry"]}) == ["VLAD", "DMITRY"]
    assert A._singers_of("BOTH", known) == ["BOTH"]
    from omrbench.pipeline import text as T
    assert T.parse_label("VLAD & DIMITRY:", False) == ("VLAD & DIMITRY", "")
    assert T.parse_label("DRUNKS 2 & 4:", False) == ("DRUNKS 2 & 4", "")     # Anastasia 8
    for text, name in {"(WOMEN:)": "WOMEN", "ANYA, DMITRY:": "ANYA, DMITRY", "2 SOPRANOS:": "2 SOPRANOS",
                       "(3 CHILDREN:)": "3 CHILDREN", "LILY +ALL:": "LILY +ALL"}.items():
        assert T.parse_label(text, False) == (name, "")
    assert T.parse_label("2 WOMEN:", False) is None and T.parse_label("12 ANYA", True) is None
    assert T.parse_label("DOWAGER, LILY, YOUNG ANYA, 1 Alto:", True) is None
    assert A._singers_of("ANYA, DMITRY", known) == ["ANYA", "DMITRY"]


def test_canonical_singers_keeps_men_apart_from_women():
    # R50b: "ALL MEN" is 0.875 like "ALL WOMEN" but no OCR spelling of it; "DIMITRY" is one of "DMITRY"
    from types import SimpleNamespace as NS
    plans = [NS(singers={(0, 0): [(0, "ALL WOMEN"), (0, "ALL WOMEN")], (1, 0): [(0, "ALL MEN")],
                         (2, 0): [(0, "DMITRY"), (0, "DMITRY")], (2, 1): [(0, "DIMITRY")]})]
    canon = A._canonical_singers(plans)
    assert canon["ALL MEN"] == "ALL MEN" and canon["DIMITRY"] == "DMITRY"


def test_unlabelled_vocal_staff_takes_its_first_later_label():
    # R62 (Anastasia 3 bars 39-65): choir staves before their first label go to that label's singer
    from types import SimpleNamespace as NS
    from lxml import etree
    from omrbench.pipeline import bars as B

    note = "<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice></note>"
    system = NS(page=1, stacks=[], piano_group=None, logical={0: 1, 1: 2}, groups=lambda: [0, 1],
                cue_groups=set())

    def plan(k, singers):
        p = A.SysPlan(system, k, n=1, times=[("4", "4")])
        p.chosen = {g: [B.Bar([etree.fromstring(note)], "crop")] for g in (0, 1)}
        p.singers = singers
        return p

    plans = [plan(0, {}), plan(1, {(0, 0): [(0, "ALL WOMEN")], (1, 0): [(0, "ALL MEN")]})]
    parts, _, _ = A.build_vocal_parts(plans, 1, A.Stats())
    names = {p.name: p for p in parts}
    assert "Voice 1" not in names and "Voice 2" not in names
    assert all(b is not None and not b.rest_only for p in parts for b in p.bars)
    # the small orchestra cue staff above the piano is nobody's line; a rehearsal letter on it stays (Ghost 12)
    letter = etree.fromstring("<direction><direction-type><rehearsal>E</rehearsal></direction-type></direction>")
    plans = [plan(0, {(1, 0): [(0, "ALL MEN")]})]
    plans[0].chosen[0][0].items.append(letter)
    system.cue_groups = {0}
    (men,), _, _ = A.build_vocal_parts(plans, 1, A.Stats())
    assert men.name == "All Men" and men.bars[0].items[0].findtext("direction-type/rehearsal") == "E"


def test_two_staves_of_one_label_and_a_drum_staff_among_the_singers():
    from types import SimpleNamespace as NS
    from lxml import etree
    from omrbench.pipeline import bars as B

    def note(step, more=""):
        return etree.fromstring(f"<note><pitch><step>{step}</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice>{more}</note>")

    system = NS(page=1, stacks=[], piano_group=None, logical={0: 1, 1: 2, 2: 3}, groups=lambda: [0, 1, 2], cue_groups=set())

    def parts(lower, labels):
        p = A.SysPlan(system, 0, n=2, times=[("4", "4")] * 2)
        p.chosen = {0: [B.Bar([note("C")], "crop") for _ in range(2)], 1: [B.Bar([note(s)], "crop") for s in lower],
                    2: [B.Bar([note("G", "<notehead>x</notehead>")], "crop") for _ in range(2)]}
        p.singers = labels
        return {q.name: [n.findtext("pitch/step") for b in q.bars if b for n in b.notes()] for q in A.build_vocal_parts([p], 1, A.Stats())[0]}

    ens = {(0, 0): [(0, "ENS.")], (1, 0): [(0, "ENS.")]}
    assert parts("EC", ens) == {"Ens.": ["C", "C"], "Ens. 2": ["E", "C"]}        # crosses without words: drums, no singer
    assert parts("CC", ens) == {"Ens.": ["C", "C"]}                              # in unison: one part
    assert list(parts("EC", {(0, 0): [(0, "SAM")], (1, 0): [(0, "SAM")], (0, 1): [(2, "MOLLY")]})) == ["Sam", "Sam 2", "Molly"]
    duet = {(0, 0): [(0, "SAM")], (1, 0): [(0, "SAM & MOLLY")], (0, 1): [(0, "MOLLY")]}
    assert parts("EC", duet) == {"Sam": ["C", "C"], "Sam 2": ["E"], "Molly": ["E", "C"]}     # his own line and the duet's


def test_a_group_label_on_two_staves_gives_each_singer_one_of_them():
    from types import SimpleNamespace as NS
    from lxml import etree
    from omrbench.pipeline import bars as B
    system = NS(page=1, stacks=[], piano_group=None, logical={0: 1, 1: 2}, groups=lambda: [0, 1], cue_groups=set())
    p = A.SysPlan(system, 0, n=1, times=[("4", "4")])
    p.chosen = {i: [B.Bar([etree.fromstring(f"<note><pitch><step>{s}</step><octave>5</octave></pitch><duration>4</duration>"
                                            "<voice>1</voice></note>")], "crop")] for i, s in enumerate("CE")}
    p.singers = {(0, 0): [(0, "ALL")], (1, 0): [(0, "ALL")]}
    parts, _, _ = A.build_vocal_parts([p], 1, A.Stats(), groups={"All": ["Women", "Men"]})
    assert {q.name: q.bars[0].notes()[0].findtext("pitch/step") for q in parts} == {"Women": "C", "Men": "E"}
    # printed on a treble-8 staff once: from then on the clef says who sings, also on a staff alone (Ghost 3 bars 12-28)
    p.chosen[0][0].low, p.chosen[1][0].low = True, False
    q = A.SysPlan(system, 0, n=1, times=[("4", "4")])
    q.chosen, q.singers = {1: p.chosen[1]}, {(1, 0): [(0, "ALL")]}
    parts, _, _ = A.build_vocal_parts([p, q], 1, A.Stats(), groups={"All": ["Women", "Men"]})
    assert {r.name: [b and len(b.notes()) for b in r.bars] for r in parts} == {"Men": [1, None], "Women": [1, 1]}
    p.chosen[0][0].low = False
    # the workbook names a staff whose label is missing or unreadable, a small staff too
    p.singers = {(0, 0): [(0, "MOLLY")]}
    stats = A.Stats()
    system.cue_groups = {1}
    parts, _, _ = A.build_vocal_parts([p], 1, stats, singer_at={1: {2: "Sam"}, 9: {1: "Carl"}})
    assert {q.name: q.bars[0].notes()[0].findtext("pitch/step") for q in parts} == {"Molly": "C", "Sam": "E"}
    assert any("singer_at" in n and "(9, 1)" in n for n in stats.notes)
    system.cue_groups = set()
    # a staff without a label and without words is an orchestra cue, unless there is nothing else
    p.singers = {(0, 0): [(0, "MOLLY")]}
    assert [q.name for q in A.build_vocal_parts([p], 1, A.Stats())[0]] == ["Molly"]
    p.singers = {}
    assert [q.name for q in A.build_vocal_parts([p], 1, A.Stats())[0]] == ["Voice 1", "Voice 2"]
    # a label that names its singers stands for its own staff only: the choir below is one part more (Ghost 9)
    p.singers = {(0, 0): [(0, "CLARA & LOUISE")]}
    system.logical = {0: 1, 1: 1}
    parts, _, _ = A.build_vocal_parts([p], 1, A.Stats())
    assert {q.name: q.bars[0].notes()[0].findtext("pitch/step") for q in parts} == {"Clara": "C", "Louise": "C", "Clara 2": "E"}


def test_printed_bar_labels():
    from omrbench.project import bar_labels
    assert bar_labels({"letters": "2A-B, 4C"}, 8) == ["1", "2", "2A", "2B", "3", "4", "4C", "5"]
    assert bar_labels({"letters": "0A-B", "time": "0A: 3/4, 2: 2/2"}, 4) == ["0A", "0B", "1", "2"]
    assert bar_labels({"time": "0: 1/4, 1: 4/4"}, 3) == ["0", "1", "2"]


def test_singers_keep_their_staff_when_empty_staves_are_hidden():
    from types import SimpleNamespace as NS
    from omrbench.pipeline import bars as B

    def lines(*systems, singers=None):
        """systems: per staff (treble-8?, sings?) -> the line numbers of the last one."""
        plans = []
        for staves in systems:
            p = A.SysPlan(NS(piano_group=None, cue_groups=set(), logical=list(range(1, len(staves) + 1))), 0, n=1)
            p.chosen = {gi: [B.Bar([], "crop", low=low)] for gi, (low, _) in enumerate(staves)}
            for gi, (_, sings) in enumerate(staves):
                p.chosen[gi][0].items = [A.etree.fromstring("<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration></note>")] * sings
            plans.append(p)
        plans[-1].singers = singers or {}
        A._match_staves(plans)
        return plans[-1].system.logical

    full = [(True, 0), (False, 0), (True, 1)]
    assert lines(full, [(False, 1), (True, 1)]) == [2, 3]
    assert lines(full, [(True, 1)]) == [3]                                      # the one that sang last
    assert lines(full, [(True, 1)], singers={(0, 0): [(0, "SAM")]}) == [1]      # a new singer: from the top as before
    assert lines(full, [(False, 1), (False, 1)]) == [1, 2]                      # other clefs: nothing fits
    two = [(False, 1), (True, 1)]
    assert lines([(False, 0), *full], two, two) == [1, 4]                       # not unique: with the one that sang last


def test_two_pieces_of_one_singer_become_one_bar():
    from lxml import etree
    from omrbench.pipeline import bars as B

    def bar(*notes, low=False):
        """notes: (step or None for a rest, quarters)."""
        return B.Bar([etree.fromstring(f"<note>{f'<pitch><step>{s}</step><octave>4</octave></pitch>' if s else '<rest/>'}"
                                       f"<duration>{d}</duration><voice>1</voice></note>") for s, d in notes], "crop", low=low)

    whole = A._joined(bar((None, 3), ("C", 1)), bar(("A", 1), (None, 3)), 1)        # the pickup on another staff
    assert [(n.findtext("pitch/step"), n.findtext("duration")) for n in whole.items] == [("A", "1"), (None, "2"), ("C", "1")]
    assert A._joined(bar(("A", 2), (None, 2)), bar((None, 1), ("C", 3)), 1) is None         # both sing at once
    assert A._sung(bar(("A", 4))) != A._sung(bar(("A", 4), low=True))                       # men and women in octaves


def test_labels_with_a_count_a_bar_number_or_a_missing_row():
    from types import SimpleNamespace as NS
    from omrbench.pipeline import text as T
    assert T.parse_label("DIMITRY.. 37", True) == ("DIMITRY", "")          # a boxed 37 beside it (Anastasia 6)
    assert T.parse_label("DRUNK 1:", False) == ("DRUNK 1", "")
    plans = [NS(singers={(0, 0): [(0, "THREE CHILDREN"), (0, "THREE")], (0, 1): [(0, "THE TSARINA"), (0, "TSARINA")],
                         (0, 2): [(0, "ALL"), (0, "ALL WOMEN")]})]
    canon = A._canonical_singers(plans)
    assert canon["THREE"] == "THREE CHILDREN" and canon["THE TSARINA"] == "TSARINA" and canon["ALL"] == "ALL"


def test_small_staff_above_the_piano_is_a_cue_staff():
    from omrbench.pipeline.layout import Staff, System

    def staff(i, top, h, part, pstaff=1):
        return Staff(i, part, top, top + h, 0, 1000, pstaff=pstaff)

    sy = System(1, 1, [staff(1, 0, 80, 0), staff(2, 200, 60, 1), staff(3, 400, 80, 2), staff(4, 550, 80, 2, 2)], [],
                piano_group=2)
    assert sy.cue_groups == {1}
    sy.piano_group = None
    assert sy.cue_groups == set()


def test_numbered_singers_are_no_spellings_of_each_other():
    # Anastasia 8: "DRUNK 1" (ratio 0.857 to "DRUNK 3") is another singer
    from types import SimpleNamespace as NS
    plans = [NS(singers={(0, 0): [(0, "DRUNK 3"), (0, "DRUNK 3")], (0, 1): [(0, "DRUNK 1")]})]
    assert A._canonical_singers(plans)["DRUNK 1"] == "DRUNK 1"
    assert A._known("DRUNK 1", {"DRUNK 3"}) == "DRUNK 1"


def test_lettered_bars_before_bar_one():
    """No. 19: printed intro bars A-D (4/4) before bar 1 (3/4) = letters 0A-D, no pickup."""
    spec = bar_map("0A: 4/4, 1: 3/4")
    pos = A.song_positions(spec, [(0, c) for c in "ABCD"], False, 6)
    assert pos == ["4/4"] * 4 + ["3/4"] * 2


def test_male_voices_match_whole_names_only():
    from omrbench.pipeline.assemble import male_pattern

    male = male_pattern(["Men", "Tsar", "Drunk"])
    assert [n for n in ("Men", "All Men", "Women", "Tsar", "Tsarina", "Drunk 1", "Baritone") if male.search(n)] == \
        ["Men", "All Men", "Tsar", "Drunk 1", "Baritone"]
    assert not male_pattern(None).search("Women")


def test_the_two_staves_of_a_last_line_without_a_barline_stay_one_part():
    """Ghost 2 / 6 Utility: a dashed end barline joins nothing, Audiveris makes two parts of the last line."""
    from types import SimpleNamespace as NS

    from omrbench.pipeline.engine import Pipeline
    from omrbench.pipeline.layout import Page, Staff, System

    def book(*parts):
        return [Page(1, 1000, 1000, [System(1, k, [Staff(2 * k, a, 0, 40, 0, 900), Staff(2 * k + 1, b, 90, 130, 0, 900)], [], [1])
                                     for k, (a, b) in enumerate(parts)])]
    me = NS(vocal=lambda _: False, split=lambda _: False)
    pages = book((0, 0), (0, 0), (0, 1))
    Pipeline.regroup(me, NS(meta={}), pages)
    assert [len(sy.groups()) for sy in pages[0].systems] == [1, 1, 1]
    pages = book((0, 1), (0, 1), (0, 0))        # two instruments on most lines: left alone
    Pipeline.regroup(me, NS(meta={}), pages)
    assert [len(sy.groups()) for sy in pages[0].systems] == [2, 2, 1]
