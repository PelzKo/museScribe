# Where the remaining errors come from

State **2026-12-23**: Ghost run `r85-vec`, Anastasia run `r84-perc` (both benched on today's truths and metric:
bench ids `r85-vec`, `r85-anas`). This file says for every song what is still wrong, at which step it goes wrong and
what kind of change could fix it. The work items with their numbers (G.., D.., K.., P..) are in
`docs/IMPROVEMENTS.md`. The version before (state `r69-a`, error kinds over all songs) is
`docs/archive/ERRORS-2026-12-23.md`.

**2026-12-24:** directions 3, 6, 7 and the tremolo part of 9 and arco / pizz. of 11 are done, the total is 8 354 (`r95`); 2026-12-25: 8 160 (`r100`).
The song sections below still describe the state of 2026-12-23. A panel checked section 2: the gains there without
"measured" are ceilings; for the drum reader (8, -350) and the hairpin starts (10) its probes found no evidence.

Three words used below:
- **Action** = one point of the score: a MuseScore step that turns the output into the truth (`omrbench bench`).
- **Difference** = one note or mark that differs in an aligned bar. Origins (which step lost it) are counted in
  differences; they add up to roughly, not exactly, the actions.
- **Reader** = homr or Audiveris. The pipeline picks one reader per bar, then repairs it.

Kinds of fix: **PREP** better preparation (scans, page ranges, truths), **INFO** something we could tell the tool in
advance (workbook row), **RUN** a better decision during the run (which reader, which staff), **POST** a repair after
reading that is missing or does harm, **TOOL** needs another method, **TRUTH** the output matches the print and the
truth does not.

"measured" = probe run over the whole show, not accepted yet. "estimate" = counted, not run.

## 1. Summary

**8 879 actions** (Anastasia 6 836 = 15.2 % of typing the parts in, Ghost 2 043 = 9.6 %).

| song | actions | left | note F1 | largest categories |
|---|---|---|---|---|
| Anastasia 1 | 267 | 13.6 % | 0.952 | notes 44, articulations 33, slurs 26, dynamics 26 |
| Anastasia 2 | 266 | 16.5 % | 0.934 | notes 43, slurs 34, barlines 27, repeat start 25 |
| Anastasia 3 | 2 033 | 15.5 % | 0.956 | articulations 533, notes 410, dynamics 188, hairpins 174 |
| Anastasia 4 | 3 389 | 16.4 % | 0.908 | notes 985, articulations 788, hairpins 258, dynamics 253 |
| Anastasia 4A | 62 | 7.2 % | 0.983 | articulations 24 |
| Anastasia 5 | 737 | 11.0 % | 0.840 | notes 142, articulations 100, hairpins 82, slurs 82 |
| Anastasia 5A | 82 | 12.5 % | 0.962 | barlines 28 |
| Ghost 1a | 60 | 8.2 % | 0.993 | chords 14, slurs 12 |
| Ghost 4 | 529 | 9.2 % | 0.669 | notes 162, chords 65, lyrics 52, bars 50 |
| Ghost 5 | 547 | 24.0 % | 0.808 | notes 227, articulations 74, words 44 |
| Ghost 11a | 87 | 15.3 % | 0.856 | notes 30, fermatas 11, chords 11 |
| Ghost 13 | 85 | 4.3 % | 0.933 | barlines 16, bars 12 |
| Ghost 20 | 735 | 7.0 % | 0.953 | notes 241, slurs 128, articulations 110, ties 85 |

"left" is over the part rows (without the song-wide text). Anastasia 3 and 4 hold 61 % of everything.

### Where the wrong notes come from

Note differences in aligned bars, by the step that is to blame:

| origin | Anastasia | Ghost | meaning |
|---|---|---|---|
| both readers wrong | 484 | 233 | only a better or a third reading helps (TOOL) |
| no reader has the bar | 333 | 103 | the staff was not found, not labelled, or the page was missing (PREP, INFO, RUN) |
| the other reader was better | 321 | 239 | wrong choice between two readings we already have (RUN) |
| right after the choice, broken later | 201 | 26 | our own repairs (POST) |
| only one reader has the bar, and it is wrong | 200 | 77 | mostly bar count of the other reader differs |

