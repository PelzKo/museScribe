# Possible problems

Observed bugs and suspected problems in the Anastasia workbook sheets and pipeline output that are
not resolved yet. Fixed bugs are listed at the end for reference. Started 2026-12-15 (songs 16-20);
open items from the songs 9-15 run (s9-15, 2026-12-13) are carried over.

## Pipeline: open

| # | Where | Problem | Evidence |
|---|---|---|---|
| P1 | singer labels (`text.parse_label`) | A label in brackets that starts with a digit, "(3 CHILDREN:)", is probably not read as a singer label. | Song 20 bars 39-43: the children share the Tsarina's staff. Their notes may end up in the Tsarina part. |
| P2 | singer labels | A label split over two lines, "LILY" / "+ALL:", may not be read as one label. | Song 18 bar 99. The `Lily+All` singer group may never be used. |
| P3 | singer labels | Labels with a comma ("ANYA, DMITRY:") are not parsed by `text.parse_label`. | Songs 11-13 (from s9-15). |
| P4 | bar alignment | The repeated "Safety" vamp (bars 25-26, with repeat signs) gives one extra bar. | Song 18 Bass and Reed 3: 195 bars instead of 194. The log says "1 extra bar(s) read" around printed bar 26. |
| P5 | bar alignment | Extra bars are read on page 1 and kept, so the part ends up one bar long. | Song 16 Violin 2: 32 instead of 31 (output is 3 bars ahead by bar 29; 2 rest bars dropped at the end). |
| P6 | bar alignment | One extra bar in two parts. | Song 19 Violin 2 and Keyboard 2: 149 instead of 148. |
| P7 | bar alignment | Bar-count misreads in the songs 9-15 run. | 11 Violin 1 (58, expected 57), 12 Reed 2 (256, expected 255), 14 Keyboard 1/2 (143, expected 142), 15 all parts 185 but some bars have the wrong length. |
| P8 | lettered bars before bar 1 | Song 19's printed intro bars A-D are encoded as letters `0A-D` ("0A:" in the time and key rows). The output bar count is right, but it is untested whether the bar-number OCR reads the printed "A"-"D" labels in the parts. | Song 19. |
| P9 | MuseScore export | MuseScore reports different bar counts or lengths between parts and pads them; the file is saved with `-f`. | `combined.mscz` of songs 16, 17, 18, 19 (s16-20). Song 17 has the same bar count in every part, so the difference there is in bar lengths. |
| P10 | MuseScore export | MuseScore exits with code 5 on song 12; the `-f` file is complete. | Song 12 `combined.mscz` (s9-15). |
| P11 | homr | homr finds no noteheads in some crops ("No noteheads or clefs found"); Audiveris bars are used instead. | e.g. song 18 Violin 1 page 2 system 1, song 18 Drums page 1 system 3. |
| P12 | Keyboard 1 book runs | Two book-level Keyboard 1 failures fell back to per-sheet runs. | s9-15 run log. |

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

## Verification gaps

- The Codex check of sheets 16-20 (gpt-6.1-terra, medium effort) was partial. It skipped most part-book page ranges, Reed 2/3 instruments and keys. Those were checked by hand (page-header OCR of all 13 books, page-number continuity, every piano-reduction page), but not by a second reader.
- Songs 9-15: the Codex check stopped at the usage limit, so it is also partial.

## Fixed (2026-12-15, not yet committed)

- `omrbench/pipeline/bars.py` `restaff`: a clef change's staff number was converted twice, which raised `KeyError` when staves are renumbered (song 20 Keyboard 1 crashed). Test: `tests/test_pipeline_restaff.py`.
- `omrbench/pipeline/engine.py`: any time-row entry at bar 0 counted as a pickup, including lettered `0A:`, which added one bar to every part of song 19. Now only a plain `0:` counts. Test: `tests/test_song_settings.py::test_lettered_bars_before_bar_one`.
