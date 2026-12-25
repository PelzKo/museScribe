# Where the remaining errors come from

State **2026-12-25, evening** (bench ids `v7-<song>`; same outputs in `results/<show>/<song>/`). All 13 songs with a truth,
both shows. The version before (2026-12-23, 8 879 actions, with the step at which each error arises and the probes of that
time) is `docs/archive/ERRORS-2026-12-25.md`; its sections 3, 5 and 6 still explain the single songs.

**Action** = one step in MuseScore that turns the output into the truth (`omrbench bench`). For the first time every action
was also held against the printed page (section 5), so it is known whose error it is:

- **truth**: the page shows what we wrote, the truth something else (mostly: the mark is missing in the truth)
- **ours**: the page shows what the truth has: not good enough
- **impossible**: the page does not settle it, shows neither, or shows no such mark at all

## 1. Summary

**6 809 actions** (2026-12-23: 8 879, this morning: 7 194). 10.2 % of typing the parts in by hand.

- **3 999 (59 %) are our errors.**
- **2 212 (32 %) are places where the truth differs from the print.** They wait for the user's approval (section 6).
- **598 (9 %) cannot be read from the page.**

| Song | Actions | Left | Truth | Ours | Impossible | Our largest kinds | Our largest parts |
|---|---|---|---|---|---|---|---|
| Anastasia 1 | 254 | 12.9 % | 39 | **193** | 22 | notes 44, fermatas 20, slurs 18 | Keyboard 1 46, Flöte 1 22, Violine 1 20 |
| Anastasia 2 | 255 | 15.4 % | 37 | **190** | 28 | notes 37, slurs 23, fermatas 15 | Keyboard 1 50, The Dowager Empress 20, Triangel 17 |
| Anastasia 3 | 1668 | 12.6 % | 748 | **788** | 132 | notes 230, articulations 104, bars 86 | Schlagzeug 149, Keyboard 1 136, Violine 1 44 |
| Anastasia 4 | 2967 | 14.4 % | 910 | **1807** | 250 | notes 699, articulations 271, hairpins 124 | Keyboard 1 265, Schlagzeug 252, Keyboard 2 213 |
| Anastasia 4A | 61 | 7.0 % | 14 | **43** | 4 | articulations 21, systemtext 8, grace 3 | Violine 1 18, (system) 9, Xylophon 6 |
| Anastasia 5 | 669 | 9.9 % | 162 | **457** | 50 | notes 96, articulations 67, dynamics 52 | Keyboard 1 122, Becken 48, Violine 2 36 |
| Anastasia 5A | 53 | 8.0 % | 12 | **33** | 8 | notes 8, dynamics 7, bars 4 | Schlagzeug 11, Keyboard 1 5, Keyboard 2 4 |
| Ghost 1a | 37 | 5.0 % | 10 | **19** | 8 | words 5, instruments 5, fermatas 3 | Piano 8, Electric Guitar 4, Violoncello 3 |
| Ghost 4 | 277 | 4.8 % | 91 | **142** | 44 | bars 34, notes 17, words 14 | Klavier 58, Drum Kit 25, Sam 16 |
| Ghost 5 | 201 | 8.7 % | 73 | **114** | 14 | lyrics 20, notes 18, words 17 | Piano 24, Männer 22, Electric Piano 19 |
| Ghost 11a | 48 | 8.3 % | 8 | **38** | 2 | fermatas 9, bars 8, clefs 3 | Piano 23, Clarinet in Bb 4, Violoncello 3 |
| Ghost 13 | 32 | 1.8 % | 6 | **21** | 5 | hairpins 4, ties 3, words 3 | Cello 12, Bass 7, (system) 2 |
| Ghost 20 | 287 | 2.7 % | 102 | **154** | 31 | articulations 36, bars 16, ties 15 | Piano 69, Drum Kit 41, Electric Guitar 24 |
| all | 6809 | 10.2 % | 2212 | **3999** | 598 | | |

"Left" = actions / typing the parts in, without the song-wide text. Our 3 623 errors that belong to a certain bar lie in
2 009 bars; half of them in 465 bars.

