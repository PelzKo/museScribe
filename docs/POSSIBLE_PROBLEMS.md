# Possible problems

Observed bugs and suspected problems in the Anastasia workbook sheets and pipeline output that are
not resolved yet. Fixed bugs are listed at the end for reference. Started 2026-12-15 (songs 16-20);
open items from the songs 9-15 run (s9-15, 2026-12-13) are carried over; songs 21-25 (s21-25,
reassembled as s21-25b) added the same day.

## Pipeline: open

| # | Where | Problem | Evidence |
|---|---|---|---|
| P1 | singer labels (`text.parse_label`) | A label in brackets that starts with a digit, "(3 CHILDREN:)", is probably not read as a singer label. | Song 20 bars 39-43: the children share the Tsarina's staff. Their notes may end up in the Tsarina part. 2026-12-24: the label is read now, but it stands between two staves with an arrow to the lower note of the Tsarina staff; that split is not made. |
| P2 | singer labels | A label split over two lines, "LILY" / "+ALL:", may not be read as one label. | Song 18 bar 99. The `Lily+All` singer group may never be used. **Fixed 2026-12-24.** |
| P3 | singer labels | Labels with a comma ("ANYA, DMITRY:") are not parsed by `text.parse_label`. | Songs 11-13 (from s9-15). **Fixed 2026-12-24.** |
| P4 | bar alignment | The repeated "Safety" vamp (bars 25-26, with repeat signs) gives one extra bar. | Song 18 Bass and Reed 3: 195 bars instead of 194. The log says "1 extra bar(s) read" around printed bar 26. |
| P5 | bar alignment | Extra bars are read on page 1 and kept, so the part ends up one bar long. | Song 16 Violin 2: 32 instead of 31 (output is 3 bars ahead by bar 29; 2 rest bars dropped at the end). |
| P6 | bar alignment | One extra bar in two parts. | Song 19 Violin 2 and Keyboard 2: 149 instead of 148. |
| P7 | bar alignment | Bar-count misreads in the songs 9-15 run. | 11 Violin 1 (58, expected 57), 12 Reed 2 (256, expected 255), 14 Keyboard 1/2 (143, expected 142), 15 all parts 185 but some bars have the wrong length. |
| P8 | lettered bars before bar 1 | Song 19's printed intro bars A-D are encoded as letters `0A-D` ("0A:" in the time and key rows). The output bar count is right, but it is untested whether the bar-number OCR reads the printed "A"-"D" labels in the parts. | Song 19. |
| P9 | MuseScore export | MuseScore reports different bar counts or lengths between parts and pads them; the file is saved with `-f`. | `combined.mscz` of songs 16, 17, 18, 19 (s16-20) and 21, 22, 23 (s21-25b). Song 17 has the same bar count in every part, so the difference there is in bar lengths. **Fixed 2026-12-24:** faulty bars are laid out again (`bars.settle_voices`), shorter parts padded with rest bars (`musicxml.pad_parts`). The surplus bar itself (P4-P7) is still in 18 Anastasia songs. |
| P10 | MuseScore export | MuseScore exits with code 5 on song 12; the `-f` file is complete. | Song 12 `combined.mscz` (s9-15). **Fixed 2026-12-24:** Holzblöcke bar 220 had overlapping notes of one voice out of time order; MuseScore saved the file and crashed while closing. Repaired by `bars.settle_voices`; `to_mscz` also accepts a complete file after such a crash. |
| P11 | homr | homr finds no noteheads in some crops ("No noteheads or clefs found" or "No staffs found"); Audiveris bars are used instead. | e.g. song 18 Violin 1 page 2 system 1, song 18 Drums page 1 system 3. In s9-15 this hit staves with notes in every Drums part: 9 (2 crops), 12 (6, mostly the lower staff on page 1), 13 (3), 14 (4), 15 (7). In s21-25: 21 Drums (6 of 18 crops), 23 Drums (2), 21 Cello (1). Failures on rest-only systems are expected and not counted. |
| P12 | Keyboard 1 book runs | Two book-level Keyboard 1 failures fell back to per-sheet runs, and in each one sheet produced no export, so that page's music is missing from the part. | s9-15 run log: song 10 sheet 6 (Audiveris `NullPointerException` in `Measure.purgeVoices`), song 11 sheet 7; s21-25: song 21 sheet 10 (page 310). |
| P13 | bar alignment | Large temporary drift warnings ("N extra bar(s) read ... bars kept") in parts whose final bar count is right. Bars between the warning and the point where alignment recovers may sit in the wrong place. | s9-15: 11 Violin 2 (48 ahead from page 2 system 3), 14 Reed 1 and Trombone (84 ahead from page 1), 14 Violin 2 (35), 15 Trumpet (up to 47 on page 4), 15 Reed 3 (8), 11 Trumpet (8), 9 Keyboard 1 (4), 15 Keyboard 2 (4). s21-25: 22 Horn (38), 23 Reed 3 (60), 23 Trumpet (60), 24 Drums (9), 21 Reed 3 (4). |
| P14 | singer labels | A label that starts with a digit and has no bracket, "2 SOPRANOS:", is not read (the `_LABEL` regex needs a leading letter). It was left unchanged because "2 WOMEN:" / "2 MEN:" also occur in truth songs 1/2 (PR pages 17, 22). | Song 25: the 2 Sopranos bars 47-55 land in Lily, bars 65-69 in Group 1. **Fixed 2026-12-24.** |
| P15 | singer labels | Labels in brackets, "(WOMEN:)" / "(MEN:)", are not read, so song 23 has no Women or Men part. | Song 23 bar 210. **Fixed 2026-12-24.** |
| P16 | singer labels | The "Reporters" label at bar 6 is mapped to Group 1 by `singer_groups`, though it may belong to both groups. | Song 25 bar 6. |
| P17 | bar alignment | One extra bar read and kept (s21-25b, after the multirest fix). | 21 Cello and Reed 1 (83, expected 82; both 1 extra bar after printed bar 80), 22 Violin 2 (99, expected 98; 1 extra bar before printed 73), 23 Reed 3 (215, expected 214; 1 extra bar before printed 206). s26-29b: 26 Drums-Percussion (77, expected 76; 1 extra bar in system 1, near the 3/2 bar 2), 26 Keyboard 2 (77; 1 extra bar in the last system, near the 5/4 bar 69). |
| P18 | singer labels | Comma labels ("DOWAGER, LILY, YOUNG ANYA, 1 Alto:", "MEN, GLEB, VLAD:") and "(M+W:)" (under 3 letters) are not read. Left as a known limit (user, 2026-12-15). | Song 27 bars 79-108 (staves 1 and 3), song 26 "(M+W:)" at 16 and 28. 2026-12-24: "MEN, GLEB, VLAD:" is read now, the other two are not. |
| P19 | singer clefs (`engine.py`, `male_voices`) | The names in the workbook's `male_voices` are searched without word boundaries, so "Men" also matches "Women" and "Tsar" matches "Tsarina": these women's parts get a treble-8vb clef and stand an octave too low. | Frauen in songs 10, 18, 23, 26, 27, Tsarina in song 20 (first clef of the part in `combined.mscz`, 2026-12-24). Fix: `\b` around each name, then reassemble these six songs. |

