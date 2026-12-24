import numpy as np
from lxml import etree

from omrbench.pipeline import bars as B
from omrbench.pipeline import tremolo as TR
from omrbench.pipeline.assemble import Stats, SysPlan
from omrbench.pipeline.layout import Stack, Staff, System

IL = 20


def _stem(n, half=12):
    """A stem at x = 100 with n slanted strokes, and a staff line across everything."""
    ink = np.zeros((200, 200), bool)
    ink[20:120, 99:102] = True
    ink[110:112, :] = True
    for k in range(n):
        for dx in range(-half, half + 1):
            y = 50 + 15 * k - round(0.35 * dx)
            ink[y:y + 7, 100 + dx] = True
    return ink


def test_strokes_counts_short_slanted_runs():
    assert [TR.strokes(_stem(n), 100, 20, 120, IL) for n in (0, 2, 3)] == [0, 2, 3]
    assert TR.strokes(_stem(3, half=60), 100, 20, 120, IL) == 0      # as wide as beams


def test_place_adds_and_never_changes():
    sy = System(1, 1, [Staff(1, 0, 20, 100, 100, 1000)], [Stack(1, 100, 1000)])
    def bar(extra=""):
        notes = "".join(f"<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration>{e}"
                        f"<!--imgpos: {x},50--></note>" for x, e in ((100, extra), (400, "")))
        return B.Bar(list(etree.fromstring(f"<measure>{notes}</measure>")), "crop")
    left = 100 - 3 * IL
    one = bar('<notations><ornaments><tremolo type="single">1</tremolo></ornaments></notations>')
    for b, want in ((bar(), ["3"]), (one, ["1"])):
        plan = SysPlan(sy, 0, 1, [(100, 1000)])
        plan.chosen = {0: [b]}
        TR.place([plan], {1: [(left + 105, 60), (left + 250, 60)]}, Stats())      # the second is near no note
        assert [t.text for n in b.notes() for t in n.iter("tremolo")] == want
