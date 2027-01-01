"""scripts/review_lint.py on a tiny two-part score: findings and the fix-safe edits."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import review_lint as L  # noqa: E402

BAR = ("<Measure><voice>{ts}<Chord><durationType>half</durationType><dots>1</dots><Note><pitch>{p}</pitch>"
       "<tpc>14</tpc></Note></Chord></voice></Measure>")
PART = ("<Part><Staff/><trackName>{n}</trackName><Instrument><instrumentId>strings.violin</instrumentId>"
        "<minPitchP>55</minPitchP><maxPitchP>103</maxPitchP></Instrument></Part>")
TS = "<TimeSig><sigN>3</sigN><sigD>4</sigD></TimeSig>"


def test_lint_findings_and_fixes(tmp_path):
    s1 = BAR.format(ts=TS, p=60) + BAR.format(ts="", p=40) + (
        "<Measure><voice><Rest><durationType>measure</durationType><duration>4/4</duration></Rest></voice></Measure>")
    hp = ('<Spanner type="HairPin"><HairPin><subtype>0</subtype></HairPin><next><location><measures>1</measures>'
          '</location></next></Spanner>')
    s2 = (BAR.format(ts=TS, p=60).replace("<Chord>", hp + hp + "<Chord>")
          + BAR.format(ts="", p=62).replace("<Chord>", '<Spanner type="HairPin"><prev><location><measures>-1'
                                                       '</measures></location></prev></Spanner>' * 2 + "<Chord>")
          + BAR.format(ts="", p=64))
    xml = (f"<museScore><Score>{PART.format(n='A')}{PART.format(n='B')}<Staff id='1'>{s1}</Staff>"
           f"<Staff id='2'>{s2}</Staff></Score></museScore>")
    f = tmp_path / "s.mscx"
    f.write_text(xml)
    out = L.lint(f)
    assert "2: [range]" in out and "3: [length] voice 1: whole-bar rest of 4/4" in out
    assert "1: [span] two identical hairpins  [fix-safe]" in out
    L.lint(f, fix_safe=True)
    again = L.lint(f)
    assert "[length]" not in again and "[span]" not in again and "[range]" in again


def test_moved_and_hidden_rests(tmp_path):
    rest = lambda kind, extra: f"<Rest>{extra}<durationType>{kind}</durationType></Rest>"
    bar = lambda *voices: "<Measure>" + "".join(f"<voice>{v}</voice>" for v in voices) + "</Measure>"
    whole = lambda extra: rest("measure", extra).replace("</Rest>", "<duration>3/4</duration></Rest>")
    hide = "<visible>0</visible>"
    note = "<Chord><durationType>{}</durationType><Note><pitch>62</pitch><tpc>16</tpc></Note></Chord>"
    staff = (bar(TS + whole('<offset x="0" y="-4"/>')) + bar(whole(hide))
             + bar(whole(hide), note.format("half") + note.format("quarter"))        # covered by the second voice
             + bar(note.format("half") + rest("quarter", hide)))
    f = tmp_path / "r.mscx"
    f.write_text(f"<museScore><Score>{PART.format(n='A')}<Staff id='1'>{staff}</Staff></Score></museScore>")
    found = [x for x in L.lint(f, fix_safe=True).splitlines() if "[rest]" in x]
    assert found == ["1: [rest] moved away from its normal place  [fixed]",
                     "2: [rest] the bar shows nothing, its rest is hidden  [fixed]",
                     "4: [rest] nothing is shown for 1 quarters @2: note or rest missing?"]
    xml = f.read_text()
    assert "<offset" not in xml and xml.count(hide) == 2
    assert L.lint(f).count("[rest]") == 1


def test_tempo_staff_text_to_one_system_text_and_cross_staff_gliss(tmp_path):
    st = lambda txt: f"<StaffText><text>{txt}</text></StaffText>"
    bars = lambda first, txt="": BAR.format(ts=TS, p=60) + BAR.format(ts="", p=62).replace("<Chord>", txt + "<Chord>")
    parts = "".join(PART.format(n=n) for n in "ABCD")
    staves = (f"<Staff id='1'>{bars(1, st('Con mosso (In 1)'))}</Staff>"
              f"<Staff id='2'>{bars(1, st('Con mosso (In 1))'))}</Staff>"
              f"<Staff id='3'>{bars(1, st('con mosso (in 1)'))}</Staff>"
              f"<Staff id='4'>{bars(1, st('pizz.'))}</Staff>")
    f = tmp_path / "t.mscx"
    f.write_text(f"<museScore><Score>{parts}{staves}</Score></museScore>")
    out = L.lint(f)
    assert '2: [text] "Con mosso (In 1)" as staff text in 3 parts at bar 2' in out and "pizz" not in out
    L.lint(f, fix_safe=True)
    xml = f.read_text()
    assert xml.count("Con mosso") == 1 and "<SystemText><text>Con mosso (In 1)</text>" in xml and "pizz." in xml
    # a glissando from staff 2 to staff 1 of one keyboard part: both halves found, no finding
    kb = PART.replace("<Staff/>", "<Staff/><Staff/>").replace("strings.violin", "keyboard.piano")
    g1 = ('<Spanner type="Glissando"><prev><location><staves>1</staves></location></prev></Spanner>')
    g2 = ('<Spanner type="Glissando"><Glissando><subtype>1</subtype></Glissando><next><location><staves>-1</staves>'
          '</location></next></Spanner>')
    b1 = BAR.format(ts=TS, p=72).replace("<pitch>", g1 + "<pitch>")
    b2 = BAR.format(ts=TS, p=48).replace("<pitch>", g2 + "<pitch>")
    f.write_text(f"<museScore><Score>{kb.format(n='K')}<Staff id='1'>{b1}</Staff><Staff id='2'>{b2}</Staff>"
                 "</Score></museScore>")
    assert "[span]" not in L.lint(f)
    f.write_text(f.read_text().replace(g1, ""))
    assert "cross-staff Glissando start without its partner on staff 1" in L.lint(f)


def test_delete_insert_bar_keep_signatures_and_spanners():
    import review_edit as E
    from lxml import etree
    rest = "<Rest><durationType>measure</durationType><duration>3/4</duration></Rest>"
    slur = ('<Spanner type="Slur"><Slur/><next><location><measures>{m}</measures></location></next></Spanner>')
    end = ('<Spanner type="Slur"><prev><location><measures>-{m}</measures></location></prev></Spanner>')
    ch = "<Chord><durationType>half</durationType><dots>1</dots><Note><pitch>{p}</pitch><tpc>14</tpc></Note></Chord>"
    bars = [f"<voice>{TS}{slur.format(m=2)}{ch.format(p=60)}</voice>", f"<voice>{rest}</voice>",
            f"<voice>{end.format(m=2)}{ch.format(p=62)}</voice>",
            f"<voice><KeySig><concertKey>1</concertKey></KeySig>{ch.format(p=64)}</voice>",
            f"<voice>{ch.format(p=65)}<BarLine><subtype>end</subtype></BarLine></voice>", f"<voice>{rest}</voice>"]
    xml = "<museScore><Score><Staff id='1'>" + "".join(f"<Measure>{b}</Measure>" for b in bars) + "</Staff></Score></museScore>"
    score = etree.fromstring(xml).find("Score")
    E.delete_bar(score, [1], 2)
    ms = E.staff(score, 1).findall("Measure")
    assert len(ms) == 6 and ms[1].findtext(".//pitch") == "62"           # content moved up one bar
    assert ms[3].find(".//KeySig") is not None and ms[2].find(".//KeySig") is None   # key stays at bar 4
    assert ms[4].find(".//BarLine") is not None                           # barline stays at bar 5
    assert ms[0].findtext(".//next/location/measures") == "1"            # slur 1 -> 2 now
    assert ms[5].find(".//Chord") is None
    E.insert_bar(score, [1], 2)
    ms = E.staff(score, 1).findall("Measure")
    assert ms[2].findtext(".//pitch") == "62" and ms[0].findtext(".//next/location/measures") == "2"
    assert ms[3].find(".//KeySig") is not None and ms[4].find(".//BarLine") is not None
    try:
        E.delete_bar(score, [1], 1)
        raise AssertionError("bar with notes deleted")
    except ValueError:
        pass


def test_one_line_percussion_gets_legend_sound(tmp_path):
    legend = L._legends().get("Triangel")
    assert legend, "drumkit.yaml has a Triangel kit"
    part = ("<Part><Staff><StaffType group='percussion'><name>perc5Line</name></StaffType></Staff>"
            "<trackName>Triangel</trackName><Instrument><instrumentId>metal.triangle</instrumentId>"
            "<Drum pitch='36'><head>normal</head><line>0</line><name>Bass Drum</name></Drum></Instrument></Part>")
    bar = ("<Measure><voice><TimeSig><sigN>3</sigN><sigD>4</sigD></TimeSig><Chord><durationType>half</durationType>"
           "<dots>1</dots><Note><pitch>64</pitch><tpc>18</tpc></Note></Chord></voice></Measure>")
    f = tmp_path / "d.mscx"
    f.write_text(f"<museScore><Score>{part}<Staff id='1'>{bar}</Staff></Score></museScore>")
    assert "[drum]" in L.lint(f)
    L.lint(f, fix_safe=True)
    xml = f.read_text()
    assert "[drum]" not in L.lint(f) and f"<pitch>{legend[0][0]}</pitch>" in xml
    assert "<lines>1</lines>" in xml and "Bass Drum" not in xml


def test_hairpin_starts_sextuplets_and_grace_strokes(tmp_path):
    note = "<Note><pitch>60</pitch><tpc>14</tpc></Note>"
    small = f"<Chord><durationType>16th</durationType>{note}</Chord>"
    triplet = ("<Tuplet><normalNotes>2</normalNotes><actualNotes>3</actualNotes><baseNote>16th</baseNote>"
               f"<Number><text>3</text></Number></Tuplet>{small * 3}<endTuplet/>")
    grace = f"<Chord><appoggiatura/><durationType>eighth</durationType>{note}</Chord>"
    quarter = f"<Chord><durationType>quarter</durationType>{note}</Chord>"
    hairpin = ('<Spanner type="HairPin"><HairPin><subtype>0</subtype></HairPin><next><location>'
               "<measures>1</measures><fractions>{}</fractions></location></next></Spanner>")
    end = '<Spanner type="HairPin"><prev><location><measures>-1</measures><fractions>{}</fractions></location></prev></Spanner>'
    # bar 1: mf on beat 1, a hairpin on the second note of the group; bar 2: its end, then one between two notes
    group = triplet.replace(small, small + hairpin.format("-7/24"), 1)
    bars = (f"<Measure><voice>{TS}{quarter}<Dynamic><subtype>mf</subtype></Dynamic>{group}{triplet}{grace}{quarter}</voice></Measure>"
            f"<Measure><voice>{end.format('7/24')}<location><fractions>1/8</fractions></location>{hairpin.format('-1/8')}"
            f"<location><fractions>-1/8</fractions></location>{quarter * 3}</voice></Measure>"
            f"<Measure><voice>{end.format('1/8')}{grace}{grace}{quarter * 3}</voice></Measure>")
    f = tmp_path / "s.mscx"
    bars = bars.replace(quarter, f"<PlayTechAnnotation><text>pizz.</text></PlayTechAnnotation>{quarter}", 1)
    f.write_text(f"<museScore><Score>{PART.format(n='A')}<Staff id='1'>{bars}</Staff></Score></museScore>")
    out = L.lint(f, scans={"1"})
    assert '1: [playback] "pizz." does not change the sound: playTechType pizzicato  [fix-safe]' in out
    assert "1: [hairpin] starts @7/6, shortly after the dynamic @1  [fix-safe]" in out
    assert "2: [hairpin] starts @1/2, between two notes @0  [fix-safe]" in out
    assert out.count("[tuplet]") == 1 and out.count("[grace]") == 1         # two graces in a row have no stroke
    assert "[grace] single grace note without a stroke\n" in L.lint(f)      # a drawn page: named, not changed
    L.lint(f, fix_safe=True, scans={"1"})
    again = L.lint(f, scans={"1"})
    assert not any(k in again for k in ("[playback]", "[hairpin]", "[tuplet]", "[grace]", "[span]", "[length]"))
    score = L.etree.parse(str(f)).getroot().find("Score")
    starts, ends = L.E.spanner_ends(score, 1)
    assert [(b, t) for _, b, t in starts] == [(1, L.F(1, 4)), (2, 0)] and [b for _, b, _ in ends] == [2, 3]
    assert [L._target(s, b, t, "next") for s, b, t in starts] == [(2, 0), (3, 0)]
    assert f.read_text().count("<actualNotes>6</actualNotes>") == 1 and f.read_text().count("<acciaccatura/>") == 1
