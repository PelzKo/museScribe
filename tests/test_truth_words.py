from pathlib import Path

from omrbench import truth
from omrbench.pipeline.text import playing_words


def test_playing_words_follow_the_truth():
    seq, muted, out = ["Open", "to St Mute", "St. Mute", "to Open", "Open", "PiZZ-", "arco", "Open H.H."], False, []
    for t in seq:
        text, muted = playing_words(t, muted)
        out.append(text)
    assert out == ["", "", "gedämpft", "", "offen", "pizz.", "arco", "Open H.H."]


def test_sordino_words_mean_gedaempft_and_play_back():
    from lxml import etree
    from omrbench.musicxml import play_techniques
    for on in ("con sord.", "Con sordino", "sordino", "sord.", "con sordini", "mit Dämpfer"):
        assert playing_words(on, False) == ("gedämpft", True), on
    for off in ("senza sord.", "senza sordino", "Senza sordini", "ohne Dämpfer"):
        assert playing_words(off, True) == ("offen", False), off
    root = etree.fromstring("<score-partwise><part id='P1'><measure number='1'>" + "".join(
        f"<direction><direction-type><words>{playing_words(w, m)[0]}</words></direction-type></direction>"
        for w, m in (("sordino", False), ("ohne Dämpfer", True))) + "</measure></part></score-partwise>")
    assert play_techniques(root) == 2
    assert [d.findtext("sound/play/mute") for d in root.iter("direction")] == ["on", "off"]


XML = """<score-partwise><part-list><score-part id="P1"><part-name>Voice</part-name></score-part></part-list>
<part id="P1"><measure number="1"/></part></score-partwise>"""


def test_truth_files_merged_and_named_by_file(tmp_path: Path):
    files = []
    for name in ("#13 - Bass", "#13 - Cello"):
        files.append(tmp_path / f"{name}.musicxml")
        files[-1].write_text(XML)
    root = truth.load(files, tmp_path, None)
    assert [n for n, _ in truth.parts(root)] == ["Bass", "Cello"]
    assert len({p.get("id") for p in root.findall("part")}) == 2


def test_tempo_in_brackets_left_to_the_metronome():
    from omrbench.pipeline.text import clean_words
    assert clean_words("Driving (J = 130)") == "Driving"
    assert clean_words("subito (J = 122 )") == "subito"
    assert clean_words("Maestoso = 92") == "Maestoso"


PLAIN = """<part id="P1"><measure number="1">
<direction><direction-type><dynamics><p/></dynamics></direction-type></direction>
<direction><direction-type><words>pizz.</words></direction-type></direction>
<direction><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>92</per-minute></metronome></direction-type></direction>
<direction><direction-type><rehearsal>A</rehearsal></direction-type></direction>
<note><pitch><step>C</step><octave>4</octave></pitch><duration>3</duration><type>quarter</type><dot/>
<notations><tied type="start"/><slur type="start"/><articulations><staccato/></articulations><fermata/>
<ornaments><tremolo type="single">3</tremolo><trill-mark/></ornaments></notations></note>
<note><pitch><step>D</step><octave>4</octave></pitch><duration>1</duration><notations><articulations><accent/></articulations></notations></note>
</measure></part>"""


def test_strip_marks_keeps_notes_ties_dots_tremolos():
    from lxml import etree
    from omrbench.musicxml import strip_marks
    part = etree.fromstring(PLAIN)
    strip_marks(part)
    assert [w.text for w in part.iter("words")] == ["pizz."]
    assert part.find(".//rehearsal") is not None
    assert not part.findall(".//dynamics") and not part.findall(".//metronome")
    n1, n2 = part.findall(".//note")
    assert [e.tag for e in n1.find("notations")] == ["tied", "ornaments"]
    assert [e.tag for e in n1.find("notations/ornaments")] == ["tremolo"]
    assert n1.find("dot") is not None and n2.find("notations") is None


