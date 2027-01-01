"""scripts/second_look.py: what it flags, and the marks it writes."""
import sys
from fractions import Fraction as F
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import second_look as L  # noqa: E402

NOTE = "<Chord><durationType>whole</durationType><Note><pitch>60</pitch><tpc>14</tpc></Note></Chord>"
REST = "<Rest>{}<durationType>measure</durationType><duration>4/4</duration></Rest>"
HIDDEN = REST.format("<visible>0</visible>")
SLUR = '<Spanner type="Slur"><Slur/><next><location><measures>1</measures></location></next></Spanner>'


def make(*bars):
    body = "".join(f"<Measure>{''.join(f'<voice>{v}</voice>' for v in b)}</Measure>" for b in bars)
    return etree.fromstring('<Score><Part><Staff/><trackName>Horn</trackName><Instrument id="horn"><instrumentId>brass.'
                            f'french-horn</instrumentId></Instrument></Part><Staff id="1">{body}</Staff></Score>')


def test_check(tmp_path):
    answer = tmp_path / "horn.txt"
    answer.write_text('{"s":1,"b":3,"k":"slur","set":[]}\nno json\n')
    slurred = NOTE.replace("<Note>", SLUR + "<Note>")
    old = make([NOTE], [NOTE], [slurred], [NOTE], [NOTE])
    new = make([HIDDEN], [HIDDEN, NOTE], [NOTE], [NOTE, NOTE], [NOTE + NOTE])
    found = {k: dict(v) for k, v in L.check(old, new, [answer]).items()}
    assert found == {"all notes removed by the review": {"Horn": [1]}, "blank gap (hidden rest)": {"Horn": [1]},
                     "slur removed by the review": {"Horn": [3]}, "bar too long or too short": {"Horn": [5]}}


def test_marks():
    hairpin = '<Spanner type="HairPin"><HairPin><direction>up</direction></HairPin></Spanner>'
    sc = make(["<Tempo><tempo>1</tempo><text>x</text></Tempo>" + NOTE], [hairpin + NOTE],
              [REST.format('<offset x="0" y="-4"/>')])
    L.let_ring(sc, 1, 1)
    L.let_ring(sc, 1, 1)
    L.pedals(sc, 1, [(1, F(0)), (2, F(0)), (3, F(0))])
    assert L.tempo(sc, 1, "Magical", "metNoteHalfUp", 60, 2) == 1
    assert L.tidy(sc) == 2
    assert len(list(sc.iter("LaissezVib"))) == 1 and sc.findtext(".//tempo") == "2"
    assert "".join(sc.find(".//Tempo/text").itertext()) == "Magical metNoteHalfUp = 60"
    assert [len(list(m.iter("Pedal"))) for m in sc.iter("Measure")] == [1, 1, 0]
    assert sc.find(".//Rest/offset") is None and sc.findtext(".//direction") == "down"