So **about a third of the wrong notes (787 of 2 217) are already read correctly or better by a reader we run**, and are
lost by the choice or by a repair.

### Where the wrong marks come from

Missing = in the truth, not in the output. Differences:

| | missing, no reader saw it | missing, a reader had it | made up, from a reader | made up, by the pipeline |
|---|---|---|---|---|
| Anastasia articulations | 388 | 85 | 1 020 | 115 |
| Anastasia dynamics | 154 | 78 | 307 | 83 |
| Anastasia hairpins | 326 | 41 | 37 | 436 (`.omr` wedges) |
| Anastasia slurs | 136 | 85 | 388 | 21 |
| Anastasia ties | 103 | 62 | 54 | 23 |
| Anastasia tremolos | 165 | 0 | 0 | 25 |
| Anastasia grace notes | 193 | 1 | 93 | 31 |
| Ghost articulations | 99 | 44 | 47 | 38 |
| Ghost dynamics | 34 | 37 | 8 | 33 |
| Ghost slurs | 102 | 42 | 103 | 26 |
| Ghost ties | 68 | 48 | 24 | 54 |
| Ghost chord symbols | 64 | 0 | 8 | 75 |

Words, lyrics and playing techniques come from text recognition, not from the readers: missing 141 / 151 / 102 on
Anastasia.

### Are the "made up" marks really made up?

Checked by eye on random bars of Anastasia, without the six sparse truth parts. The samples are small, so read the
shares as "about half", not as exact numbers.

| mark | sample | on the page as we output it | really wrong |
|---|---|---|---|
| dynamics | 24 | 16 (the truth lacks it, or has it on the other staff or another beat) | 8: `sffz` read as `ff`, `mp` doubled by a `ppp`, wrong beat |
| articulations | 24 | 10 | 14: **the dot of a fermata read as a staccato (5)**, wedge for tenuto, a dot shifted to the next note |
| slurs | 12 | 8, of which 5 are open "let ring" curves | 4 |
| hairpins | 12 | 2 missing in the truth | 9 are the right hairpin with another start or end note, 1 invented |

Missing marks, same method: of 12 missing dynamics 8 are printed clearly and simply not read (mostly `sffz`, `sfz`,
`fp`, single `mp` / `mf`), the others are a wrong truth or the other staff.

## 2. Directions, ranked

