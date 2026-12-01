import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import review_batch as B  # noqa: E402


def test_cost_batch_price_and_long_context():
    u = {"input_tokens": 1_000_000, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    assert abs(B.cost("claude-haiku-5-5", u) - 0.25) < 1e-9          # > 100K prompt: 0.50 list, half in batch
    small = {**u, "input_tokens": 10_000, "output_tokens": 1_000_000}
    assert abs(B.cost("claude-haiku-5-5", small) - (0.0005 + 0.25)) < 1e-9


def test_run_tool_bash_and_errors():
    out, err = B.run_tool("bash", {"command": "echo hi; exit 3"})
    assert "hi" in out[0]["text"] and "[exit 3]" in out[0]["text"] and err
    out, err = B.run_tool("view_image", {"path": "missing.png"})
    assert err and out[0]["type"] == "text"
