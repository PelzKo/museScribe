from lxml import etree

from omrbench.pipeline.bars import Bar, restaff


def test_restaff_clef_change_on_renumbered_staff():
    """A mid-bar clef change on kept staff 3 -> new staff 2 (KeyError before: number mapped twice)."""
    attr = etree.fromstring('<attributes><clef number="3"><sign>F</sign><line>4</line></clef></attributes>')
    note = etree.fromstring('<note><pitch><step>C</step><octave>3</octave></pitch><duration>4</duration>'
                            '<voice>5</voice><staff>3</staff></note>')
    bar = Bar([attr, note], "audiveris", staves=3)
    out = restaff([(bar, [1, 3])])
    clefs = [c for el in out.items if el.tag == "attributes" for c in el.findall("clef")]
    assert [c.get("number") for c in clefs] == ["2"]
