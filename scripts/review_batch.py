"""Haiku review agents on the Message Batches API (half price, slower): one batch per agent turn, tools run here.

python scripts/review_batch.py <jobs.json> <out dir> [--model claude-haiku-5-5] [--effort medium] [--thinking on|off]
       [--max-turns 80] [--poll 30] [--workers 8]

jobs.json (ids: letters, digits, _ -): [{"id": "vl2-a", "prompt": "Follow ...", "after": "<id>"(optional)}, ...]. A job with "after" starts when
that job is done (same staves split by pages run one after the other). Every round, the next turn of all running jobs
goes out as ONE batch; the script waits for it, runs the tool calls (bash in ~/museScribe with the omrbench env,
view_image) in parallel and sends the next round. A job ends when the model stops calling tools.
Key: $CLAUDEAPI (else read from ~/.bashrc). Never uses ANTHROPIC_API_KEY, so Claude Code's own login is untouched.

Output in <out dir>: <id>.json (conversation + usage, resumable: rerun the same command after a stop),
<id>.txt (final reply), pending.json (batch in flight), usage.json (tokens, $ at batch prices, wall time per job).
"""
import argparse
import base64
import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anthropic

REPO = Path(__file__).resolve().parent.parent
ENV = os.path.expanduser("~/.local/share/omrbench/env.sh")
OUT_LIMIT = 20000          # chars of tool output sent back (head + tail)
# $ per million tokens, batch price (= half of list); Haiku 5.5 list: in 0.10 / out 0.50, 0.50 / 2.50 above 100K
# prompt tokens; cache read 0.1x input, 1h cache write 2x input.
PRICE = {"claude-haiku-5-5": (0.10, 0.50, 0.50, 2.50)}
SYSTEM = """You are a review agent working in ~/museScribe on Linux through two tools:
- bash: runs a shell command in ~/museScribe (the omrbench venv is already active; `python` works). Output is cut
  to the first and last 10 000 characters.
- view_image: shows you a PNG / JPG file (render page crops with scripts/review_tool.py render first).
Each of your turns costs minutes of waiting, so do as much as possible per turn: chain related shell commands in one
bash call, and call several tools at once when they do not depend on each other. Do not ask questions: nobody
answers until your final reply. When your work is done, reply with your report and call no tool."""
TOOLS = [
    {"name": "bash", "description": "Run a bash command in ~/museScribe and return stdout+stderr and the exit code.",
     "input_schema": {"type": "object", "properties": {"command": {"type": "string"}},
                      "required": ["command"], "additionalProperties": False}},
    {"name": "view_image", "description": "Look at an image file (path relative to ~/museScribe or absolute).",
     "input_schema": {"type": "object", "properties": {"path": {"type": "string"}},
                      "required": ["path"], "additionalProperties": False}},
]


def api_key():
    if os.environ.get("CLAUDEAPI"):
        return os.environ["CLAUDEAPI"]
    m = re.search(r"^export CLAUDEAPI=['\"]?([^'\"\n]+)", Path("~/.bashrc").expanduser().read_text(), re.M)
    if not m:
        raise SystemExit("CLAUDEAPI not set and not in ~/.bashrc")
    return m.group(1)


