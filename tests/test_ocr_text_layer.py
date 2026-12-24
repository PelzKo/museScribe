"""Vector pages: bar numbers come from the PDF text layer (no Tesseract), only inside the staff strips."""
import pymupdf as fitz

from omrbench.pipeline import ocr
from omrbench.pipeline.layout import Page, Staff, System


def test_vector_page_bar_number_from_text_layer(tmp_path):
    doc = fitz.open()
    page = doc.new_page(width=600, height=800)
    for i in range(60):   # enough drawn paths to classify as vector (with real text)
        page.draw_line((50, 100 + i * 8), (550, 100 + i * 8))
    page.insert_text((60, 295), "12", fontsize=12)       # just above the staff: a bar number
    page.insert_text((60, 700), "34", fontsize=12)       # far from any staff: ignored
    pdf = tmp_path / "v.pdf"
    doc.save(pdf)

    # Audiveris page at twice the PDF scale; staff at PDF y 300..340
    lp = Page(number=1, width=1200, height=1600,
              systems=[System(page=1, id=1, staves=[Staff(1, 0, 600, 680, 100, 1100)], stacks=[])])
    words = ocr.read_pages([lp], [], None, tmp_path / "ocr", pdf=pdf)
    assert [w["text"] for w in words[0]] == ["12"]
    assert ocr.supplement(lp, words[0]) == 1
    assert lp.texts[-1].value == "12" and lp.texts[-1].kind == "number"


def test_cut_mark_joined_with_a_dynamic():
    from omrbench.pipeline import text as T
    from omrbench.pipeline.layout import Text
    # "[to] 194 mf" read as one line below the staff (Anastasia 4 drums p. 6): the cut mark still counts
    staves = [Staff(1, 0, 600, 680, 100, 1100), Staff(2, 0, 900, 980, 100, 1100)]
    page = Page(number=1, width=1200, height=1600,
                systems=[System(page=1, id=1, staves=staves[:1], stacks=[]),
                         System(page=1, id=2, staves=staves[1:], stacks=[])])
    page.texts = [Text(1, 1, 111, 720, 32, 30, "to]", "word", "", 7), Text(1, 1, 157, 721, 49, 23, "194", "number", "", 7),
                  Text(1, 1, 215, 700, 66, 49, "mf", "syllable", "", 7)]
    pt = T.classify(page)
    assert [j for _, j in pt.jumps] == [(194, "")]


def test_playing_word_only_tesseract_read_is_kept():
    from omrbench.pipeline.layout import Text
    page = Page(number=1, width=1200, height=1600,
                systems=[System(page=1, id=1, staves=[Staff(1, 0, 600, 680, 100, 1100)], stacks=[])])
    page.texts = [Text(1, 1, 195, 560, 70, 30, "ano", "word", "", 7),       # Audiveris garbled the first arco
                  Text(1, 1, 495, 560, 70, 30, "arco", "word", "", 7)]
    def word(text, x, conf=80):
        return {"text": text, "x": x, "y": 560, "w": 70, "h": 24, "conf": conf}
    words = [word("arco", 200), word("arco", 500), word("plzz.", 700), word("open", 900, conf=30), word("solo", 1000)]
    assert ocr.supplement(page, words) == 2
    assert [t.value for t in page.texts[2:]] == ["arco", "plzz"]