## 2. All error types

Format: `TOTAL TYPE: Anastasia - TOTAL, TRUTH OURS IMPOSSIBLE; Ghost - TOTAL, TRUTH OURS IMPOSSIBLE`

```
1500 articulations: Anastasia - 1381, 812 489 80; Ghost - 119, 47 66 6
1497 notes: Anastasia - 1401, 193 1114 94; Ghost - 96, 44 50 2
631 slurs: Anastasia - 514, 248 246 20; Ghost - 117, 48 19 50
600 hairpins: Anastasia - 560, 163 268 129; Ghost - 40, 8 18 14
544 dynamics: Anastasia - 506, 237 232 37; Ghost - 38, 10 28 0
347 words: Anastasia - 250, 97 141 12; Ghost - 97, 47 44 6
286 bars: Anastasia - 226, 0 226 0; Ghost - 60, 0 60 0
233 ties: Anastasia - 178, 38 132 8; Ghost - 55, 25 22 8
155 grace: Anastasia - 141, 0 111 30; Ghost - 14, 0 14 0
152 lyrics: Anastasia - 107, 50 49 8; Ghost - 45, 14 31 0
109 tremolos: Anastasia - 109, 1 107 1; Ghost - 0, 0 0 0
103 playtech: Anastasia - 100, 24 67 9; Ghost - 3, 1 2 0
101 fermatas: Anastasia - 85, 12 66 7; Ghost - 16, 1 14 1
81 systemtext: Anastasia - 75, 12 63 0; Ghost - 6, 1 5 0
80 clefs: Anastasia - 40, 10 29 1; Ghost - 40, 12 24 4
58 chords: Anastasia - 0, 0 0 0; Ghost - 58, 32 24 2
57 barlines: Anastasia - 49, 0 42 7; Ghost - 8, 0 7 1
50 keys: Anastasia - 40, 4 20 16; Ghost - 10, 0 6 4
34 structure: Anastasia - 30, 0 12 18; Ghost - 4, 0 2 2
28 tuplets: Anastasia - 21, 0 21 0; Ghost - 7, 0 7 0
27 pedals: Anastasia - 27, 19 8 0; Ghost - 0, 0 0 0
25 instruments: Anastasia - 3, 0 3 0; Ghost - 22, 0 22 0
23 ornaments: Anastasia - 22, 0 20 2; Ghost - 1, 0 1 0
18 times: Anastasia - 12, 0 12 0; Ghost - 6, 0 6 0
16 dashes: Anastasia - 14, 0 0 14; Ghost - 2, 0 0 2
11 octave: Anastasia - 7, 0 7 0; Ghost - 4, 0 4 0
11 tempo: Anastasia - 6, 1 5 0; Ghost - 5, 0 5 0
9 arpeggios: Anastasia - 9, 1 7 1; Ghost - 0, 0 0 0
7 glissandi: Anastasia - 7, 0 7 0; Ghost - 0, 0 0 0
6 technique: Anastasia - 0, 0 0 0; Ghost - 6, 0 4 2
5 part: Anastasia - 5, 0 5 0; Ghost - 0, 0 0 0
3 shift: Anastasia - 0, 0 0 0; Ghost - 3, 0 3 0
2 barlen: Anastasia - 2, 0 2 0; Ghost - 0, 0 0 0
6809 all: Anastasia - 5927, 1922 3511 494; Ghost - 882, 290 488 104
```

`bars` = a bar deleted and inserted again because nothing in it fits, or a bar too many / too few. `playtech` = pizz., arco,
mute, open. `systemtext` = tempo words over the score. `structure` = repeats, voltas. `dashes` = extender lines of lyrics.

## 3. Can the errors be halved?

**Yes, with the review step. No way was found with the pipeline alone.**

1. **A third of the count is not an error of the output.** Held against the page, 3 999 of 6 809 are ours.
2. **The review removes two thirds of our errors.** Measured on books that were never used for tuning: Anastasia 1 and 2
   complete, 3 Keyboard 1 / Violin 1 / Trombone, 4 Violin 1 / Cello / Reed 1 / Reed 3 / Keyboard 1. Every action before and
   after the review was judged blind against the page:

