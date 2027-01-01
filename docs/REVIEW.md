# Reviewing a song against the print

A reader (Codex, or Claude as fallback) compares the printed pages of every book with our score. A script puts its
corrections into a copy of the score and writes a report, part by part. You then correct the copy by hand.

```bash
source ~/.local/share/omrbench/env.sh
python scripts/review_song.py anastasia 8            # one song
python scripts/review_song.py anastasia 8 9 10       # several
python scripts/review_song.py anastasia --open --wait   # every song without a truth, overnight
```

The review reads `results/<show>/all_musescore/<number>_<title>.mscz` (written by `omrbench transcribe`; the title comes
from `songs.xlsx`) and writes its result next to it. You need MuseScore 4 on Windows, and `codex` and `claude` logged in.

| Result | What it is |
|---|---|
| `results/<show>/all_musescore/<number>_<title>_aireview.mscz` | the corrected score: work in this one (`28_Bows.mscz` -> `28_Bows_aireview.mscz`) |
| `results/<show>/<song>/review/oneshot/report.md` | per part: what changed, what could not be put in, unreadable bars, bars that still look odd, instruments without a staff |
| `.../review/oneshot/*.txt`, `*.prompt`, `*.log`, `img/` | the reader's answers, what it was asked, the page images |
| `.../review/oneshot/usage.jsonl` | tokens and plan percentages of each run |

In `..._aireview.mscz` the notes and rests of the bars to look at are coloured, part by part:

| Colour | Bars |
|---|---|
| red | the review changed something |
| orange | the bar before and after a red one; a correction that did not fit; in Ghost also bars where our notes, the part book and the conductor's score do not agree |
| black | nothing found, or the page was not read (the report names those pages at the top) |

How much that catches: in the two songs reviewed as a whole and not used for tuning (Anastasia 1 and 2) red and orange are
19 % of the bars and hold 66 % of the errors that are left. With the hard parts used for tuning added (Anastasia 3-5, Ghost
5) it is 16 % of the bars and 78 % of the errors; red alone 9 % and 59 %. So a black bar is not proven right.
Marks are caught less reliably: of the bars of Anastasia 1 and 2 where a mark still differed from the truth, 25 of 37 with
hairpins, 13 of 20 with slurs, 19 of 25 with dynamics and 5 of 6 with articulations were coloured (count by Codex Astra on
the saved answers, 2026-12-25; it does not apply the house conventions, so some of these differences are no errors). Look
through hairpins, slurs and dynamics once over the whole song. A slur or hairpin colours only the bar it starts in;
what the rules of `review_lint.py` set (fermatas, tempo words, hairpin starts, sextuplets, grace strokes) is not coloured. The report lists the same bars per part ("Look at"). To get everything black again when you are done:

```bash
python scripts/review_tool.py uncolour results/anastasia/all_musescore/08_..._aireview.mscz anastasia-8.mscz
```

The score that is read is never changed. If you edited `..._aireview.mscz` and run the review again, your file is kept
as `..._aireview.<date>-<time>.mscz`. A new `omrbench transcribe` overwrites `<number>_<title>.mscz`, never the reviewed
copy. Reviews from before 2026-12-25 are still in `results/<show>/<song>/combined_checked.mscz`.

## Options

| Option | Use |
|---|---|
| `--plan` | show books, pages, bars and staves; no calls, no tokens. Use it first on a new song |
| `--books "Keyboard 1,Reed 2"` | only these books. The new `..._aireview.mscz` then has only their corrections |
| `--reader claude` | Claude reads instead of Codex |
| `--fallback none` | do not use Claude for pages Codex failed on |
| `--wait` | when the ChatGPT 5-hour window is full, sleep until it resets, then go on |
| `--apply` | no calls: build the score again from the saved answers, for example after deleting a wrong line in a `.txt`; without a saved answer nothing is written |
| `--fresh` | ask again although there is an answer |
| `--no-colour` | leave all notes black; the bars to look at are in the report |
| `--effort medium` | less thinking per call (default for Codex `high`, for Claude `medium`) |
| `--tag NAME` | keep everything, the corrected score too, in `results/<show>/<song>/review/oneshot-NAME/` (experiments) |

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
2. The rule fixes of `review_lint.py` that need no page, before the reading and again after it: percussion sounds the
   MuseScore import loses, fermatas most parts have, pizz. / gedämpft / offen without the type MuseScore plays, hairpins
   that start between two notes or shortly after a dynamic, two sixteenth triplets on one beat (one sextuplet), single
   eighth grace notes without a stroke (scanned books only), rests moved away from their place, bars that look blank
   because their rest is hidden. A bar that is only partly blank may lack a note: the report lists it.