| # | direction | kind | evidence | size | first step |
|---|---|---|---|---|---|
| 1 | **Finish the truths**: the six sparse parts, then the printed marks the other truths lack | TRUTH | sparse parts hold 1 346 actions; elsewhere about 171 dynamics, 213 articulations and 229 slurs are printed but not in the truth (sample share x count, rough) | up to about 1 500 | user; a list per part can be made from the outputs ("mark is in the output and in another book on the same beat") |
| 2 | **Read Keyboard 2 again** | PREP | the scan was replaced on 2026-10-28 and now has the two missing pages (song 3 bars 218-229, song 4 bars 196-206); every run since still uses the old reading in `h71` | **song 3: -86 measured** (its Keyboard 2 326 -> 229). Song 4: +44 for now: Keyboard 2 +22, probably because the truth still has rests in 196-206, and +1 in most other books from one shared decision (not traced) | complete the truth of song 4 bars 196-206, then read songs 1-4A again into the reference work dirs |
| 3 | **Choose the reader by the printed note heads** | RUN | a bar where Audiveris lost most notes is filled with rests, so it "adds up" and beats homr's complete bar. Counting printed heads finds these bars | Ghost **-110 measured** (two-staff books only). Anastasia only **-20 measured** (heads found by Audiveris on a scan are less reliable): Keyboard 1 of songs 3 / 5 / 1 -23 / -14 / -6, but Keyboard 2 of songs 3 / 5 +11 / +15, so it would fail the acceptance rule there | port the probe for vector pages only; singers excluded (they got worse by 17) |
| 4 | **Stop our own repairs from destroying notes** | POST | three rules cause nearly all of the 201 lost notes, section 3 | about -100 to -150 (estimate; -53 of it measured in one part) | start with the cue rule |
| 5 | **Tell the tool the song's structure** | INFO | repeats, double barlines, fermatas, voice staves and who sings on them are voted from the pages; one wrong vote costs an action in every part | about 150 for structure, about 150 for singers (estimate) | new workbook rows, section 4 |
| 6 | **Chord symbols: attach to the next bar** when printed just left of the barline | POST | **-49 measured** on Ghost | -49 | port the probe |
| 7 | **Notes from the vector drawing** for two-staff Ghost books | TOOL | 233 notes both readers miss; the PDF holds every head, stem and beam exactly (G11) | up to -200 | after 3, which takes the easy part |
| 8 | **Drum kit reader for scans** | TOOL | Schlagzeug 3 and 4 cost 664, half of typing them in; both readers fail on two voices, x heads, diamonds and rolls on one staff | up to -350 | detect heads by shape and staff position instead of reading "music" |
| 9 | **Small-symbol detector for scans**: tremolo strokes, `sffz` / `sfz` / `fp`, tenuto, low ledger lines | TOOL | 165 tremolos, 154 dynamics and 388 articulations no reader sees. Template matching already works for dynamics (D4) | -150 to -300 | tremolo strokes first: all missing, one simple shape |
| 10 | **Hairpin start and end** | POST | 71 start one note after the truth's start, 132 have only another end note: the page prints them after the dynamic, the truth starts them on it | up to -200 | snap the start to the dynamic's note, the end to the next dynamic or the last note under it |
| 11 | **Text**: arco / pizz., instrument changes, melisma lines | POST + INFO | playing techniques 128 (almost all missing `arco` / `pizz.`), Ghost instrument changes 24 missing | -100 (estimate) | word list with fuzzy match on the text boxes already found |

Order I would take: 2, 4, 3 + 6 (all small, inside the present design), then 5, 10, 11, then one of the larger tools
(8 for the band books, 7 for Ghost). Direction 1 runs in parallel and makes every later measurement cleaner.

What does not look worth trying again: a third general reader, vision language models, copying marks between books,
more scan resolution (all measured, `docs/IMPROVEMENTS.md` section 6).

## 3. Our own repairs that lose right notes

Found by tracing every repair step and comparing with the truth (Anastasia; Ghost loses only 26).

| repair | what happens | loss | fix |
|---|---|---|---|
| cue rule (`_rested_cues` in `assemble.py`) | If one voice of a staff rests the whole bar, the other voice is taken for a cue and deleted. But many bars are written that way: 4 Schlagzeug 31 (eight snare hits over a bass drum rest), 4 Keyboard 2 bar 3 (held note over a rest) | about 80 notes; switching the rule off gives **-53 on 4 Keyboard 2**, -11 on drums, but +42 in other books, where it is right: -24 in total | keep the rule only when a cue is likely: another instrument's name above, or small heads |
| key repair (`respell_key`) | homr read the bar in the wrong key; the repair re-reads all notes in the right key. homr's file does not say which accidentals are printed, so a printed natural becomes a flat again. Seen on the page: 4 Violine 1 bars 6 and 8, Violine 2 bar 31 | about 60 notes | let the homr container write the printed accidentals. Using Audiveris' accidentals instead gives only **-12 measured** |
| singer rules (`keep_span`, `dedupe_unison`) | a passage given to one singer is cut at the label; two voices on one head become one | about 45 | with the voice rows of section 4 |
| bar cut (`cut_long_bar`) | a misread tuplet makes the bar too long and its end is cut off (1 Violine 1 bar 1) | 9 | repair the tuplet first |

## 4. What we could tell the tool in advance