| | before | after the review | |
|---|---|---|---|
| our errors | 1 219 | **400** | **-67 %** |
| impossible | 154 | 201 | the reader decides unclear places differently from the truth |
| truth | 444 | 489 | a right correction that the truth lacks |
| all actions | 1 817 | 1 090 | -40 % |
| all actions once the truths are fixed (ours + impossible) | 1 373 | 601 | -56 % |

   Our errors by kind, before -> after: notes 392 -> 88, articulations 170 -> 29, slurs 123 -> 12, hairpins 102 -> 54,
   dynamics 65 -> 22, ties 49 -> 9, fermatas 36 -> 2, lyrics 20 -> 1, tremolos 15 -> 4. Hardly touched: words 49 -> 36, grace
   notes 42 -> 37 (with or without stroke), playing instructions 29 -> 37, barlines 11 -> 11, tempo words.
3. **What was in the way of seeing it:** the count against the truths shows -40 %, because every printed mark the truth lacks
   counts against the review. And until today the page cutter of the review cut through stems under high beams; song 2 lost
   its whole gain by that (Keyboard 1 54 -> 97 actions, now 54 -> 9).
4. **The pipeline alone:** the ideas measured today bring little or nothing: Keyboard 2 read from the new scan -84 (kept),
   lower fermata vote +15 / +28 (rejected), a third model call on disputed corrections 0 (rejected). Where both readers
   miss a note no repair can find it. The largest single idea left, articulation templates for scans, can reach at most the 305
   missing articulations.

Not measured: the review on the drums of songs 3 and 4 as they are now (they were used for tuning; there it took 60 %), and
on Ghost beyond song 5. The books above have 1 219 of our 3 999 errors.

## 4. Our errors

| Kind | Ours | missing | made up | differs |
|---|---|---|---|---|
| notes | 1164 | 500 | 156 | 508 |
| articulations | 555 | 305 | 207 | 43 |
| hairpins | 286 | 77 | 67 | 142 |
| bars | 286 | 286 | 0 | 0 |
| slurs | 265 | 92 | 74 | 99 |
| dynamics | 260 | 137 | 69 | 54 |
| words | 185 | 109 | 48 | 28 |
| ties | 154 | 101 | 41 | 12 |
| grace | 125 | 53 | 9 | 63 |
| tremolos | 107 | 77 | 7 | 23 |
| fermatas | 80 | 63 | 16 | 1 |
| lyrics | 80 | 64 | 3 | 13 |

- **Notes** that differ: 374 of 508 have only a wrong pitch, 40 only a wrong length.
- **Articulations**: missing accents 111, tenutos 83, staccatos 82; made-up staccatos 95 (many are fermata dots, augmentation dots).
- **Dynamics**: missing `p` 31, `mp` 28, `mf` 23, `sfz` 15, `fp` 10.
- **Tremolos**: 75 with three strokes not read (rolls of the drum books, violins of song 5 bars 147-148).
- **By family**: Anastasia keyboards 930, strings 617, reeds 484, drum kits and cymbals 472, brass 349, singers 322; Ghost
  keyboards 217, drum kit 84.

Directions, by what they can still bring:

| Direction | Our errors in it | State |
|---|---|---|
| Review every song (`scripts/review_song.py`) | -67 % of all | ready; one to three minutes per song; one call costs about 0.3 points of the ChatGPT 5-hour window, a short song has 15 calls, song 4 has 52 |
| Extend the review to grace strokes, playing instructions, tempo words, barlines | 321 | the answer format has no line for barlines and tempo; grace notes and instructions are asked for but answered badly |
| Drum kit on scans | 401 (Schlagzeug 3 and 4) | the review is the only thing that worked |
| Articulation templates for scans | at most 305 | not built; the review already finds five of six |
| Chords and inner voices of keyboards | 465 notes | both readers wrong; only the review helps |

## 5. How the classes were made

