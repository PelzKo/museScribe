import sys
from collections import Counter
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import error_classes as X  # noqa: E402


def test_bar_actions_are_the_actions_the_bench_counts():
    ours = Counter({(1, F(0), 60, F(1)): 1, (1, F(1), 62, F(1)): 1}), Counter({("articulations", 1, F(0), "accent"): 1, ("dynamics", 1, F(0), "p"): 1})
    true = Counter({(1, F(0), 61, F(1)): 1, (1, F(1), 62, F(1)): 1, (1, F(2), 64, F(1)): 1}), Counter({("articulations", 1, F(1), "accent"): 1})
    acts = X.bar_actions(ours, true)
    assert len(acts) == X.edits._bar_cost(ours, true) == 4
    assert ("dynamics", ("dynamics", 1, F(0), "p"), None) in acts
    assert ("notes", (1, F(0), 60, F(1)), (1, F(0), 61, F(1))) in acts          # the same place: one change


def test_answers_become_classes():
    got = X.answers("1 2\n2. 1 c\n3 0 mf instead\n4 ? too dark\ncovered | 4")
    assert got == {1: ("2", False, ""), 2: ("1", True, ""), 3: ("0", False, "mf instead"), 4: ("?", False, "too dark")}
    both, only_ours, only_truth = {"ours": 1, "truth": 1}, {"ours": 1, "truth": None}, {"ours": None, "truth": 1}
    assert X.classify(both, "1", False, False) == "truth" and X.classify(both, "1", True, False) == "ours"
    assert X.classify(only_truth, "1", False, False) == "impossible"            # nothing printed: the truth added it
    assert X.classify(only_ours, "1", False, True) == "ours"                    # printed, but a cue
    assert X.classify(both, "0", False, False) == "ours" and X.classify(both, "?", False, False) == "impossible"
    assert X.agreed("truth", "truth") == "truth" and X.agreed("truth", "ours") == X.agreed("impossible", "ours") == "ours"
    assert X.agreed("truth", "impossible") == "impossible" and X.agreed("truth", None) == "truth"
