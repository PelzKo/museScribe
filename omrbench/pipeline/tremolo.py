"""Tremolo strokes of scanned pages, which neither reader reports: three slanted ink runs across a stem.

The stems and the binary image come from the `.omr`; a hit goes onto homr's note nearest in image x. Only three
strokes count (one or two are too close to beams and flags), and a tremolo that was read is never changed.
"""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np
from lxml import etree
from PIL import Image

from . import bars as B

SLOPES = (0.25, 0.35, 0.45)     # rise per run of a printed stroke


def strokes(ink: np.ndarray, sx: int, y0: int, y1: int, il: float) -> int:
    """Most evenly spaced slanted strokes across the stem at x = sx between y0 and y1 (ink: True = black)."""
    h = ink.shape[0]
    half = int(0.45 * il)
    near = np.arange(-half, half + 1)                       # a stroke covers this width ...
    far = np.array([-int(1.3 * il), int(1.3 * il)])         # ... but not this far out, as a beam or staff line does
    rows = np.arange(y0 + int(0.2 * il), y1 - int(0.2 * il))
    best = 0
    for slope in SLOPES if len(rows) else ():
        def at(dx):
            y = np.clip(rows[:, None] - np.round(slope * dx).astype(int)[None, :], 0, h - 1)
            return ink[y, sx + dx[None, :]]
        on = (at(near).mean(1) > 0.92) & ~at(far).all(1)
        edges = np.flatnonzero(np.diff(np.concatenate(([0], on.astype(int), [0]))))
        tops = [a for a, b in zip(edges[::2], edges[1::2]) if 0.15 * il <= b - a <= 0.75 * il]
        n = 1 if tops else 0
        best = max(best, n)
        for a, b in zip(tops, tops[1:]):
            n = n + 1 if 0.45 * il <= b - a <= 1.2 * il else 1
            best = max(best, n)
    return best


def read(omr: Path) -> dict[int, list[tuple[int, float]]]:
    """Page number (as layout.load counts them) -> (stem x, stem centre y) of every stem with three strokes."""
    out: dict[int, list] = {}
    page = 0
    for book in sorted(omr.rglob("*.omr")):
        with zipfile.ZipFile(book) as z:
            sheets = sorted(int(m[1]) for n in z.namelist() if (m := re.fullmatch(r"sheet#(\d+)/sheet#\1\.xml", n)))
            for k in sheets:
                page += 1
                root = ET.fromstring(z.read(f"sheet#{k}/sheet#{k}.xml"))
                line = root.find(".//interline")
                if line is None or f"sheet#{k}/BINARY.png" not in z.namelist():
                    continue
                il = float(line.get("main"))
                ink = np.asarray(Image.open(io.BytesIO(z.read(f"sheet#{k}/BINARY.png"))).convert("L")) < 128
                for b in root.iterfind(".//stem/bounds"):
                    x, y, w, h = (int(b.get(a)) for a in "xywh")
                    sx = x + w // 2
                    if h >= 2 * il and 2 * il <= sx < ink.shape[1] - 2 * il and strokes(ink, sx, y, y + h, il) >= 3:
                        out.setdefault(page, []).append((sx, y + h / 2))
    return out


def place(plans, found: dict[int, list[tuple[int, float]]], stats) -> int:
    """Write the found tremolos onto the chosen bars. Returns the number added."""
    from .assemble import _imgpos_x
    added = 0
    for p in plans:
        if not p.n or not p.chosen or p.system.skip:
            continue
        for gi, g in p.chosen.items():
            group = p.system.groups()[gi]
            il = group[0].interline
            left = max(0, int(min(s.left for s in group) - 3 * il))      # the crop homr read starts here
            for (l, r), bar in zip(p.xs, g):
                for sx, cy in found.get(p.system.page, ()):
                    staff = next((k for k, s in enumerate(group, 1) if s.top - 4 * il <= cy <= s.bottom + 4 * il), None)
                    if staff is None or not l <= sx < r:
                        continue
                    near = [(abs(left + x - sx), n) for _, n in B.onsets(bar)
                            if n.tag == "note" and n.find("rest") is None and n.find("grace") is None
                            and int(n.findtext("staff", "1") or 1) == staff and (x := _imgpos_x(n)) is not None]
                    dist, note = min(near, key=lambda t: t[0], default=(il * 9, None))
                    if dist > 1.5 * il or note.find("notations/ornaments/tremolo") is not None:
                        continue
                    nt = note.find("notations")
                    nt = etree.SubElement(note, "notations") if nt is None else nt
                    orn = nt.find("ornaments")
                    orn = etree.SubElement(nt, "ornaments") if orn is None else orn
                    etree.SubElement(orn, "tremolo", type="single").text = "3"
                    added += 1
    stats.tremolos = added
    return added