`scripts/error_classes.py`: for every action a model gets the printed system and two versions of the detail, ours and the
truth's, in random order and without a word about which is which: "1, 2, both possible, neither". Then
`error_classes.py table` counts.

- Two readers of different makers (Codex, Claude) judged everything; "truth" needs both. Exceptions with Claude alone:
  Keyboard 2 of songs 3 and 4 (new scan) and the reviewed state of song 2.
- Control questions, where one version is a deliberately wrong one: 1 846 of 1 958 right (94 %). The order had no influence
  (first 2 743, second 2 760 times).
- In a random sample the second reader confirmed "truth" in 374 of 385 cases (97 %). 29 of 29 cases looked up by eye were
  right (17 mixed, 12 of Keyboard 2).
- 600 actions are no page questions (a bar deleted and inserted, an octave, a missing part); they count as ours. So "ours" is
  rather too high than too low.
- The remaining doubt is about 5 % of the rows. The approval list is therefore a list, not a fix.

## 6. Truth: the list to approve

`results/truth_marks_to_approve_2026-12-25.xlsx`: 2 212 rows in 438 blocks (song, part, kind), each with printed bar, PDF page,
what is printed and what the truth has. Sheet "Blocks" takes one decision per block; a decision in "Rows" wins over it.

| Suggestion | Rows |
|---|---|
| add as printed (marks the truth lacks) | 1 595 |
| fix as printed | 148 |
| other place or other end | 100 |
| notes: please look, may be a deliberate correction of the print (e.g. song 3 Männer 92: print G flat, truth G) | 237 |
| your choice: labels (Solo, to Flute, div., patch names) | 61 |
| your choice: chord symbols on the piano staff | 32 |
| your choice: tempo words | 13 |
| keys: please look | 4 |
| clefs: leave (another way to write the same) | 22 |

876 rows lie in the six sparse parts (3 Trompete, Posaune, Kontrabass, Keyboard 2; 4 Trompete, Posaune); of the 1 214 actions
in these parts 72 % are the truth's. Not in the list, because it needs notes and not marks: 4 Keyboard 2 bars 196-206, rests in the
truth, printed on PDF page 30.

## 7. Impossible

- 118 hairpins whose start or end the page leaves open (between two notes, or up to the barline).
- 92 notes, 84 articulations, 66 slurs, 30 grace notes, 28 dynamics that stand in the truth and nowhere on the page: 4
  Schlagzeug 84 / 177 / 178, 4 Trompete 21 / 42 / 84 / 133-135, slurs of the Ghost 4 Electric Guitar.
- 16 key signatures of the Xylophon (printed on a staff without a key), the repeat start of song 2 bar 30 (not printed).
- 16 extender lines of lyrics.

## 8. Reproduce

```bash
source ~/.local/share/omrbench/env.sh
python scripts/error_classes.py ask anastasia 1 2 --run v5            # Codex; again with --reader claude --tag cl
python scripts/error_classes.py table --run v5 --second cl --json classes.json --xlsx list.xlsx
python scripts/error_classes.py ask anastasia 1 --run rev --score results/anastasia/all_musescore/01_..._aireview.mscz
python scripts/error_report.py anastasia --run v5                     # every difference, by bar
```

The answers behind this file: `results/<show>/errors/{v3,v3-cl,v5,rev,rev-cl}/<song>/`; the merged table with every action, its
class and the readers' remarks: `results/errors/2026-12-25/classes.json`.

## 9. Decisions that shape the counts

- A curve joining two neighbouring notes of the same pitch is a tie (applied when a truth is loaded). Double barlines
  stay as printed; at a cut they belong to the last bar before the cut (user 2026-12-25).
- Lyrics several voices sing at the same time stand only in the uppermost of them; the men get text and dynamics only where
  they differ from the women's (user 2026-12-25).
- "sim." and %-bars: Ghost writes them out with the marks of the pattern bar; Anastasia keeps them as printed.
- Typographic quotes count as plain ones. Lyrics: verse 1 only.
- The Anastasia Klavierauszug piano is not generated and not scored (user 2026-11-09).
- Spoken parts (Anastasia 3 Empress, 5 Vlad) have no output on purpose.