def test_drop_words_keeps_other_direction_types():
    from lxml import etree
    from omrbench.musicxml import drop_words
    part = etree.fromstring(PLAIN)
    n = drop_words(part)
    assert n >= 1 and not part.findall(".//words")
    assert part.find(".//rehearsal") is not None and part.find(".//dynamics") is not None


def test_plain_cell_of_a_piano_reduction_picks_the_labels():
    from omrbench.project import Part, plain_row
    part = Part("4", "PianoReduction", Path("x.pdf"), {},
                ["Piano=Klavierauszug", "Men=Männer", "First=Männer", "All=Frauen", "All=Männer"])
    plain_row(part, "Männer, Men")
    assert part.meta["plain"] == ["Men", "First", "Männer"] and part.plain == ["Männer", "Men"]
    part = Part("4", "Violin 2", Path("x.pdf"), {}, ["Violine 2"])
    plain_row(part, "x")
    assert part.meta["plain"] is True and part.plain == ["Violine 2"]


def _n(step, octave, *slurs):
    s = "".join(f'<slur type="{t}" number="{k}"/>' for t, k in slurs)
    return (f"<note><pitch><step>{step}</step><octave>{octave}</octave></pitch><duration>4</duration>"
            f"<voice>1</voice><notations>{s}</notations></note>")


def test_slur_between_equal_pitches_becomes_tie():
    from lxml import etree
    from omrbench import musicxml
    # G-(B~B): the outer slur G..B stays, the inner B-B curve is a tie; C-D stays a slur
    xml = (f'<score-partwise><part id="P1"><measure number="1">{_n("G", 3, ("start", 1))}'
           f'{_n("B", 3, ("start", 2))}</measure><measure number="2">{_n("B", 3, ("stop", 2), ("stop", 1))}'
           f'{_n("C", 4, ("start", 1))}{_n("D", 4, ("stop", 1))}</measure></part></score-partwise>')
    root = etree.fromstring(xml)
    assert musicxml.slurs_to_ties(root) == 1
    notes = root.findall(".//note")
    assert [t.get("type") for t in notes[1].iter("tied")] == ["start"]
    assert [t.get("type") for t in notes[2].iter("tied")] == ["stop"]
    assert [s.get("type") for s in notes[2].iter("slur")] == ["stop"]
    assert notes[3].find("notations/slur").get("type") == "start"



def test_slur_across_a_rest_stays_a_slur():
    from lxml import etree
    from omrbench import musicxml
    rest = "<note><rest/><duration>4</duration><voice>1</voice></note>"
    root = etree.fromstring(f'<score-partwise><part id="P1"><measure number="1">{_n("B", 3, ("start", 1))}'
                            f'{rest}{_n("B", 3, ("stop", 1))}</measure></part></score-partwise>')
    assert musicxml.slurs_to_ties(root) == 0 and len(root.findall(".//slur")) == 2

def test_slur_beside_a_tie_on_the_same_notes_is_dropped():
    from lxml import etree
    from omrbench import musicxml
    n = ('<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice>'
         '<notations>{}</notations></note>')
    root = etree.fromstring(f'<score-partwise><part id="P1"><measure number="1">'
                            f'{n.format('<tied type="start"/><slur type="start"/>')}{n.format('<slur type="stop"/>')}'
                            f'</measure></part></score-partwise>')
    assert musicxml.slurs_to_ties(root) == 1
    a, b = root.findall(".//note")
    assert not root.findall(".//slur") and b.find("notations/tied").get("type") == "stop"


def _c(steps, tie="", chord=False):
    out = ""
    for k, st in enumerate(steps):
        t = f'<tied type="{tie}"/>' if tie and k == 0 else ""
        out += (f"<note>{'<chord/>' if k or chord else ''}<pitch><step>{st}</step><octave>4</octave></pitch>"
                f"<duration>4</duration><voice>1</voice><notations>{t}</notations></note>")
    return out


