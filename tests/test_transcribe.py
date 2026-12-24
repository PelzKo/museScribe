

def test_input_key_ignores_the_pdf_kind(tmp_path):
    from omrbench.transcribe import Job, input_key
    pdf = tmp_path / "Horn.pdf"
    pdf.write_bytes(b"%PDF")
    key = [input_key(Job("1", "Horn", pdf, m, "x"), "pipeline", {})
           for m in ({"type": "part"}, {"type": "part", "pdf": "scan"}, {"type": "drums"})]
    assert key[0] == key[1] != key[2]
