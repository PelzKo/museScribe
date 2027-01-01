"""Drum legend (drumkit.yaml, derived from the truths by scripts/derive_drumkit.py) applied to drum parts.

Every unpitched note gets the kit instrument of its staff position (MuseScore then plays and shows it as
that drum) and the legend's notehead; a position the kit doesn't use is snapped to a kit position one
staff step away (a misread line / space), else left as read.
"""
from __future__ import annotations

from pathlib import Path

import yaml
from lxml import etree

KIT_FILE = Path(__file__).resolve().parents[2] / "drumkit.yaml"
STEPS = "CDEFGAB"
MIN_POSITIONS = 3          # a drum set, not a one-line percussion part
# the usual drum-set lines; used where the show's truths have not shown them yet (Anastasia 18: floor tom on A4)
STANDARD = {"D4": {"notehead": "x", "instrument": "Pedal Hi-Hat", "midi": 45},
            "A4": {"notehead": "normal", "instrument": "High Floor Tom", "midi": 44},
            "D5": {"notehead": "normal", "instrument": "Low-Mid Tom", "midi": 48},
            "E5": {"notehead": "normal", "instrument": "High Tom", "midi": 51}}


def kit_for(show: str | None, path: Path = KIT_FILE) -> dict | None:
    """The show's largest kit {position: {notehead, instrument, midi}} (None: no drum-set truth yet)."""
    if not show or not path.exists():
        return None
    kits = ((yaml.safe_load(path.read_text()) or {}).get(show) or {}).get("kits") or {}
    best = max(kits.values(), key=lambda k: len(k["positions"]), default=None)
    return best["positions"] if best and len(best["positions"]) >= MIN_POSITIONS else None


def _step(pos: str) -> int:
    return STEPS.index(pos[0]) + 7 * int(pos[1:])


def _at(u: etree._Element) -> str:
    return f"{u.findtext('display-step', 'C')}{u.findtext('display-octave', '4')}"


BASS = 12           # staff steps from a bass-clef reading to the same line in the percussion clef


def _pos(step: int) -> str:
    return f"{STEPS[step % 7]}{step // 7}"


def _insert_after(note: etree._Element, el: etree._Element, after: tuple[str, ...]) -> None:
    last = max((i for i, c in enumerate(note) if c.tag in after), default=-1)
    note.insert(last + 1, el)


def apply(score: etree._Element, kit: dict, skip: set[str] = frozenset()) -> int:
    """Map the unpitched notes of every all-unpitched part through `kit`; returns the notes snapped.
    skip: names of the one-line parts (triangle, tambourine, ...), which play their own sound."""
    near_kit, kit = kit, {**kit, **{p: e for p, e in STANDARD.items() if p not in kit}}
    ids = {pos: f"I{n}" for n, pos in enumerate(kit, start=1)}
    snapped = 0
    for part in score.findall("part"):
        notes = [n for n in part.iter("note") if n.find("rest") is None]
        pitched = [n for n in notes if n.find("unpitched") is None]
        if len(pitched) == len(notes) or any(n.findtext("notehead") != "slash" for n in pitched):
            continue
        for n in pitched:       # a fill slash written with a pitch must not switch the legend off (Ghost 18, 22)
            p = n.find("pitch")
            p.tag = "unpitched"
            p[:] = [e for e in p if e.tag != "alter"]
            for e in p:
                e.tag = f"display-{e.tag}"
        pid = part.get("id")
        sp = score.find(f"part-list/score-part[@id='{pid}']")
        if sp.findtext("part-name") in skip:
            continue
        for pos, e in kit.items():
            si = etree.SubElement(sp, "score-instrument", id=f"{pid}-{ids[pos]}")
            etree.SubElement(si, "instrument-name").text = e["instrument"]
        for pos, e in kit.items():
            mi = etree.SubElement(sp, "midi-instrument", id=f"{pid}-{ids[pos]}")
            etree.SubElement(mi, "midi-channel").text = "10"
            etree.SubElement(mi, "midi-unpitched").text = str(e["midi"])
        for m in part.iter("measure"):
            # a bar read in bass clef (Anastasia 3 Schlagzeug 83-87: C5 -> E3, F4 -> A2): a tenth up when
            # that puts every hit of the bar on the kit
            us = [n.find("unpitched") for n in m.iter("note") if n.find("rest") is None]
            if us and all(_pos(_step(_at(u)) + BASS) in kit and _at(u) not in kit for u in us):
                for u in us:
                    p = _pos(_step(_at(u)) + BASS)
                    u.find("display-step").text, u.find("display-octave").text = p[0], p[1:]
                snapped += len(us)
        for n in notes:
            u = n.find("unpitched")
            pos = _at(u)
            if pos not in kit:
                near = [p for p in near_kit if abs(_step(p) - _step(pos)) == 1]
                if len(near) != 1:
                    continue
                pos = near[0]
                u.find("display-step").text, u.find("display-octave").text = pos[0], pos[1:]
                snapped += 1
            for old in n.findall("instrument") + n.findall("notehead"):
                n.remove(old)
            _insert_after(n, etree.Element("instrument", id=f"{pid}-{ids[pos]}"), ("duration", "tie"))
            if kit[pos]["notehead"] != "normal":
                head = etree.Element("notehead")
                head.text = kit[pos]["notehead"]
                _insert_after(n, head, ("instrument", "voice", "type", "dot", "accidental",
                                        "time-modification", "stem"))
    return snapped
