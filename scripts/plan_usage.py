"""How much of the ChatGPT and Claude plans is used, in percent of the 5-hour window and of the week. Costs no tokens.

python scripts/plan_usage.py

Both plans report whole percents only, and every other session on the same account counts too.
"""
import json
import re
import subprocess
import tempfile
import threading
import time


def codex():
    """{"five_hour": %, "week": %, "resets": epoch of the 5-hour window} from the Codex app server; {} if it fails."""
    p = None
    try:
        p = subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True)
        timer = threading.Timer(30, p.kill)
        timer.start()

        def send(o):
            p.stdin.write(json.dumps(o) + "\n")
            p.stdin.flush()
        send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "review", "version": "1"}}})
        for line in p.stdout:
            d = json.loads(line)
            if d.get("id") == 1:
                send({"method": "initialized"})
                send({"id": 2, "method": "account/rateLimits/read"})
            elif d.get("id") == 2:
                r = d["result"]["rateLimits"]
                return {"five_hour": r["primary"]["usedPercent"], "week": r["secondary"]["usedPercent"],
                        "resets": r["primary"]["resetsAt"]}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    finally:
        if p:
            timer.cancel()
            p.kill()
            p.wait()
    return {}


def parse_claude(text):
    five = re.search(r"Current session: (\d+)% used", text)
    week = re.search(r"Current week \(all models\): (\d+)% used", text)
    return {"five_hour": int(five[1]), "week": int(week[1])} if five and week else {}


def claude():
    """{"five_hour": %, "week": %} from Claude Code's /usage; {} if it fails."""
    try:
        r = subprocess.run(["claude", "-p", "/usage", "--safe-mode", "--no-session-persistence"], text=True,
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60, cwd=tempfile.gettempdir())
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return parse_claude(r.stdout)


def both():
    return {"codex": codex(), "claude": claude(), "time": time.time()}


if __name__ == "__main__":
    for name, u in (("ChatGPT (Codex)", codex()), ("Claude", claude())):
        print(f"{name}: " + (f"5-hour window {u['five_hour']} %, week {u['week']} %" if u else "not readable"))
