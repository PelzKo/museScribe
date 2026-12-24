# Reviewing a song against the print

A reader (Codex, or Claude as fallback) compares the printed pages of every book with our score. A script puts its
corrections into a copy of the score and writes a report, part by part. You then correct the copy by hand.

```bash
source ~/.local/share/omrbench/env.sh
python scripts/review_song.py anastasia 8            # one song
python scripts/review_song.py anastasia 8 9 10       # several
python scripts/review_song.py anastasia --open --wait   # every song without a truth, overnight
```

You need `results/<show>/<song>/combined.mscz` (from `omrbench transcribe`), MuseScore 4 on Windows, and `codex` and
`claude` logged in.

| Result | What it is |
|---|---|
| `results/<show>/<song>/combined_checked.mscz` | the corrected score: work in this one |
| `results/<show>/<song>/review/oneshot/report.md` | per part: what changed, what could not be put in, unreadable bars, bars that still look odd, instruments without a staff |
| `.../review/oneshot/*.txt`, `*.prompt`, `*.log`, `img/` | the reader's answers, what it was asked, the page images |
| `.../review/oneshot/usage.jsonl` | tokens and plan percentages of each run |

`combined.mscz` is never changed. If you edited `combined_checked.mscz` and run the review again, your file is kept
as `combined_checked.<date>-<time>.mscz`.

## Options

| Option | Use |
|---|---|
| `--plan` | show books, pages, bars and staves; no calls, no tokens. Use it first on a new song |
| `--books "Keyboard 1,Reed 2"` | only these books. The new `combined_checked.mscz` then has only their corrections |
| `--reader claude` | Claude reads instead of Codex |
| `--fallback none` | do not use Claude for pages Codex failed on |
| `--wait` | when the ChatGPT 5-hour window is full, sleep until it resets, then go on |
| `--apply` | no calls: build the score again from the saved answers, for example after deleting a wrong line in a `.txt` |
| `--fresh` | ask again although there is an answer |
| `--tag NAME` | keep everything in `review/oneshot-NAME/` (experiments) |

`python scripts/plan_usage.py` prints how much of both plans is used. It costs no tokens.

## What happens when something fails

| Problem | What the script does |
|---|---|
| A Codex call fails | tries once more, then Claude reads these pages, unless Claude's 5-hour window is over 80 % |
| ChatGPT limit reached | with `--wait` it sleeps until the reset; without it, it stops before the next song. Answers are kept: run the same command again and it goes on |
| Nobody could read a page | the report names it at the top, exit code 1; run the same command again |
| A correction does not fit (bar does not add up, no such chord, wrong staff, bar of another page) | it is left out, the staff stays as it was, the report lists it under "Check bar" |
| MuseScore cannot open the corrected score | the script searches for the correction that breaks it, drops it, lists it, and goes on |

## Singers

The PianoReduction is read like the other books, with lyrics. The reader is told which staff is which singer. A line
for two singers (BOTH, VLAD & DMITRY) goes to each of them, a choir line only to the staff named after it. The
workbook's `singer_groups` are passed on. A singer without a staff is ignored. Staves in treble-8vb are named to the
reader, because their notes stand an octave lower than the printed line reads.

## How it works

1. `plan`: which staves come from which book, from the workbook and the song folder; which bars are on which page, from
   the pipeline's `bars.json`.
2. The rule fixes of `review_lint.py` that need no page (percussion sounds the MuseScore import loses, fermatas most
   parts have).
3. One call per two pages: the page images at 200 dpi and our staves of these bars as text. The reader has no tools and
   an empty folder. It never sees the repository or a truth file.
4. The answer is one JSON line per bar and kind with the **complete** printed content (`scripts/review_apply.py`
   describes the format). Notes, ties, articulations, tremolos, slurs, lyrics, dynamics, hairpins, fermatas, words.
5. `review_apply.py` puts them in, checks the file with MuseScore, and drops what breaks it.

Not covered: tempo texts, barlines, repeats, key signatures, wrong bar counts, missing parts. The report names missing
instruments. The page is right when page and truth differ; the house rules still hold (German playing words, no cue
notes, tempo words once per score, a fermata most parts have goes into all of them).

## Gain and cost (measured 2026-12-24)

`python scripts/review_score.py anastasia 2` prints the hand edits before and after, for songs with a truth.

| Song | Before | Codex (`gpt-6.1-terra`) | Claude (`claude-sonnet-5-6`) |
|---|---|---|---|
| Anastasia 1 (32 bars) | 250 | 138 (-45 %) | 137 (-45 %) |
| Anastasia 2 (78 bars) | 232 | 172 (-26 %) | 163 (-30 %) |
| Ghost 11a (19 bars) | 57 | 39 (-32 %) | not run |

About 16 (Codex) and 28 (Claude) of the edits left in song 2 are fermatas the page has and the truth does not.

| Cost | Codex | Claude |
|---|---|---|
| Song 1 (16 calls) | 5-hour window +5 points, week +1 | 5-hour window +3, week +0 |
| Song 2 (20 calls) | 5-hour window +6 points, week +1 | 5-hour window +4, week +1 |
| Per call, all runs of the day | 0.3 points of the 5-hour window, about 0.05 of the week (59 calls) | 0.2 and about 0.03 (36 calls) |

Both plans report whole points only, so the weekly numbers of one song are plus or minus one point. A song takes one to
two minutes. The old agent review (`docs/REVIEW_AGENT_PROMPT.md`) used a whole 5-hour window for one short song.

Tried and rejected: applying only what both readers agree on, or everything either of them says
(`docs/IMPROVEMENTS.md` section 7).
