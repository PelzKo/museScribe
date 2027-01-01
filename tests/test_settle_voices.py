"""Bars MuseScore calls corrupt (or crashes on) are laid out again before writing."""
from fractions import Fraction

from lxml import etree

from omrbench import musicxml
from omrbench.pipeline import bars as B

TYPES = {0.25: "16th", 0.5: "eighth", 1: "quarter", 2: "half", 4: "whole"}
D = 12


def n(step, q, voice=1, triplet=False, extra=""):
    what = "<rest/>" if step == "r" else f"<pitch><step>{step}</step><octave>4</octave></pitch>"
    tm = "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>"
    dur = int(q * D * (Fraction(2, 3) if triplet else 1))
    return etree.fromstring(f"<note>{extra}{what}<duration>{dur}</duration><voice>{voice}</voice>"
                            f"<type>{TYPES[q]}</type>{tm if triplet else ''}</note>")


def back(q):
    return etree.fromstring(f"<backup><duration>{int(q * D)}</duration></backup>")


def layout(bar):
    """(voice, onset, length, step) in quarters; a chord note has the onset of its chord."""
    return [(e.findtext("voice"), on / D, int(e.findtext("duration")) / D, e.findtext("pitch/step") or "r")
            for on, e in B.onsets(bar) if e.tag == "note"]


def settled(items, length=4):
    bar = B.Bar(items, "crop")
    changed = B.settle_voices(bar, length * D, D)
    return changed, layout(bar), bar


def test_good_bar_stays():
    items = [n("C", 2), n("r", 2), back(4), n("E", 1, 2)]
    changed, _, bar = settled(list(items))
    assert not changed and bar.items == items
    assert not settled([n("C", 1, triplet=True) for _ in range(6)])[0]


def test_overlapping_notes_out_of_time_order():      # Anastasia 12 bar 220: MuseScore crashed
    changed, out, bar = settled([n("C", .5), n("D", .5), back(1), n("C", .5), n("E", .5), n("F", 2), n("G", 1)])
    assert changed and out == [("1", 0, .5, "C"), ("1", .5, .5, "D"), ("1", .5, .5, "E"), ("1", 1, 2, "F"),
                               ("1", 3, 1, "G")]
    assert not B.settle_voices(bar, 4 * D, D)        # nothing left to repair


def test_notes_past_the_bar_end_move_in():
    skip = etree.fromstring(f"<forward><duration>{D}</duration></forward>")
    changed, out, _ = settled([n("C", 1), n("D", 2), skip, n("E", 1)])
    assert changed and out == [("1", 0, 1, "C"), ("1", 1, 2, "D"), ("1", 3, 1, "E")]


def test_incomplete_triplet_becomes_plain_notes():
    odd = etree.fromstring("<note><rest/><duration>40</duration><voice>1</voice></note>")
    changed, out, bar = settled([odd, n("C", .5, triplet=True), n("D", .5, triplet=True)])
    assert changed and [x for x in out if x[3] != "r"] == [("1", 3, .5, "C"), ("1", 3.5, .5, "D")]
    assert not list(bar.items[-1].iter("time-modification")) and sum(x[2] for x in out) == 4


def test_shorter_parts_get_rest_bars():
    def part(k):
        return f"<part><measure number='1'><attributes><divisions>2</divisions><time><beats>3</beats><beat-type>4" \
               f"</beat-type></time></attributes></measure>{'<measure/>' * (k - 2)}" \
               "<measure><barline location='right'><bar-style>light-heavy</bar-style></barline></measure></part>"
    score = etree.fromstring(f"<score-partwise>{part(3)}{part(2)}</score-partwise>")
    assert musicxml.pad_parts(score) == 1
    assert [len(p.findall("measure")) for p in score.findall("part")] == [3, 3]
    assert score.findall("part")[1].findtext("measure[3]/note/duration") == "6"
    assert [[b.text for b in m.iter("bar-style")] for m in score.findall("part")[1]] == [[], [], ["light-heavy"]]


