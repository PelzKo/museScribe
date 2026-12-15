from omrbench.pipeline import text as T
from omrbench.pipeline.layout import Text


def _line(value, x, w, y=100):
    return T.Line(1, [Text(1, 0, x, y, w, 20, value, "word")])


def test_metronome_number_after_tempo_text_is_no_count():
    # Anastasia 26 Reed 1: 'Piu mosso - Driven, tense "2" J=92' -> lone "92" over a 3-bar rest
    words, num = _line('Piu mosso - Driven, tense "2"', 356, 576), _line("92", 1015, 42)
    assert T._tempo_number(num, "92", [words, num], 20)
    merged = _line('tense "2" J: 92', 858, 697)
    num2 = _line("92", 1514, 41)
    assert T._tempo_number(num2, "92", [merged, num2], 20)


def test_count_next_to_plain_words_stays():
    words, num = _line("to Flute", 300, 120), _line("8", 600, 15)
    assert not T._tempo_number(num, "8", [words, num], 20)