3. `review_image.py` cuts the book's own systems out of the pages at 225 dpi (no margins, no other songs, no other
   players' staves, in the vocal score no piano) and writes our bar numbers above them in red. One call holds as many
   systems as two full pages have pixels. The cut runs around the marks from left to right,
   because scans are tilted and a straight cut clips hairpins. Until 2026-12-29 it was straight and took a long hairpin
   for a neighbouring staff: in the 37 reviewed songs of Anastasia something was in no picture in 1 244 of 9 470 systems
   (box numbers and tempo words included). Between two close systems a mark can land on the wrong side; the prompt says
   which staff it belongs to.
4. The message holds our staves of these bars as text and the bars `review_lint.py` finds odd ("look at them twice").
   The rules and the answer format are the same in every call and go in as the system prompt, so both plans count
   them as cached. The reader has no tools and an empty folder. It never sees the repository or a truth file.
5. The answer is one JSON line per bar and kind with the **complete** printed content (`scripts/review_apply.py`
   describes the format). Notes, ties, articulations, tremolos, slurs, lyrics, dynamics, hairpins, fermatas, words.
6. `review_apply.py` puts them in, checks the file with MuseScore, and drops what breaks it. Marks the format cannot
   name stay on their notes. A drum the part's kit lacks is added from `drumkit.yaml`, else the hit would be silent.

Not covered: tempo texts, barlines, repeats, key signatures, wrong bar counts, missing parts. The report names missing
instruments. The page is right when page and truth differ; the house rules still hold (German playing words, no cue
notes, tempo words once per score, a fermata most parts have goes into all of them).

## Gain and cost

`python scripts/review_score.py anastasia 2` prints the hand edits before and after, for songs with a truth.