## Workbook (songs.xlsx): choices to confirm

| # | Song | Choice made without confirmation |
|---|---|---|
| W1 | 19 | Printed intro bars A-D (4/4) = letters `0A-D`, so the song has 148 bars. The alternative is A-D = bars 1-4 with every later bar shifted. |
| W2 | 18 | Singer groups: "Aristocrats Women" -> Women, "Aristocrats Men" -> Men, "Aristocrats" / "Others" / "All (except Lily)" -> All; Lily+Women and Lily+All are copied into each named part. |
| W3 | 18, 19, 20 | Voices: Lily alto (as in 19A); Leopold and the Tsar baritone, written an octave up in treble clef; Three Children a female group; Tsarina soprano. |
| W4 | 16, 20 | Drum instruments used but missing from the page header were added: Sus Cymbal (16, 20), Bell Tree (16), Triangle (20). Bell Tree and Drum Set appear in the song 20 header but not in the music. |
| W5 | 17, 20 | Lower drum staff is labelled (17: Sus Cymbal 61-64, Triangle 73, Sus Cymbal 76; 20: Triangle 36C-36H). The library Cymbal has `lower_staff: true`, so it is the default lower instrument. Check that the Triangle label switches the lower staff. |
| W6 | 18 | Temple Blocks get the song-only aliases "T. Blox" and "Low T. Blox". The part writes "Low T. Blox---" (with dashes) at bars 59/63/67/159. |
| W7 | 17 | The bar after 89 on the last piano-reduction page is a courtesy stub into 17A and is not counted (89 bars). |
| W8 | 12 | Drums bars 142-155: the lower staff is the drum set, but it is assigned to Shaker (from s9-15). |
| W9 | 15, 12, 14 | New library instruments in `show.yaml`: Alto Sax, Bari Sax, Shaker, Sleigh Bells. Their MuseScore sound ids (`wind.reed.saxophone.alto`, `wind.reed.saxophone.baritone`, `rattle.shaker`, `metal.bells.sleigh-bells`) were not checked against MuseScore's instrument list. |
| W10 | 11 | Singer groups for labels with a comma or "+": "All 3" / "Anya, Dmitry, Vlad" -> Anya, Dmitry, Vlad; "Women + Ipolitov", "Men + Dmitry & Vlad", "Women + Anya" split into their members. Count Ipolitov and Gorlinsky (13) are baritone (confirmed by the user). |
| W11 | 9 | Lower drum staff is the Drum Set (`lower_staff`, alias "Drums"); the header does not say so. Added after the Codex check, not checked by a second reader. |
| W12 | 9, 14 | Pages left out of Keyboard 1: page 142 (dialogue only, song 9) and pages 223-224 (Act 2 cover and contents, song 14). |
| W13 | 21 | A 1/4 pickup bar (clarinet cue) before bar 1: time `0: 1/4, 1: 4/4`, 82 bars. Codex missed it; found in the piano-reduction test run. |
| W14 | 22 | Printed intro bars A-B = letters `0A-B` (user-confirmed, as song 19). Song 22 ends and 23 starts mid-page in Violin 1/2 and Cello: 22 skips systems 23-29, 23 skips 1-2. |
| W15 | 23 | Cut "[to] 211B" = letters `211B`. Singer groups: Dmitry+Gleb split into both parts; "Empress" -> Dowager Empress. Snare Drum added to `show.yaml` (user-confirmed). |
| W16 | 25 | Reporter labels go to Group 1 or Group 2 by the staff they are printed on (user-confirmed). The cut "[to] 81" keeps bar 80 empty (84 bars). |
| W18 | 26-29 | User-confirmed: Trumpet Flugelhorn (27, bars 24-32) kept as Trumpet; MEN+WOMEN (26) copied into Women and Men. My choices: "Revolutionaries" (26) -> Women (it is printed above the WOMEN: staff); Drum Set gets the song-only alias "Drums" (27, bar 77A); the cut "-> 90I" (27) lists only 90I-J; Bows (28) cuts "-> 31" / "-> 43" keep 29-30 and 42 empty. The piano reduction of 28/29 has an unlabelled "Lead" melody staff; its output was not checked. |
| W17 | 21-25 | Codex said the Cymbal (23) and Bell Tree (25) staves need `lower_staff`. Rejected: those staves are labelled, and labels override `lower_staff`. |