| workbook row | what it would replace | songs | actions it covers |
|---|---|---|---|
| `structure`: repeat starts and ends, double barlines, final barline, fermata bars, once per song | a vote over all books that repeats one mistake in every part | A1 fermatas 31-32 (14), A2 repeat start 30 (25), Ghost 13 double barlines (16) | about 55 clear errors; the other half of these rows is a truth question (A2 bar 74, A5A bar 21, Ghost 5 bar 12) |
| `voices`: which staff belongs to whom, per bar range ("Ghost 5, 25-34: staff 1 Frauen, staff 2 Männer"; "A4, 202-211: Dmitry and Vlad sing with the choir") | labels that are printed once, abbreviated or not at all | A3, A4, Ghost 4, 5 | about 150 |
| `percussion`: which head and line is which instrument, with bar ranges (diamond on the top line = Tamburin) | guessing from the words "tamb.", "sn.", "Glock" | A3, A4 | part of the 664 of both kits |
| `patches` for two-staff keyboards (instrument, bars, hand) | text recognition of boxed labels | Ghost 1a, 4, 5, 20 | about 50 |

## 5. Anastasia

Scans. The six sparse truth parts (song 3 Kontrabass 80, Trompete 175, Posaune 150, Keyboard 2 326; song 4 Trompete in
B 338, Posaune 277) hold 1 346 actions, 675 of them articulations. They stay in the score until the user has completed
them.

### Anastasia 1 (267)

| what | size | where it comes from | fix |
|---|---|---|---|
| Fermatas on the last two bars (31, 32) missing in seven or more books | 15 | printed clearly, 11 of 15 were read by a reader, then lost in the vote | INFO `structure`, or POST: lower the vote for rests |
| Keyboard 1 | 52 | dense chords: both readers wrong (9); bars 27 and 30: the cue rule deletes a held chord | POST cue rule |
| Violine 1 bar 1 | about 20 | triplet and sextuplet misread, then the bar is cut | POST bar cut, TOOL |
| Hairpins | 25 | 22 seen by no reader, or the start is another note | POST hairpin start |
| Dynamics, articulations | 59 | half of the made-up ones are printed | TRUTH |

### Anastasia 2 (266)

| what | size | where it comes from | fix |
|---|---|---|---|
| Repeat start at bar 30 missing in every part | 25 | **not printed**; the page has only the repeat end after bar 73 | INFO `structure`; or a rule "a repeat end without a start begins at the last double barline" |
| Double barline at bar 74 (printed 72B) | about 19 | printed as we output it | TRUTH |
| Slurs made up | 31 | open "let ring" curves (Crotales, Keyboard 1 bar 48) and printed short slurs | decide once how open curves are written |
| Triangel, Schlagzeug: no output | about 20 | the Triangel is printed in the lower part of bar 1, not split off | INFO `percussion` |
| Keyboard 1 | 59 | 16 of 28 note differences: the other reader was better, but the head count does not find these bars (probe: 0) | RUN, needs another sign than the head count |
| Lyrics of Young Anastasia | 16 | syllables without a matching note | RUN |

### Anastasia 3 (2 033)

| what | size | where it comes from | fix |
|---|---|---|---|
| Sparse parts | 731 | 421 articulations come straight from a reader, and most of them stand in another book as well | TRUTH |
| Keyboard 2 bars 218-229 empty | 57 notes and their marks | the page was missing in the old scan; it is in the PDF now | **PREP: read again, -97 measured** |
| Schlagzeug | 262 (52 % of typing) | 53 of 126 note differences: a bar rebuilt from the groove instead of read; slash bars ("etc."), roll plus bass drum in one bar | TOOL drum reader |
| Keyboard 1 | 206 | 47 of 76 note differences: the other reader was better | RUN reader choice, **-23 measured** |
| Männer 153 (58 %), Frauen 112 | 265 | syllables on the wrong staff, 25 notes both readers get wrong, made-up lyrics 63 | INFO `voices` |
| Tremolos | 69 | no reader reports the strokes (Violine 2, cymbal rolls) | TOOL small symbols |
| Hairpins, all books | 174 | 60 unread; the rest mostly another start or end note | POST hairpin start |

### Anastasia 4 (3 389, the largest)