def test_held_chord_gets_a_tie_on_every_note():
    from lxml import etree
    from omrbench import musicxml
    # C-E-G tied (on C only) to C-E-G: E and G get ties; C-E tied to C-F changes nothing
    xml = (f'<score-partwise><part id="P1"><measure number="1">{_c("CEG", "start")}</measure>'
           f'<measure number="2">{_c("CEG", "stop")}{_c("CE", "start")}{_c("CF")}</measure></part></score-partwise>')
    root = etree.fromstring(xml)
    assert musicxml.tie_held_chords(root) == 2
    notes = root.findall(".//note")
    assert all(n.find("notations/tied[@type='start']") is not None for n in notes[:3])
    assert all(n.find("notations/tied[@type='stop']") is not None for n in notes[3:6])
    assert notes[4].find("tie").get("type") == "stop"
    assert notes[7].find("notations/tied") is None and notes[9].find("notations/tied") is None


def test_fermata_most_parts_have_goes_onto_the_others():
    from lxml import etree
    from omrbench import musicxml
    def part(fermata, rest=False):
        f = "<notations><fermata/></notations>" if fermata else ""
        body = "<rest/>" if rest else "<pitch><step>C</step><octave>4</octave></pitch>"
        return etree.fromstring(f'<part><measure number="1"><attributes><divisions>1</divisions></attributes>'
                                f'<note>{body}<duration>4</duration>{f}</note></measure></part>')
    parts = [part(True), part(True, rest=True), part(False, rest=True)]
    assert musicxml.share_fermatas(parts) == 1
    assert parts[2].find(".//fermata") is not None
    lone = [part(True), part(False), part(False)]
    assert musicxml.share_fermatas(lone) == 0


def test_dynamic_only_one_book_has_goes():
    from lxml import etree
    from omrbench import musicxml
    def part(dyn=""):
        d = f"<direction><direction-type><dynamics><{dyn}/></dynamics></direction-type></direction>" if dyn else ""
        return etree.fromstring(f'<part><measure number="1">{d}<note><pitch><step>C</step><octave>4</octave>'
                                f'</pitch><duration>4</duration></note></measure></part>')
    books = [[part("ff")], [part("p")], [part("p")], [part()]]
    assert musicxml.drop_lone_marks(books, "dynamics", 4) == 1      # ff: no other book has it
    assert books[0][0].find(".//direction") is None and books[1][0].find(".//p") is not None
    assert musicxml.drop_lone_marks(books[1:], "dynamics", 4) == 0   # only 3 books play
    books = [[part("ff")], [part("p")], [part("p")], [part()]]
    books[0][0].find(".//direction").set("omrbench-agree", "1")      # D9: two readers read it
    assert musicxml.drop_lone_marks(books, "dynamics", 4) == 0
    musicxml.strip_internal_attrs(books[0][0])
    assert not books[0][0].find(".//direction").attrib
    books[0][0].set("omrbench-drawn", "1")      # a glyph of a vector PDF is printed
    assert musicxml.drop_lone_marks(books, "dynamics", 4) == 0
    musicxml.strip_internal_attrs(books[0][0])
    assert musicxml.drop_lone_marks(books, "dynamics", 4) == 1


def test_word_only_one_book_has_goes_playing_words_stay():
    from lxml import etree
    from omrbench import musicxml
    def part(*words):
        d = "".join(f"<direction><direction-type><words>{w}</words></direction-type></direction>" for w in words)
        return etree.fromstring(f'<part><measure number="1">{d}<note><pitch><step>C</step><octave>4</octave>'
                                f'</pitch><duration>4</duration></note></measure></part>')
    books = [[part("Tamb.", "pizz.")], [part("Rit.")], [part("rit.")], [part()]]
    assert musicxml.drop_lone_marks(books, "words", 4) == 1      # Tamb.: no other book; pizz. kept
    assert [w.text for w in books[0][0].iter("words")] == ["pizz."]
    assert len(books[1][0].findall(".//direction")) == 1          # rit. in two books stays


