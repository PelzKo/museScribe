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
    # a vocal score prints its numbers above the bar: "35A" and the cut arrow go with the nearer system below it
    page.texts = [Text(1, 1, 105, 830, 40, 20, "35A", "word", "", 7)]
    assert [(p.system.id, v) for p, v in T.classify(page).lettered] == [(1, (35, "A"))]
    assert [(p.system.id, v) for p, v in T.classify(page, vocal=True).lettered] == [(2, (35, "A"))]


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


def test_words_of_a_vector_page_are_the_pdfs(tmp_path):
    from omrbench.pipeline.layout import Text
    doc = fitz.open()
    p = doc.new_page(width=600, height=800)
    for x, y, t, font in ((60, 290, "Then ON to m.127", "tiro"), (300, 290, "STR. ENS.", "tibo"), (420, 290, "to FLUTE", "tiro"),
                          (60, 60, "Song title", "tiro"), (500, 290, "F#m7", "tiro")):
        p.insert_text((x, y), t, fontsize=10 if y > 100 else 16, fontname=font)
    page = Page(number=1, width=600, height=800,
                systems=[System(page=1, id=1, staves=[Staff(1, 0, 300, 340, 50, 550)], stacks=[])])
    box = [w[:5] for w in p.get_text("words")]
    at = {t: (x, r - x) for x, _, r, _, t in box}
    page.texts = [Text(1, 1, at[t][0], 283, at[t][1], 7, v, "word", "Direction") for t, v in (
        ("Then", "Then"), ("ON", "ON"), ("to", "to"), ("m.127", "111.127"), ("STR.", "STR."))]
    x, w = at["ENS."]
    page.texts += [Text(1, 1, x, 283, w * .6, 7, "EN", "word"), Text(1, 1, x + w * .7, 283, w * .3, 7, "S.", "word")]
    page.texts[2].x = next(b[0] for b in box if b[4] == "to")       # the first "to"
    ocr.exact_words(page, p)
    assert sorted(t.value for t in page.texts) == sorted(["Then", "ON", "to", "m.127", "STR.", "ENS.", "to", "FLUTE"])


def test_a_rest_count_under_a_tempo_mark_stays_out_of_it():
    from omrbench.pipeline import text as T
    from omrbench.pipeline.layout import Text
    page = Page(number=1, width=1200, height=1600, systems=[])
    page.texts = [Text(1, 1, 947, 611, 11, 35, "(", "word"), Text(1, 1, 1000, 620, 21, 20, "=", "word"),
                  Text(1, 1, 1036, 614, 71, 31, "130)", "word"), Text(1, 1, 1035, 630, 32, 40, "8", "number", "", 0, "ocr")]
    assert sorted(ln.text for ln in T.lines(page)) == ["( = 130)", "8"]
