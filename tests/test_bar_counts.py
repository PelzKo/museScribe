"""Bar counts settled by the printed bar numbers."""
from types import SimpleNamespace as NS

from omrbench.pipeline import assemble as A


def test_counted_from_the_numbers_at_two_system_starts():
    starts = [(53, False), (57, False), (61, True), None, (70, False)]
    assert A._counted(0, starts, None) == 4
    assert A._counted(0, starts, [(54, "A"), (54, "B")]) == 6      # two lettered bars between them
    assert A._counted(1, starts, None) == 4
    assert A._counted(2, starts, None) is None                     # a cut ("to 97") in the system
    assert A._counted(3, starts, None) is None and A._counted(4, starts, None) is None


def test_recount_takes_the_one_system_that_explains_the_surplus():
    def plan(n, others, widths=None, right=None):
        stacks, x = [], 0
        for w in widths or [400] * n:
            stacks.append(NS(left=x, right=x + w))
            x += w
        return NS(counts=(n, frozenset({n, *others})), system=NS(stacks=stacks, staves=[NS(right=right or x)]))

    assert A.recounts([plan(4, []), plan(5, [4]), plan(3, [])], [(0, 2, 1)]) == {1: 4}
    assert A.recounts([plan(5, [4]), plan(5, [4])], [(0, 1, 1)]) == {}       # two could: leave it
    # both readers took the key signature at the line end for a bar
    assert A.recounts([plan(4, []), plan(5, [], [400, 380, 410, 390, 90])], [(0, 1, 1)]) == {1: 4}
    assert A.recounts([plan(5, [], [400, 380, 410, 390, 90])], [(0, 0, 2)]) == {}
    # a missed barline: inside (Anastasia 8) or before the line's end (19); no room for one more: another cause (28)
    assert A.recounts([plan(4, []), plan(3, [4], [600, 400, 900]), plan(4, [4])], [(0, 2, -1)]) == {1: 4}
    assert A.recounts([plan(3, [4], [600, 400, 450], right=1900)], [(0, 0, -1)]) == {0: 4}
    assert A.recounts([plan(3, [4], [600, 500, 450])], [(0, 0, -1)]) == {}


def test_bar_number_belongs_to_the_nearest_barline():
    plan = NS(n=3, xs=[(100, 500), (500, 900), (900, 1300)])

    def at(x, right):
        return A._number_bar(plan, NS(line=NS(x=x, right=right, h=20), staff=NS(interline=20)))

    assert at(105, 125) == 0
    assert at(455, 490) == 1            # ends left of its barline
    assert at(890, 920) == 2
    assert at(650, 700) == 1            # far from every barline: the bar it stands in


def test_tilted_page_keeps_the_book(tmp_path):
    """The retry of a page Audiveris crashes on: same file name and pages, only that page drawn as an image."""
    import pymupdf

    from omrbench.engines.audiveris import _tilted
    pdf = tmp_path / "book.pdf"
    with pymupdf.open() as doc:
        for t in ("one", "two"):
            doc.new_page(width=300, height=400).insert_text((50, 50), t)
        doc.save(pdf)
    out = _tilted(pdf, 2, -0.15, dpi=72)
    assert out.name == pdf.name and out != pdf
    with pymupdf.open(out) as doc:
        assert [p.get_text().strip() for p in doc] == ["one", ""] and doc[1].get_images() and doc[1].rect.width == 300


def test_only_the_empty_bars_that_explain_a_surplus_go():
    note, rest = NS(rest_only=False), NS(rest_only=True)
    assert A._without_surplus([note, rest, note, note], 3) == [note] * 3
    both = [note, rest, rest, note]
    assert A._without_surplus(both, 3) is both                    # which of the two: unknown
    assert A._without_surplus([rest, note], 2) == [rest, note] and A._without_surplus(None, 2) is None