def test_play_techniques_give_playing_words_their_sound():
    from lxml import etree
    from omrbench.musicxml import play_techniques
    words = ["pizz.", "Arco", "gedämpft", "offen", "solo"]
    root = etree.fromstring("<score-partwise><part id='P1'><measure number='1'>" + "".join(
        f"<direction><direction-type><words>{w}</words></direction-type></direction>" for w in words)
        + "</measure></part></score-partwise>")
    assert play_techniques(root) == 4
    snd = [d.find("sound") for d in root.iter("direction")]
    assert [snd[0].get("pizzicato"), snd[1].get("pizzicato")] == ["yes", "no"]
    assert [snd[2].findtext("play/mute"), snd[3].findtext("play/mute"), snd[4]] == ["on", "off", None]


def test_drop_duplicate_curves_keeps_one_slur_per_note_pair():
    from lxml import etree
    from omrbench.musicxml import drop_duplicate_curves
    root = etree.fromstring("<score-partwise><part id='P1'><measure number='1'>"
                            + _n("C", 4, ("start", 1), ("start", 2)) + _n("D", 4, ("stop", 1), ("stop", 2))
                            + _n("E", 4, ("start", 1)) + _n("F", 4, ("stop", 1))
                            + "</measure></part></score-partwise>")
    assert drop_duplicate_curves(root) == 1
    assert len(root.findall(".//slur")) == 4


def test_text_layer_labels_only_where_the_ocr_has_none():
    from types import SimpleNamespace

    from omrbench.pipeline.text import missed_labels
    lines = [(12, 450.0, 205.0, "DMITRY: (cont.)"), (12, 130.0, 187.0, "VLAD:"),
             (12, 300.0, 400.0, "GLEB: We hear you, comrades, and more"), (11, 50.0, 50.0, "VLAD:"),
             (12, 60.0, 600.0, "Cue: Applause")]
    seen = [SimpleNamespace(x=131.0, top=190.0)]          # "VLAD:" read by the OCR
    assert missed_labels(lines, 12, seen, 2.0) == [(450.0, 205.0, "DMITRY")]


def test_slur_stop_without_its_start_is_dropped():
    from lxml import etree
    from omrbench import musicxml
    root = etree.fromstring('<score-partwise><part id="P1"><measure number="1"><note><pitch><step>C</step>'
                            '<octave>4</octave></pitch><duration>4</duration><notations><slur type="stop"/>'
                            '</notations></note></measure></part></score-partwise>')
    musicxml.drop_duplicate_curves(root)
    assert root.find(".//slur") is None and root.find(".//notations") is None


def test_dedup_lyrics_keeps_first_voice_only():
    from lxml import etree
    from omrbench.musicxml import dedup_lyrics

    def part(pid, words):
        notes = "".join(f"<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration>"
                        f"<lyric><text>{w}</text></lyric></note>" for w in words)
        return f'<part id="{pid}"><measure number="1"><attributes><divisions>1</divisions></attributes>{notes}</measure></part>'
    root = etree.fromstring(
        '<score-partwise><part-list>'
        '<score-part id="P1"><part-name>Women</part-name></score-part>'
        '<score-part id="P2"><part-name>Men</part-name></score-part>'
        '<score-part id="P3"><part-name>Anya</part-name></score-part></part-list>'
        + part("P1", ["la", "di"]) + part("P2", ["La", "di"]) + part("P3", ["la", "di"]) + "</score-partwise>")
    women, men, anya = root.findall("part")
    anya.findall(".//lyric/text")[1].text = "dum"
    assert dedup_lyrics([women, men, anya]) == 3
    assert [[t.text for t in p.findall(".//lyric/text")] for p in (women, men, anya)] == [["la", "di"], [], ["dum"]]


