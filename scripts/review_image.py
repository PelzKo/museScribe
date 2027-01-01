"""Page images for scripts/review_song.py: only the staves of one book, with our bar numbers in red above them.

A full page spends the reader's image tokens on margins, on the systems of the song before and on other players'
staves, and the reader has to count bars to say which one it means. Here every system is cut out, from the first to
the last staff that counts, and gets a white band with the transcription's bar numbers at the bar starts. The cut
between two systems runs around the marks (scans are tilted, a straight one would clip them), so hairpins, dynamics and
slurs stay whole and each is in one picture.
"""
from dataclasses import dataclass

import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFont

DPI = 225
MAX_HEIGHT = 2200           # of one image; both readers scale larger ones down
MAX_AREA = 7.5e6            # pixels of one call, what two full pages at 200 dpi have
PAD = 2.6                   # staff heights kept above and below a system when nothing else is near
FREE = 0.3                  # staff heights next to a staff the cut keeps out of
STEP = 4                    # columns the cut takes at a time; it moves up or down 3 rows at most in one step
BAND = 30                   # height of the band with the bar numbers


@dataclass
class System:
    page: int               # PDF page, from 1
    bars: list              # [(bar number, left x, right x)], x as fractions of the page width
    staves: list            # [(top, bottom)] of the staves that count, as fractions of the page height
    full: tuple             # (top, bottom) of the whole printed system
    end: float = 1.0        # top of the next staff below them in the same system (the piano), else 1


def systems(index, pages, sung_only=False):
    """The systems of a book from the pipeline's bars.json. sung_only: without the piano staves; systems that have
    only piano are left out."""
    out = {}
    for b in index:
        staves = b["staves"][:b["sung"]] if sung_only and b.get("sung") is not None else b["staves"]
        if not staves or b["x"] is None:
            continue
        rest = b["staves"][len(staves):]
        sy = out.setdefault((b["sheet"], b["system"]), System(
            pages[b["sheet"] - 1], [], staves, (b["staves"][0][0], b["staves"][-1][1]), rest[0][0] if rest else 1.0))
        sy.bars.append((b["bar"], *b["x"]))
    return list(out.values())


def seam(dark, lo, hi, ideal):
    """The way from left to right through rows lo..hi with the least ink, close to the row `ideal`: a row per column."""
    lo = min(max(0, int(lo)), len(dark) - 1)
    hi = max(lo + 1, min(len(dark), int(hi)))
    ideal = min(max(lo, int(ideal)), hi - 1)
    if not dark[max(0, ideal - 1):ideal + 2].any():
        return np.full(dark.shape[1], ideal)
    part = np.pad(dark[lo:hi], ((1, 1), (0, -dark.shape[1] % STEP))).astype(np.uint8)
    ink = part.reshape(len(part), -1, STEP).sum(2, dtype=np.int32)
    ink = ink[:-2] + ink[1:-1] + ink[2:]            # three rows, so that no step jumps over a thin line
    rows = np.arange(hi - lo)
    cost = (ink + 0.0002 * np.abs(rows + lo - ideal)[:, None]).astype(np.float32)
    moves, came = np.arange(-3, 4), np.zeros(ink.shape, int)
    reach, stay = rows[:, None] + 3 + moves, (0.001 * np.abs(moves)).astype(np.float32)
    total = cost[:, 0]
    for c in range(1, ink.shape[1]):
        before = np.pad(total, 3, constant_values=np.inf)[reach] + stay
        best = before.argmin(1)
        came[:, c] = rows + moves[best]
        total = before[rows, best] + cost[:, c]
    way = [int(total.argmin())]
    for c in range(ink.shape[1] - 1, 0, -1):
        way.append(came[way[-1], c])
    return np.repeat(way[::-1], STEP)[:dark.shape[1]] + lo


def printed_staves(ink, width, height):
    """[(first row, last row)] of the printed staves: groups of dark rows about a staff high (scans are tilted, so a
    line covers only part of a row). A long hairpin has as many dark rows, but close together."""
    rows, groups = np.flatnonzero(ink > 0.2 * width), []
    for r in rows:
        if groups and r - groups[-1][-1] < 0.4 * height:
            groups[-1].append(r)
        else:
            groups.append([r])
    return [(g[0], g[-1]) for g in groups if len(g) >= 5 and g[-1] - g[0] > 0.65 * height]