| what | size | where it comes from | fix |
|---|---|---|---|
| Sparse parts Trompete and Posaune | 615 | truth | TRUTH |
| Schlagzeug | 402 (46 %) | notes 168, grace notes 81: flams are missing or written without the slash; bars 179-182: x heads above the staff of a two-staff system are not found; bar 31: cue rule | TOOL drum reader, POST cue rule |
| Keyboard 1 | 382 | 87 notes both readers get wrong: octaves far below the staff, inner voices, chords written for the other hand; 27 lost after the choice; double barlines missing in this book only (21) | TOOL ledger lines, POST barline copy |
| Keyboard 2 | 257 | **43 of 115 note differences are lost by the cue rule**; bars 196-206 were not in the old scan | POST cue rule, PREP |
| Wrong accidentals, single-staff books | about 100 notes | the key repair flattens printed naturals (Violine 1 and 2, Oboe, Klarinette 2, Violoncello) | POST key repair |
| Finale 202-211 | about 45 notes | choir staves; the truth also writes them into Dmitry and Vlad | INFO `voices` |
| `arco` / `pizz.` | 78 | small italics the text recognition misses | POST word list |
| Marcato read, accent in the truth | 58 (all songs) | seen on the page: printed as marcato (Fagott 70, Flöte 2 207) | TRUTH (already listed in TRUTH_DEVIATIONS) |
| Xylophon key signatures | 17 | the drum staff has no key, the truth part has one | POST: write the song key into pitched split parts |

### Anastasia 4A (62)

Nearly done. 24 articulations, 22 of them seen by no reader (Violine 1: 19 actions). TOOL small symbols.

### Anastasia 5 (737)

| what | size | where it comes from | fix |
|---|---|---|---|
| Keyboard 1 | 215 | notes 112: both readers wrong 48, other reader better 39, broken later 25 (cue rule bars 126, 132, key repair bar 118) | RUN reader choice **-14 measured**, POST |
| Tremolos | 44 | strokes read with the wrong count or not at all (both violins, cymbal rolls) | TOOL small symbols |
| Fermatas | 30 | 20 seen by no reader; **their dot is often read as a staccato** (Fagott 2 and 155) | POST: no staccato on a note whose fermata is printed; about 50 such dots over all songs |
| Dynamics | 62 | 34 unread, mostly `sffz` in the last bar | TOOL small symbols |
| Slurs | 82 | 67 made up; sampled ones are open curves or printed slurs | TRUTH, open-curve decision |
| Mark Tree: no output | 14 | printed in the drum book from bar 88, not split off | INFO `percussion` |

Vlad (14) only speaks; no output is right.

### Anastasia 5A (82)

28 actions are one question: the last barline (bar 21, "Attacca") is a final barline in our output and a double
barline in the truth. The scan shows two lines, the second slightly thicker, so it can be read both ways: decide once
(TRUTH). The Schlagzeug (20, 91 % of typing) uses a circled x head with a roll that no reader knows (TOOL drum reader).

## 6. Ghost

Born-digital PDFs: everything on the page is exact in the file. What is left is therefore a matter of using it, not of
recognition quality.

### Ghost 1a (60)

Nearly done. 14 chord-symbol actions: symbols printed just left of the barline land in the bar before (**-9 measured**
together with the reader choice). 12 slurs, half of them wrong end notes.

### Ghost 4 (529)

| what | size | where it comes from | fix |
|---|---|---|---|
| Elektrisches Piano | 102 (34 %) | 43 of 69 note differences: homr was right, Audiveris' half-empty bar was taken | RUN reader choice, **-43 measured** |
| Klavier | 129 | notes 42, chords 32, bars 30 (one badly read stretch counts as deleted and inserted bars) | RUN + chord rule, **-22 measured** |
| Electric Guitar | 64 | chords one bar early (33), slurs of the picking pattern (25) | POST chord rule **-29 measured**; G17 |
| Sam 89, Molly 42 | 131 | bars 45-46: two voices on one staff with 16ths, both readers wrong (23); melisma lines (`_`) missing or extra | TOOL vector notes, POST lyric lines |
| Drum Kit | 55 | one wrong decision: the accent of the pattern sits a quarter of a beat early and is copied into bars 20-36 (about 17) | POST: take the accent's place from the vector drawing |