def test_men_get_marks_only_where_they_differ_from_the_women():
    from lxml import etree
    from omrbench.musicxml import dedup_sung_marks

    def part(dyn, stop):
        wedge = "<direction><direction-type><wedge type='{}'/></direction-type></direction>"
        note = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration></note>"
        return etree.fromstring(
            f"<part><measure><attributes><divisions>1</divisions></attributes><direction><direction-type><dynamics><{dyn}/>"
            f"</dynamics></direction-type></direction>{wedge.format('crescendo')}{note}{note}"
            f"{wedge.format('stop') + note if stop == 2 else note + wedge.format('stop')}</measure></part>")
    women, men = part("p", 2), part("p", 2)
    assert dedup_sung_marks([women], men) == 2 and men.find(".//direction") is None
    assert women.find(".//dynamics/p") is not None and len(women.findall(".//wedge")) == 2
    men = part("f", 3)      # another dynamic, a hairpin with another end
    assert dedup_sung_marks([women], men) == 0 and len(men.findall(".//direction")) == 3


def test_barline_vote_needs_two_books():
    from lxml import etree
    from omrbench import musicxml
    rep = '<barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>'

    def part(n, mark_at=0):
        return etree.fromstring('<part>' + ''.join(f'<measure>{rep if i == mark_at else ""}</measure>'
                                                   for i in range(n)) + '</part>')
    one, other = part(3), part(4)
    musicxml.share_barlines([[one], [other]], 3)     # one book with the song's bar count: kept as read
    assert one.find("measure/barline/repeat") is not None and other.find(".//repeat") is None
    a, b, c = part(3), part(3), part(3, mark_at=1)
    assert musicxml.share_barlines([[a], [b], [c]], 3) == 3     # 2 of 3 books: bar 1 in all 3, bar 2 out
    assert all(p[0].find("barline/repeat") is not None and p[1].find("barline") is None for p in (a, b, c))
    # R27: a kept start without a kept end gets the first of the ends with the most votes
    fwd = '<barline location="left"><bar-style>heavy-light</bar-style><repeat direction="forward"/></barline>'

    def marks(n, start, end):
        return etree.fromstring('<part>' + ''.join(
            f'<measure>{fwd if i == start else ""}{rep if i == end else ""}</measure>' for i in range(n)) + '</part>')
    books = [[marks(4, 0, 1)], [marks(4, 0, 2)], [marks(4, 9, 9)], [marks(4, 9, 9)]]
    musicxml.share_barlines(books, 4)
    assert [i for i, m in enumerate(books[2][0]) if m.find("barline/repeat[@direction='backward']") is not None] == [1]


def test_one_double_barline_at_a_cut_is_one_vote():
    # Anastasia 5B: printed after bar 1, the cut's empty bars 2-3 stand before it in some books and after it in others
    from lxml import etree
    from omrbench import musicxml
    double = '<barline location="right"><bar-style>light-light</bar-style></barline>'

    def part(at):
        return etree.fromstring('<part>' + ''.join(
            f'<measure><note>{"<rest/>" if i in (1, 2) else "<pitch/>"}</note>{double if i == at else ""}</measure>'
            for i in range(5)) + '</part>')
    books = [[part(at)] for at in (0, 2, 2, 9, 9)]
    musicxml.share_barlines(books, 5)
    # it belongs to the bar before the cut (user 2026-12-25), also when most books read it after the empty bars
    assert all([i for i, m in enumerate(b[0]) if m.findtext("barline/bar-style") == "light-light"] == [0] for b in books)
    # a silent bar between two printed double barlines (Ghost 8 bars 125, 126): both stay
    both = part(0)
    etree.SubElement(both[2], "barline", location="right").append(etree.fromstring("<bar-style>light-light</bar-style>"))
    books = [[both], [part(0)], [part(2)]]
    musicxml.share_barlines(books, 5)
    assert all([i for i, m in enumerate(b[0]) if m.findtext("barline/bar-style") == "light-light"] == [0, 2] for b in books)


