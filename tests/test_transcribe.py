

def test_input_key_ignores_the_pdf_kind(tmp_path):
    from omrbench.transcribe import Job, input_key
    pdf = tmp_path / "Horn.pdf"
    pdf.write_bytes(b"%PDF")
    key = [input_key(Job("1", "Horn", pdf, m, "x"), "pipeline", {})
           for m in ({"type": "part"}, {"type": "part", "pdf": "scan"}, {"type": "drums"})]
    assert key[0] == key[1] != key[2]


def test_score_name_is_number_and_title():
    from omrbench.project import Song
    names = [Song(i, t, None, []).score_name for i, t in [
        ("4A", 'Underscore after "A rumor in St. Petersburg"'), ("12", "We'll Go From There"), ("12A", "Jump!"),
        ("19A", 'Reprises: "The Countess..." and "Land of Yesterday"'), ("7A", 'Scene & Transition After "The Neva Flows"')]]
    assert names == ["04a_Underscore_after_A_rumor_in_St_Petersburg", "12_Well_Go_From_There", "12a_Jump",
                     "19a_Reprises_The_Countess_and_Land_of_Yesterday", "07a_Scene_Transition_After_The_Neva_Flows"]


def test_publishing_overwrites_our_copy_and_keeps_a_hand_corrected_one(tmp_path):
    from omrbench.transcribe import publishing
    song, scores = tmp_path / "28", tmp_path / "all_musescore"
    song.mkdir()

    def run(text):
        with publishing(song, "28_Bows"):
            (song / "combined.mscz").write_text(text)
    run("one")
    run("two")
    assert [f.name for f in scores.iterdir()] == ["28_Bows.mscz"] and (scores / "28_Bows.mscz").read_text() == "two"
    (scores / "28_Bows.mscz").write_text("two, corrected by hand")
    run("three")
    assert (scores / "28_Bows.mscz").read_text() == "three"
    assert sorted(f.read_text() for f in scores.iterdir()) == ["three", "two, corrected by hand"]
    with publishing(song, "28_Bows"):       # MuseScore failed: nothing new to copy
        pass
    assert (scores / "28_Bows.mscz").read_text() == "three" and len(list(scores.iterdir())) == 2


def test_combined_score_counts_only_bars_with_a_plain_number(tmp_path):
    from lxml import etree
    from omrbench.transcribe import combine
    f = tmp_path / "Oboe.musicxml"
    bars = "".join(f"<measure number='{i}'><note><rest measure='yes'/><duration>4</duration></note></measure>" for i in range(1, 5))
    f.write_text("<score-partwise><part-list><score-part id='P1'><part-name>Oboe</part-name></score-part></part-list>"
                 f"<part id='P1'>{bars}</part></score-partwise>")
    root = etree.parse(str(combine([("Oboe", f)], tmp_path / "c.musicxml", {"letters": "2A"}))).getroot()
    assert [(m.get("number"), m.get("implicit")) for m in root.iter("measure")] == [("1", None), ("2", None), ("2A", "yes"), ("3", None)]