def test_rests_without_height_and_no_blank_bars():
    """MuseScore moves a rest with a stored height and fills a staff without content with an invisible rest."""
    head = "<attributes><divisions>2</divisions><time><beats>2</beats><beat-type>4</beat-type></time>{}</attributes>"
    note = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>{}</duration><voice>1</voice><staff>1</staff></note>"
    rest = ("<note{}><rest measure='yes'><display-step>D</display-step><display-octave>5</display-octave></rest>"
            "<duration>{}</duration><voice>1</voice></note>")
    score = etree.fromstring(
        f"<score-partwise><part><measure>{head.format('<staves>2</staves>')}{note.format(4)}"
        f"<barline location='right'/></measure><measure>{note.format(2)}</measure><measure/></part>"
        f"<part><measure>{head.format('')}{rest.format('', 2)}</measure><measure>{rest.format(' print-object=' + repr('no'), 4)}"
        f"</measure><measure>{rest.format('', 2)}</measure></part></score-partwise>")
    assert musicxml.settle_rests(score) == (3, 6)
    keys, horn = score.findall("part")
    assert [[(e.tag, e.findtext("duration"), e.findtext("staff")) for e in m if e.tag in ("note", "backup")] for m in keys] == [
        [("note", "4", "1"), ("backup", "4", None), ("note", "4", "2")],
        [("note", "2", "1"), ("backup", "2", None), ("note", "4", "2")],      # the half-filled upper staff stays
        [("note", "2", "1"), ("backup", "2", None), ("note", "2", "2")]]      # a pickup bar: as long as its longest part
    assert keys.find("measure")[-1].tag == "barline"
    assert [n.findtext("duration") for n in horn.iter("note")] == ["4", "4", "2"]
    assert not score.xpath("//display-step | //note[@print-object]")
    assert musicxml.settle_rests(score) == (0, 0)


def test_stray_chord_mark_after_a_jump_and_typed_bar_rest():
    changed, out, _ = settled([n("C", 4), back(4), n("G", 4, 5, extra="<chord/>")])
    assert changed and out == [("1", 0, 4, "C"), ("5", 0, 4, "G")]
    rest = etree.fromstring('<note><rest measure="yes"/><duration>48</duration><voice>1</voice><type>quarter</type>'
                            '<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes>'
                            '</time-modification></note>')
    changed, out, _ = settled([rest])
    assert not changed and out == [("1", 0, 4, "r")] and rest.find("type") is None


def test_triplet_interrupted_by_another_voice():
    t = [n(s, 1, 5, triplet=True) for s in "CDE"]
    changed, _, bar = settled([t[0], back(Fraction(2, 3)), n("G", 4), back(Fraction(10, 3)), t[1], t[2], n("F", 2, 5)])
    assert changed and [e.tag for e in bar.items] == ["note", "backup"] + ["note"] * 4


def test_a_triplet_run_of_a_dotted_value_is_incomplete():      # Anastasia 16 bar 21: MuseScore called it corrupt
    changed, out, bar = settled([n("D", .25, triplet=True), n("E", 1, triplet=True), n("D", 1, triplet=True), n("C", 1), n("D", 1),
                                 n("C", .5)])
    assert changed and all(e.find("time-modification") is None for e in bar.notes())


def test_a_note_cut_to_a_triplets_length_is_no_lone_triplet():      # Ghost 9 bar 10
    items = [n("G", .5, triplet=True), n("B", .5), n("D", .5), n("E", .5), back(Fraction(1, 6)), n("A", .5, triplet=True)] + [
        n(x, .5, triplet=True) for x in "EACAE"]
    bar = settled(items)[2]
    B.settle_voices(bar, 4 * D, D)
    triplets = [e for e in bar.notes() if e.find("time-modification") is not None]
    assert len(triplets) % 3 == 0