def test_tie_over_three_bars_and_slur_over_seven_are_dropped():
    from lxml import etree
    from omrbench.musicxml import drop_long_curves

    def bar(k, *notes):
        return f"<measure number='{k}'>{''.join(notes)}</measure>"

    def tied(step, typ):
        return (f"<note><pitch><step>{step}</step><octave>4</octave></pitch><duration>4</duration>"
                f"<tie type='{typ}'/><voice>1</voice><notations><tied type='{typ}'/></notations></note>")
    bars = [bar(1, tied("C", "start"), tied("D", "start"), _n("E", 4, ("start", 1)), _n("F", 4, ("start", 2))),
            bar(2, tied("D", "stop"))] + [bar(k) for k in range(3, 6)] \
        + [bar(6, _n("E", 4, ("stop", 2))), bar(7, tied("C", "stop"))] + [bar(8, _n("F", 4, ("stop", 1)))]
    root = etree.fromstring("<score-partwise><part id='P1'>" + "".join(bars) + "</part></score-partwise>")
    assert drop_long_curves(root) == 2              # C tie 1 -> 7, slur 1 over 1 -> 8; slur 2 (1 -> 6) stays
    assert len(root.findall(".//tied")) == len(root.findall(".//tie")) == 2
    assert [s.get("number") for s in root.iter("slur")] == ["2", "2"]
    # a voice change: bar 2 holds the C in voice 2, the tie 1 -> 3 stays
    v2 = tied("C", "start").replace("<voice>1</voice>", "<voice>2</voice>").replace("<tie type='start'/>", "")
    v2 = v2.replace("<notations><tied type='start'/></notations>", "")
    root = etree.fromstring("<score-partwise><part id='P1'>" + bar(1, tied("C", "start")) + bar(2, v2)
                            + bar(3, tied("C", "stop")) + "</part></score-partwise>")
    assert drop_long_curves(root) == 0


def test_slur_to_a_rest_is_dropped():
    from lxml import etree
    from omrbench.musicxml import drop_long_curves
    rest = '<note><rest/><duration>4</duration><voice>1</voice><notations><slur type="stop" number="1"/></notations></note>'
    root = etree.fromstring("<score-partwise><part id='P1'><measure number='1'>" + _n("E", 3, ("start", 1)) + rest
                            + _n("F", 3, ("start", 1)) + _n("G", 3, ("stop", 1)) + "</measure></part></score-partwise>")
    assert drop_long_curves(root) == 1          # E -> rest goes, F -> G stays
    assert len(root.findall(".//slur")) == 2


def test_one_instrument_percussion_part_on_the_single_line():
    from omrbench.pipeline.assemble import one_line_position
    tamb = {"name": "Tambourine", "clef": "percussion", "sound": "drum.tambourine"}
    assert one_line_position({0: tamb}) == "E4"
    assert one_line_position({0: {**tamb, "sound": "wood.wood-block"}}) == "D4"
    assert one_line_position({0: {"name": "Drum Set", "clef": "percussion", "kit": True}}) is None
    assert one_line_position({0: {"name": "Glock", "clef": "pitched", "sound": "x"}}) is None
    assert one_line_position({}) is None


def test_printed_hyphens_decide_the_syllabic():
    from types import SimpleNamespace
    from omrbench.pipeline.layout import Text
    from omrbench.pipeline.vocal import _printed_syllabic
    st = SimpleNamespace(id=1, bottom=0, interline=10)
    syl = lambda x, v: Text(page=1, staff=1, x=x, y=20, w=20, h=10, value=v, kind="syllable", syllabic="begin")
    found, by, re_, cent = syl(0, "found"), syl(50, "by"), syl(100, "re"), syl(150, "cent")
    page = SimpleNamespace(texts=[found, by, re_, cent])
    carry = {}
    out = _printed_syllabic(st, page, ([(135, 25), (185, 25)], []), carry, 1)   # "re-cent-" to the next line
    assert [out[id(t)] for t in (found, by, re_, cent)] == ["single", "single", "begin", "middle"]
    assert carry == {(1, 1): True}