### Ghost 5 (547, the weakest Ghost song: 24 % left)

| what | size | where it comes from | fix |
|---|---|---|---|
| Piano | 145 | bars 3-6 have one-bar repeat signs ("continue arpeggio figure") that are not written out; bars 1-2 and 41: homr right, Audiveris taken; two-voice stretches both miss | POST: write out the repeat signs of two-staff parts; TOOL vector notes |
| Electric Piano | 125 (45 %) | bars 43-44 empty, no reader has them; 17 notes better in the other reader; articulations 37 no reader sees | TOOL vector notes and marks |
| Frauen | 72 (89 %) | bars 25-34: two choir staves without a label; Männer gets its staff, the upper one gets lost | INFO `voices` |
| Repeat at bar 12 | 17 | printed (with "On to m. 13") as we output it | TRUTH |
| Words | 44 | instrument changes missing, stage dialogue taken as playing text | INFO `patches`, POST |

The probe for reader choice makes this song worse by 14: the choir and the drum kit must stay out of it.

### Ghost 11a (87)

Piano 59: all 30 note differences are a wrong reader choice (bar 10 alone 14); **-21 measured**. Fermatas 11: in bars
2-3 a reader had them, the vote dropped them.

### Ghost 13 (85)

Notes are done (388 of 392 bars). Left: double barlines at bars 25, 33, 39, 81, 97, 149, 153 and 161 (16), because only
a few books place them on the same bar; the repeats 56-59 and 72-73 (8), which the Cello book writes out while the
truth has repeat signs. INFO `structure` settles all of it; otherwise G13.

### Ghost 20 (735)

| what | size | where it comes from | fix |
|---|---|---|---|
| Piano | 304 | notes 129 (84 both readers wrong, 38 other reader better), articulations 54, ties 40, slurs 39. Bars 50 and 58: two voices per staff, eighths with slurs | TOOL vector notes; the reader choice alone gives only **-3** here |
| Electric Piano | 135 | bars 10, 18, 55, 63 taken from the wrong reader | RUN, **-35 measured** |
| Electric Guitar | 107 | strummed slashes mixed with written chords (bars 13, 15, 50); ties across them (19) | TOOL vector notes, G15 |
| Slurs | 128 | 79 come from a reader with the wrong end, 45 are not read | POST: use the curves of the drawing also for two-staff books |
| Articulations | 110 | 43 were read by a reader and dropped, 42 made up; most of the made-up ones match a mark in another book on the same beat | POST placement |
| Dynamics | 25 | 14 of 21 missing ones were read and then dropped by the "lone mark" rule | POST: on vector pages a printed dynamic is never dropped |

## 7. sheet_reader

External vector reader (a friend's project, never edited from here). As an engine it scored 6 440 actions against 1 387
for the pipeline on 14 Ghost parts (2026-10-16). Decision of the user: no engine, no vote; ideas are ported into
`pipeline/vector.py`, requests go to `docs/sheet_reader_requests.md`. Details: `docs/archive/ERRORS-2026-11-14.md`.

## 8. Decisions that shape the counts

- A curve joining two neighbouring notes of the same pitch is a tie (applied when a truth is loaded). Double barlines
  stay as printed.
- "sim." and %-bars: Ghost writes them out with the marks of the pattern bar; Anastasia keeps them as printed.
- Typographic quotes count as plain ones. Lyrics: verse 1 only.
- The Anastasia Klavierauszug piano is not generated and not scored (user 2026-11-09).
- Spoken parts (Anastasia 3 Empress, 5 Vlad) have no output on purpose.

## 9. Reproduce

```bash
source ~/.local/share/omrbench/env.sh
python scripts/error_report.py ghost --run r85-vec --out results/errors/r85-ghost        # every difference, by bar
python scripts/error_report.py anastasia --run r84-perc --out results/errors/r85-anas
```

The one-off scripts behind the origin tables, the traced repairs and the page samples (with the images that were
judged) are in `results/errors/2026-12-23-analysis/`; the probe code is `probe.patch` there. Their paths point to a
temporary folder and need editing before a rerun.
