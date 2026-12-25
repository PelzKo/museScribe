"""Page images for scripts/review_song.py: only the staves of one book, with our bar numbers in red above them.

A full page spends the reader's image tokens on margins, on the systems of the song before and on other players'
staves, and the reader has to count bars to say which one it means. Here every system is cut out, from the first to
the last staff that counts, and gets a white band with the transcription's bar numbers at the bar starts. The cut
between two systems runs through the row with the least ink, so hairpins and slurs stay whole.
"""
from dataclasses import dataclass

import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFont

DPI = 225
MAX_HEIGHT = 2200           # of one image; both readers scale larger ones down
MAX_AREA = 7.5e6            # pixels of one call, what two full pages at 200 dpi have
PAD = 2.6                   # staff heights kept above and below a system when nothing else is near
NOISE = 8                   # dark pixels of a row that is blank paper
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


def quietest(ink, lo, hi, towards):
    """The row with the least ink in lo..hi; of equal ones the nearest to `towards`."""
    lo = min(max(0, int(lo)), len(ink) - 1)
    rows = np.arange(lo, max(lo + 1, min(len(ink), int(hi))))
    return int(min(rows, key=lambda r: (ink[r], abs(r - towards))))


def lines(ink, width, height):
    """Rows of printed staff lines: at least five dark rows within a staff height (scans are tilted, so a line covers
    only part of a row)."""
    rows = np.flatnonzero(ink > 0.2 * width)
    return [r for r in rows if ((rows >= r - height) & (rows <= r + height)).sum() >= 5]


def cuts(ink, found, height, width):
    """[(first row, last row)] of the systems of a page; found: [System], height: of a staff in rows. Staves the index
    does not have (another player's, cues) count as neighbours, too."""
    h, out, near = len(ink), [], 0.8 * height
    printed = lines(ink, width, height)

    def cut(edge, limit, way):
        """The quietest row about PAD staves from the edge (way 1 = down), at most half way to a near neighbour."""
        room = (limit - edge) * way
        ideal = edge + way * (PAD * height if room >= 2 * PAD * height else room / 2)
        reach = near if room >= 2 * PAD * height else max(0, room / 2 - near)
        row = quietest(ink, ideal - reach, ideal + reach + 1, ideal)
        if ink[row] > NOISE:        # through music (stems under a high beam): further out there may be a blank row
            far = quietest(ink, *sorted((ideal, limit - way * 0.3 * height)), ideal)
            row = far if ink[far] < ink[row] / 2 else row
        return row

    for i, s in enumerate(found):
        top, bottom = s.staves[0][0] * h, s.staves[-1][1] * h
        above = found[i - 1].full[1] * h if i else 0
        below = min(s.end, found[i + 1].full[0] if i + 1 < len(found) else 1) * h
        above = max([above, *(r for r in printed if r < top - 0.5 * height)])
        below = min([below, *(r for r in printed if r > bottom + 0.5 * height)])
        out.append((min(cut(top, above, -1), int(top)), max(cut(bottom, below, 1), int(bottom) + 1)))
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
            ink = (gray[:, left:right] < 128).sum(1)
            staff = np.median([(b - a) * h for s in mine for a, b in s.staves])
            rows = cuts(ink, mine, staff, right - left)
            for s, (a, z) in zip(mine, rows):
                img = Image.new("RGB", (right - left, z - a + BAND), "white")
                img.paste(band(right - left, s.bars, left, w), (0, 0))
                img.paste(Image.fromarray(gray[a:z, left:right]), (0, BAND))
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