def test_treble_part_keeps_its_first_clef():
    from lxml import etree
    from omrbench.musicxml import keep_first_clef

    def clef(s, l):
        return f"<attributes><clef><sign>{s}</sign><line>{l}</line></clef></attributes>"
    xml = f"<part><measure>{clef('G', 2)}</measure><measure>{clef('F', 4)}</measure><measure>{clef('G', 2)}</measure></part>"
    part = etree.fromstring(xml)
    assert keep_first_clef(part) == 1 and len(part.findall(".//clef")) == 1
    cello = etree.fromstring(xml.replace("<sign>G</sign><line>2</line>", "<sign>F</sign><line>4</line>", 1))
    assert keep_first_clef(cello) == 0 and len(cello.findall(".//clef")) == 3


def test_duplicate_direction_at_the_same_onset_goes():
    from lxml import etree
    from omrbench.musicxml import drop_duplicate_directions
    mp = "<direction><direction-type><dynamics><mp/></dynamics></direction-type></direction>"
    note = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration></note>"
    root = etree.fromstring(f"<part><measure>{mp}{mp}{note}{mp}</measure></part>")
    assert drop_duplicate_directions(root) == 1 and len(root.findall(".//direction")) == 2


def test_text_layer_words_become_the_staffs_syllables():
    # R66: vector pages: the text-layer words under a vocal staff replace Audiveris' OCR syllables, one verse per line
    from omrbench.pipeline.layout import Page, Staff, System, Text
    from omrbench.pipeline.vocal import _layer_syllables
    st, low = Staff(1, 0, 100, 140, 0, 1000), Staff(2, 1, 300, 340, 0, 1000)
    page = Page(1, 1000, 1000, [System(1, 1, [st, low], [])],
                [Text(1, 1, 50, 160, 40, 20, "w1th", "syllable", verse=2)])
    words = [(50, 160, 40, 20, "with"), (120, 161, 30, 20, "me"), (50, 190, 40, 20, "two"), (50, 290, 40, 20, "Fl.")]
    _layer_syllables(page, st, words)
    assert [(t.value, t.verse) for t in page.texts] == [("with", 1), ("me", 1), ("two", 2)]