## Verification gaps

- The Codex check of sheets 16-20 (gpt-6.1-terra, medium effort) was partial. It skipped most part-book page ranges, Reed 2/3 instruments and keys. Those were checked by hand (page-header OCR of all 13 books, page-number continuity, every piano-reduction page), but not by a second reader.
- Songs 9-15: the Codex check (gpt-6-astra, high effort) stopped at the usage limit, so it is also partial. Before it stopped it had confirmed the page ranges of all 14 books, the Reed instruments, the bar totals and the times and keys it reached.
- Songs 21-25: the Codex check (gpt-6.1-terra, medium effort) is partial. It confirmed the page ranges of all books and the Keyboard 2 headers (two fixed), but did not check every key/time change, interior doublings or singer labels, and it missed the song 21 pickup.

- Songs 26-29: two Codex passes (gpt-6.1-terra, medium effort). Pass 1 covered times, keys, bars, cuts and singer labels, but only on low-resolution contact sheets. Pass 2 (resumed) checked the printed page numbers of every listed page and every Reed and drum label. Only notes needed fixing.

## Fixed (2026-12-15, not yet committed)

- `omrbench/pipeline/text.py` `_tempo_number`: OCR drops the note glyph of a tempo mark, so a lone "92" after 'Driven, tense "2"' was taken as a multirest count. It made two bars 92 bars long (song 26 Reed 1: 257 bars instead of 76). A number right after a tempo text on the same row, or repeated at its end, is now skipped. Truth songs 1-5 and the 6 Ghost truth songs reassemble byte-identically with and without the fix. Test: `tests/test_tempo_number.py`.

- `omrbench/pipeline/bars.py` `restaff`: a clef change's staff number was converted twice, which raised `KeyError` when staves are renumbered (song 20 Keyboard 1 crashed). Test: `tests/test_pipeline_restaff.py`.
- `omrbench/pipeline/engine.py`: any time-row entry at bar 0 counted as a pickup, including lettered `0A:`, which added one bar to every part of song 19. Now only a plain `0:` counts. Test: `tests/test_song_settings.py::test_lettered_bars_before_bar_one`.
- `omrbench/pipeline/assemble.py` `_multirest_evidence`: a printed range stored before the count above the same rest blocked the count, so "81-84" OCR'd as "1-84" ("Cup Mute" overlaps it) made one rest 84 bars long (song 22 Trumpet: 178 bars instead of 98). Now a disagreeing count wins and keeps the range end. Test: `tests/test_multirest_count.py`.
