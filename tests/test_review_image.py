"""scripts/review_image.py: which systems and staves the reader sees, cut without losing marks."""
import sys
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import review_image as I  # noqa: E402


def bars(sheet, system, numbers, staves, sung=None):
    return [{"bar": n, "sheet": sheet, "system": system, "x": [0.1 + 0.2 * i, 0.3 + 0.2 * i], "staves": staves, "sung": sung}
            for i, n in enumerate(numbers)]


def test_singers_only():
    index = bars(1, 1, [1, 2], [[0.1, 0.12], [0.2, 0.22], [0.25, 0.27]], sung=1) + \
        bars(1, 2, [3], [[0.5, 0.52], [0.55, 0.57]], sung=0)
    one, = I.systems(index, [7], sung_only=True)            # the second system is piano only
    assert one.page == 7 and [b[0] for b in one.bars] == [1, 2]
    assert one.staves == [[0.1, 0.12]] and one.full == (0.1, 0.27) and one.end == 0.2
    assert len(I.systems(index, [7])) == 2


def test_slices_share_the_quiet_row_and_lose_no_mark(tmp_path):
    """Two staves close to each other with a hairpin right below the first: it stays with the first."""
    pdf = tmp_path / "book.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=600, height=800)
        for top in (200, 300):
            for i in range(5):
                page.draw_line((60, top + 5 * i), (420, top + 5 * i))
        page.draw_line((100, 250), (200, 246), width=2)
        page.draw_line((100, 250), (200, 254), width=2)
        doc.save(pdf)
    index = bars(1, 1, [1, 2], [[0.25, 0.275]]) + bars(1, 2, [3, 4, 5], [[0.375, 0.4]])
    index[4]["x"] = index[3]["x"]                           # a two-bar rest
    cut = I.slices(pdf, I.systems(index, [1]))
    dark = [sum(p < 128 for p in img.convert("L").crop((0, I.BAND, img.width, img.height)).tobytes()) for _, img in cut]
    assert len(cut) == 2 and dark[0] > dark[1] * 1.05       # staff + hairpin against staff alone
    assert all(img.height < 0.3 * 800 * I.DPI / 72 for _, img in cut)
    assert len(I.calls(cut)) == 1 and len(I.calls(cut, max_area=cut[0][1].width * cut[0][1].height)) == 2
    sheet, = I.sheets(cut)
    assert sheet.height == sum(img.height for _, img in cut)


def test_a_staff_the_index_does_not_have_is_a_neighbour(tmp_path):
    """Another player's staff with a mark below it, right above ours: neither is in the picture."""
    pdf = tmp_path / "book.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=600, height=800)
        for top in (240, 300):
            for i in range(5):
                page.draw_line((60, top + 5 * i), (420, top + 5 * i))
        page.draw_line((100, 268), (200, 268), width=2)
        doc.save(pdf)
    (_, img), = I.slices(pdf, I.systems(bars(1, 1, [1, 2], [[0.375, 0.4]]), [1]))
    dark = sum(p < 128 for p in img.convert("L").crop((0, I.BAND, img.width, img.height)).tobytes())
    assert dark < 18 * img.width                            # five thin lines, not ten and the mark