def test_syllables_of_the_next_staffs_upper_voice_are_left_out():
    """Ghost 3 bar 31: a held note over "Mehr und mehr", which the staff below sings; 16 Oda Mae's own stand as low."""
    from types import SimpleNamespace as NS

    from lxml import etree

    from omrbench.pipeline import assemble as A, bars as B
    from omrbench.pipeline.layout import Page, Staff, System
    from omrbench.pipeline.vocal import _attach_staff, _layer_syllables
    st, low = Staff(1, 0, 100, 140, 0, 1000), Staff(2, 1, 300, 340, 0, 1000)

    def sung(notes, words):
        page = Page(1, 1000, 1000, [System(1, 1, [st, low], [])], [])
        note = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>{}</duration><voice>1</voice></note>"
        bar = B.Bar([etree.fromstring(note.format(4 // notes)) for _ in range(notes)], "crop")
        plan = NS(n=1, xs=[(0, 400)], chosen={0: [bar]}, times=[("4", "4")])
        _layer_syllables(page, st, [(184 * k % 370, 232, 40, 20, w) for k, w in enumerate(words)])
        _attach_staff(plan, 0, st, page, 1, A.Stats(), {}, [])
        return [n.findtext("lyric/text") for n in bar.notes()]
    assert sung(1, ["Mehr", "und", "mehr"]) == [None]
    assert sung(2, ["Je", "sus"]) == ["Je", "sus"]


def test_fermata_dot_is_no_staccato():
    from lxml import etree

    from omrbench import musicxml
    def part(marks):
        return etree.fromstring('<part><measure number="1"><attributes><divisions>1</divisions></attributes>'
                                '<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration>'
                                f'<notations>{marks}</notations></note></measure></part>')
    dot = "<articulations><staccato/></articulations>"
    parts = [part("<fermata/>"), part("<fermata/>"), part(dot),
             part("<fermata/><articulations><accent/><staccato/></articulations>")]
    musicxml.share_fermatas(parts)
    assert all(p.find(".//fermata") is not None and p.find(".//staccato") is None for p in parts)
    assert parts[2].find(".//articulations") is None and parts[3].find(".//accent") is not None
    lone = [part(dot), part(dot)]
    musicxml.share_fermatas(lone)
    assert lone[0].find(".//staccato") is not None


def test_single_percussion_grace_is_slashed_a_pair_is_not():
    from lxml import etree

    from omrbench import musicxml
    def note(grace, head="unpitched"):
        return f'<note>{"<grace/>" if grace else ""}<{head}/><voice>1</voice></note>'
    m = etree.fromstring("<measure>" + note(1) + note(0) + note(1) + note(1) + note(0) + note(1, "pitch") + note(0)
                         + "</measure>")
    assert musicxml.slash_flams(m) == 1
    assert [g.get("slash") for g in m.iter("grace")] == ["yes", None, None, None]
    lone = etree.fromstring("<measure>" + note(1, "pitch").replace("<voice>", "<type>eighth</type><voice>") + note(0) + "</measure>")
    assert musicxml.slash_flams(lone) == 0 and musicxml.slash_flams(lone, pitched=True) == 1


def test_two_sixteenth_triplets_on_a_beat_become_a_sextuplet():
    from lxml import etree

    from omrbench import musicxml
    def triplet(chord=0):
        mod = ("<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>")
        one = "<note>{}<pitch/><duration>1</duration><voice>1</voice><type>16th</type>" + mod + "{}</note>"
        mark = '<notations><tuplet type="{}"/></notations>'
        return one.format("", mark.format("start")) + chord * one.format("<chord/>", "") + one.format("", "") + \
            one.format("", mark.format("stop"))
    def root(beat, *bars):
        head = f"<attributes><divisions>6</divisions><time><beats>4</beats><beat-type>{beat}</beat-type></time></attributes>"
        return etree.fromstring("<score-partwise><part>" + "".join(f"<measure>{head}{b}</measure>" for b in bars)
                                + "</part></score-partwise>")
    r = root(4, triplet(1) + triplet(), triplet())
    assert musicxml.join_sextuplets(r) == 1
    first, second = r.iter("measure")
    assert {e.text for e in first.iter("actual-notes")} == {"6"} and {e.text for e in second.iter("actual-notes")} == {"3"}
    assert [t.get("type") for t in first.iter("tuplet")] == ["start", "stop"]
    assert musicxml.join_sextuplets(root(8, triplet() + triplet())) == 0


def test_tie_closes_in_another_voice_of_the_staff():
    from lxml import etree

    from omrbench import musicxml
    def note(voice, tie="", step="C", staff=1):
        nt = f'<notations><tied type="{tie}"/></notations>' if tie else ""
        return (f"<note><pitch><step>{step}</step><octave>4</octave></pitch><duration>4</duration>"
                f"<voice>{voice}</voice><staff>{staff}</staff>{nt}</note>")
    root = etree.fromstring(f"<s><part><measure>{note(1, 'start')}</measure>"
                            f"<measure>{note(5, staff=2)}{note(1, step='D')}{note(2)}</measure></part></s>")
    assert musicxml.close_ties(root) == 1
    assert [n.find("notations/tied[@type='stop']") is not None for n in root.iter("note")] == [False, False, False, True]


def test_song_end_barline_is_voted():
    from lxml import etree

    from omrbench import musicxml
    def part(*styles):
        return etree.fromstring("<part>" + "".join(
            f'<measure><barline location="right"><bar-style>{s}</bar-style></barline></measure>' if s else "<measure/>"
            for s in styles) + "</part>")
    for ends, want in ((("light-light", "light-light", "light-heavy"), "light-light"),
                       (("light-light", "light-heavy", "light-heavy"), "light-heavy")):
        parts = [part("", e) for e in ends]
        musicxml.share_barlines([[p] for p in parts], 2)
        assert [[b.text for b in p.iter("bar-style")] for p in parts] == [[want]] * 3