**Newest measurement** (2026-12-29, Codex, `scripts/review_score.py`'s count, the same books as below):

| Books | Before the review | old cuts | new cuts | new cuts + rules |
|---|---|---|---|---|
| Anastasia 1, all | 243 | 134 | 121 / 106 (two runs) | 89 |
| Anastasia 2, all | 238 | 127 | 133 / 126 (two runs) | 118 |
| Anastasia 3: Keyboard 1, Violin 1, Trombone | 415 | 311 | 297 | 292 |
| Anastasia 4: Violin 1, Cello, Reed 1, Reed 3, Keyboard 1 | 951 | 524 | 486 | 431 |
| together (second runs) | 1 847 | 1 096 (-41 %) | 1 015 (-45 %) | **930 (-50 %)** |

62 calls instead of 61. Two runs of the same song differ by up to 15 edits. In song 3 one of the 12 old answers did not fit
the current calls. The rules were derived from the truths of these songs.

The other nine songs with a truth, read on 2026-12-30 (154 calls, 36 points of the 5-hour window, 5 of the week):

| Song | Before the review | after, rules off | after, with rules |
|---|---|---|---|
| Anastasia 4A | 53 | 41 | 41 |
| Anastasia 5 | 680 | 340 | 336 |
| Anastasia 5A | 48 | 27 | 27 |
| Ghost 1a | 36 | 36 | 36 |
| Ghost 4 | 325 | 303 | 303 |
| Ghost 5 | 198 | 135 | 134 |
| Ghost 11a | 50 | 49 | 49 |
| Ghost 13 | 27 | 16 | 16 |
| Ghost 20 | 290 | 288 | 288 |
| together | 1 707 | 1 235 (-28 %) | **1 230** |

Each rule alone, all 13 songs, change in edits:

| Rule | on the unreviewed score (6 896) | after the reading (2 219) |
|---|---|---|
| stroke through a single eighth grace note, scans only | -38 | -33 |
| hairpin starts | -6 | -16 |
| two sixteenth triplets -> one sextuplet | -11 | -10 |
| playback type of pizz. / gedämpft / offen | 0 | 0 (`review_edit.py` writes it now; the rule repairs older files) |

One part gets worse, by one edit (song 3 Violin 1). Outside songs 1-4 the rules gain only 5 edits after the reading. With
the stroke in Ghost too, song 13 gets 3 edits worse, so it stays limited to scans. The stroke and the sextuplet are in the
pipeline too since 2026-12-30.
Of the 169 hairpin edits left, 15 are missing hairpins and 36 extra ones; 115 are there with another start or end.

A second reading of the corrected score by Claude (old cuts, 29 calls, 5 points of its 5-hour window) changed songs 1 and 2
from 261 to 262 edits: not worth it.

Answers saved before 2026-12-29 were asked with the old cuts, and some calls hold other bars now: read these songs again
instead of using `--apply`.

**Measurement of 2026-12-25** (state 6 809, Codex, one run each, only books that were never used for tuning). Every
edit that is left was also judged blind against the page (`scripts/error_classes.py`, `docs/ERRORS.md` section 3):

| Books | Edits before | after | our own errors before | after |
|---|---|---|---|---|
| Anastasia 1, all | 246 | 134 | 186 | 54 |
| Anastasia 2, all | 246 | 127 | 184 | 58 |
| Anastasia 3: Keyboard 1, Violin 1, Trombone | 420 | 305 | 209 | 84 |
| Anastasia 4: Violin 1, Cello, Reed 1, Reed 3, Keyboard 1 | 905 | 524 | 640 | 204 |
| together | 1 817 | 1 090 (-40 %) | 1 219 | **400 (-67 %)** |

The difference between the two gains is the truth: where it lacks a printed mark, a right correction costs an edit. The 61
calls cost 19 points of the ChatGPT 5-hour window and 3 of the week.

**Full songs, time and quota** (2026-12-25 evening, `gpt-6.1-terra` high, 6 jobs, one song after the other, no Claude
fallback; no truth for these, so no gain):

| Song | Calls | Time | ChatGPT 5-hour window | Week | Applied / refused |
|---|---|---|---|---|---|
| Anastasia 7 | 16 | 107 s | 0 -> 5 % | 42 -> 42 % | 184 / 1 |
| Anastasia 8 | 21 | 132 s | 5 -> 9 % | 42 -> 43 % | 256 / 0 |
| Anastasia 9 | 28 | 269 s | 9 -> 18 % | 43 -> 45 % | 523 / 5 |
| together | 65 | 508 s | 18 points | 3 points | 963 / 6 |

**Earlier measurement** (same day, older state, `gpt-6.1-terra`, high effort), one run each, so differences of a few
percent are chance:

| Songs | Before | After | Calls |
|---|---|---|---|
| Anastasia 1 (32 bars, not used for tuning) | 276 | 142 (-49 %) | 14 |
| Anastasia 2 (78 bars, not used for tuning) | 246 | 135 (-45 %) | 15 |
| Hard parts used for tuning: drums of Anastasia 3-5, 4 Reed 2, 5 Keyboard 1 and singers, Ghost 5 singers and Utility | 1 594 | 645 (-60 %) | 22 |

The version of 2026-12-24 left 288 of 501 edits in songs 1 and 2 (-43 %) with 36 calls, and 793 of the same 1 594 with
29 calls. The new one costs about 27 % less (tokens weighted by price). The steps on the hard parts:

| Step | Edits left | Cost |
|---|---|---|
| old version, medium effort | 793 | 775 |
| cut-out systems with red bar numbers, short system prompt, medium effort | 968 | 538 |
| the same with high effort and "look at every single bar" | 749 | 622 |
| the same with half as much music per call, medium effort | 844 | 667 |
| fixes from the refused corrections (ties, drum names, grace notes), the instrument's other labels in the prompt ("mallets" = Xylophon), printed numbers win over red ones, cue staves cut off | **645** | **562** |

What is left is mostly habit of the truths (cue dynamics left out, marcato written as accent), not reading errors.

Claude (`claude-sonnet-5-6`) reads the same parts equally well: 659 edits left at medium effort, 650 at high. The 22 calls
cost about 10 points of its 5-hour window and one of the week.

One call costs about 0.4 points of the ChatGPT 5-hour window and 0.05 of the week. A song takes one to three minutes.
Both plans report whole points only.

Models (2026-12-25): `gpt-6.1-terra` and `claude-sonnet-5-6` are the newest of their size. `gpt-6.2-sol` read as well at
twice the cost, the smaller `luna` worse.

Tried and rejected: applying only what both readers agree on, or everything either of them says
(`docs/IMPROVEMENTS.md` section 7); a third blind call that decides every correction on which the two readers differ (edits
left with Codex alone / Claude alone / the referee: Anastasia 5 510 / 495 / 499, Ghost 5 181 / 182 / 179, Anastasia 3
1 640 / 1 642 / 1 640; three times the cost for nothing).

## The scripts

| Script | Use |
|---|---|
| `review_song.py` | the review; the only one you start |
| `review_apply.py` | puts the answers into the score (called by it) |
| `review_image.py` | cuts the page images (called by it) |
| `review_edit.py`, `review_tool.py` | edit and print MuseScore files (used by it) |
| `review_lint.py` | rules that find odd bars without a page (used by it) |
| `review_score.py` | edits before and after, for songs with a truth |
| `error_classes.py` | asks blind which version of every edit is printed: truth wrong, not decidable, or our error (`docs/ERRORS.md`) |
| `plan_usage.py` | how much of both plans is used |

The scripts of the old agent review (`review_probe`, `review_systems`, `review_eval`, `review_replay`, `review_batch`,
`review_codex`) and its prompt were deleted on 2026-12-25; the git history has them (`8705f4d`).