def cuts(dark, found, height):
    """[(upper, lower cut)] of the systems of a page, each a row per column; dark: the page's dark pixels, found:
    [System], height: of a staff in rows. Staves the index does not have (another player's, cues) are neighbours, too."""
    h, width = dark.shape
    printed, out = printed_staves(dark.sum(1), width, height), []

    def cut(edge, limit, way):
        """Around the marks about PAD staves from the edge (way 1 = down), or half way to a neighbour so near that the
        strip between two such cuts would be small: a mark in it would be in no picture."""
        room = (limit - edge) * way
        ideal, free = PAD * height if room >= 3 * PAD * height else room / 2, min(FREE * height, room / 3)
        ends = sorted((edge + way * free, edge + way * min(room - free, ideal + 4 * height)))
        return seam(dark, *ends, edge + way * ideal)

    for i, s in enumerate(found):
        top, bottom = s.staves[0][0] * h, s.staves[-1][1] * h
        above = found[i - 1].full[1] * h if i else 0
        below = min(s.end, found[i + 1].full[0] if i + 1 < len(found) else 1) * h
        above = max([above, *(z for _, z in printed if z < top - 0.2 * height)])
        below = min([below, *(a for a, _ in printed if a > bottom + 0.2 * height)])
        out.append((np.minimum(cut(top, above, -1), int(top)), np.maximum(cut(bottom, below, 1), int(bottom) + 1)))
    return out


def band(width, bars, left, page_width):
    """The white strip with the bar numbers; a multi-bar rest (bars with the same x) shows its range."""
    img = Image.new("RGB", (width, BAND), "white")
    draw, font = ImageDraw.Draw(img), ImageFont.load_default(size=24)
    groups = {}
    for n, x0, _ in bars:
        groups.setdefault(x0, []).append(n)
    for x0, ns in groups.items():
        x = max(0, x0 * page_width - left)
        draw.line([(x, 0), (x, BAND)], fill=(220, 0, 0), width=2)
        draw.text((x + 5, 0), f"{ns[0]}" if len(ns) == 1 else f"{ns[0]}-{ns[-1]}", fill=(220, 0, 0), font=font)
    return img


def slices(pdf, found):
    """[(System, image)] in playing order."""
    out = []
    with pymupdf.open(pdf) as doc:
        for page in dict.fromkeys(s.page for s in found):
            mine = [s for s in found if s.page == page]
            pix = doc[page - 1].get_pixmap(dpi=DPI, colorspace=pymupdf.csGRAY)
            gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
            h, w = gray.shape
            left = int(max(0, min(s.bars[0][1] for s in mine) - 0.05) * w)      # labels stand left of the staff
            right = int(min(1, max(s.bars[-1][2] for s in mine) + 0.015) * w)
            gray = gray[:, left:right]
            staff = np.median([(b - a) * h for s in mine for a, b in s.staves])
            for s, (upper, lower) in zip(mine, cuts(gray < 128, mine, staff)):
                a, z = upper.min(), lower.max()
                rows = np.arange(a, z)[:, None]
                own = np.where((rows >= upper) & (rows < lower), gray[a:z], 255)
                img = Image.new("RGB", (right - left, z - a + BAND), "white")
                img.paste(band(right - left, s.bars, left, w), (0, 0))
                img.paste(Image.fromarray(own.astype(np.uint8)), (0, BAND))
                out.append((s, img))
    return out


def sheets(cut):
    """The slices of one call stacked into images of at most MAX_HEIGHT rows."""
    out = []
    for _, img in cut:
        if not out or sum(i.height for i in out[-1]) + img.height > MAX_HEIGHT:
            out.append([])
        out[-1].append(img)
    done = []
    for stack in out:
        sheet, y = Image.new("RGB", (max(i.width for i in stack), sum(i.height for i in stack)), "white"), 0
        for img in stack:
            sheet.paste(img, (0, y))
            y += img.height
        done.append(sheet)
    return done


def calls(cut, max_area=None):
    """The slices split into calls of at most max_area pixels, as equal as whole systems allow."""
    max_area = max_area or MAX_AREA
    area = [i.width * i.height for _, i in cut]
    n = max(1, int(np.ceil(sum(area) / max_area)))
    out, total = [[] for _ in range(n)], 0
    for c, a in zip(cut, area):
        out[min(n - 1, int((total + a / 2) * n / sum(area)))].append(c)
        total += a
    return [c for c in out if c]