def run_tool(name, inp):
    """Tool result content (list of blocks) and is_error."""
    try:
        if name == "bash":
            r = subprocess.run(["bash", "-c", f"source {ENV} >/dev/null 2>&1; {inp['command']}"], cwd=REPO,
                               capture_output=True, text=True, timeout=1800)
            out = (r.stdout + r.stderr) or "(no output)"
            if len(out) > OUT_LIMIT:
                out = out[:OUT_LIMIT // 2] + f"\n[... {len(out) - OUT_LIMIT} chars cut ...]\n" + out[-OUT_LIMIT // 2:]
            return [{"type": "text", "text": f"{out}\n[exit {r.returncode}]"}], r.returncode != 0
        if name == "view_image":
            p = Path(inp["path"])
            p = p if p.is_absolute() else REPO / p
            kind = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg"}[p.suffix.lower()]
            data = base64.standard_b64encode(p.read_bytes()).decode()
            return [{"type": "image", "source": {"type": "base64", "media_type": f"image/{kind}", "data": data}}], False
        return [{"type": "text", "text": f"unknown tool {name}"}], True
    except Exception as e:  # a broken tool call goes back to the model, it never stops the loop
        return [{"type": "text", "text": f"{type(e).__name__}: {e}"}], True


def cost(model, u):
    """$ of one response at batch prices (half of list)."""
    pin, pout, lin, lout = PRICE.get(model, PRICE["claude-haiku-5-5"])
    prompt = u["input_tokens"] + u["cache_read_input_tokens"] + u["cache_creation_input_tokens"]
    if prompt > 100_000:
        pin, pout = lin, lout
    return 0.5 * (u["input_tokens"] * pin + u["cache_read_input_tokens"] * pin * 0.1
                  + u["cache_creation_input_tokens"] * pin * 2 + u["output_tokens"] * pout) / 1e6


def params(job, a):
    p = {"model": a.model, "max_tokens": 16000, "system": SYSTEM, "tools": TOOLS, "messages": job["messages"],
         "output_config": {"effort": a.effort}, "cache_control": {"type": "ephemeral", "ttl": "1h"}}
    if a.thinking == "off":
        p["thinking"] = {"type": "disabled"}
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("jobs")
    ap.add_argument("out")
    ap.add_argument("--model", default="claude-haiku-5-5")
    ap.add_argument("--effort", default="medium")
    ap.add_argument("--thinking", choices=["on", "off"], default="on")
    ap.add_argument("--max-turns", type=int, default=80)
    ap.add_argument("--poll", type=int, default=30)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    client = anthropic.Anthropic(api_key=api_key(), max_retries=5)
    jobs = {}
    for spec in json.loads(Path(a.jobs).read_text()):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", spec["id"]):
            raise SystemExit(f"job id {spec['id']!r}: only letters, digits, _ and - (max 64), the Batches API rule")
        f = out / f"{spec['id']}.json"
        jobs[spec["id"]] = json.loads(f.read_text()) if f.exists() else {
            **spec, "messages": [{"role": "user", "content": spec["prompt"]}], "done": False, "turns": 0,
            "errors": 0, "usage": {k: 0 for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                                  "cache_creation_input_tokens")}, "cost": 0.0,
            "start": None, "end": None}
    save = lambda j: (out / f"{j['id']}.json").write_text(json.dumps(j))
    t0 = time.time()
    while True:
        ready = [j for j in jobs.values() if not j["done"] and (not j.get("after") or jobs[j["after"]]["done"])]
        if not ready:
            break
        pend = out / "pending.json"
        if pend.exists():                       # resume a batch that was in flight at a stop
            bid, ids = json.loads(pend.read_text())
            for i in ids:
                jobs[i]["start"] = jobs[i]["start"] or time.time()
        else:
            for j in ready:
                j["start"] = j["start"] or time.time()
            reqs = [{"custom_id": j["id"], "params": params(j, a)} for j in ready]
            bid, ids = client.messages.batches.create(requests=reqs).id, [j["id"] for j in ready]
            pend.write_text(json.dumps([bid, ids]))
        print(f"[{time.time() - t0:7.0f}s] batch {bid}: {len(ids)} jobs", flush=True)
        while client.messages.batches.retrieve(bid).processing_status != "ended":
            time.sleep(a.poll)
        calls = []                              # (job, tool_use block)
        for r in client.messages.batches.results(bid):
            j = jobs[r.custom_id]
            if r.result.type != "succeeded":
                j["errors"] += 1
                print(f"  {j['id']}: {r.result.type} ({j['errors']})", flush=True)
                if j["errors"] >= 3:
                    j["done"], j["end"] = True, time.time()
                    (out / f"{j['id']}.txt").write_text(f"FAILED: batch result {r.result.type}\n")
                continue
            m = r.result.message
            u = m.usage.model_dump()
            for k in j["usage"]:
                j["usage"][k] += u.get(k) or 0
            j["cost"] += cost(a.model, {k: u.get(k) or 0 for k in j["usage"]})
            j["turns"] += 1
            content = [b.model_dump(mode="json", exclude_none=True) for b in m.content]
            j["messages"].append({"role": "assistant", "content": content})
            uses = [b for b in content if b["type"] == "tool_use"]
            if m.stop_reason == "tool_use" and uses and j["turns"] < a.max_turns:
                calls += [(j, b) for b in uses]
            else:
                if uses and not j.get("max_turns_hit"):  # turn limit: answer the calls, then ask for the report
                    j["messages"].append({"role": "user", "content": [
                        {"type": "tool_result", "tool_use_id": b["id"], "content": "turn limit reached"}
                        for b in uses] + [{"type": "text", "text": "Turn limit reached: reply with your report now."}]})
                    j["max_turns_hit"] = True
                    continue
                j["done"], j["end"] = True, time.time()
                (out / f"{j['id']}.txt").write_text("".join(b.get("text", "") for b in content
                                                            if b["type"] == "text") + "\n")
                print(f"  {j['id']}: done after {j['turns']} turns, ${j['cost']:.3f}", flush=True)
        with ThreadPoolExecutor(a.workers) as ex:
            res = list(ex.map(lambda c: run_tool(c[1]["name"], c[1]["input"]), calls))
        replies = {}
        for (j, b), (content, err) in zip(calls, res):
            replies.setdefault(j["id"], []).append({"type": "tool_result", "tool_use_id": b["id"],
                                                    "content": content, "is_error": err})
        for jid, blocks in replies.items():
            jobs[jid]["messages"].append({"role": "user", "content": blocks})
        for j in jobs.values():
            save(j)
        pend.unlink()
    tot = {k: sum(j["usage"][k] for j in jobs.values()) for k in next(iter(jobs.values()))["usage"]}
    summary = {"model": a.model, "effort": a.effort, "thinking": a.thinking, "wall_s": round(time.time() - t0),
               "cost": round(sum(j["cost"] for j in jobs.values()), 4), "usage": tot,
               "jobs": {j["id"]: {"turns": j["turns"], "cost": round(j["cost"], 4), "errors": j["errors"],
                                  "wall_s": round((j["end"] or 0) - (j["start"] or 0))} for j in jobs.values()}}
    (out / "usage.json").write_text(json.dumps(summary, indent=1))
    print(f"all done: {len(jobs)} jobs, ${summary['cost']:.3f}, {summary['wall_s']} s -> {out}/usage.json")


if __name__ == "__main__":
    main()
