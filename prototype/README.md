# RECIST 1.1 assistant: first prototype

A first working pass through the whole task for the RECIST-Assistant challenge: two CT scans of one patient
(baseline and follow-up) go in, a draft RECIST 1.1 target-lesion assessment comes out for a physician to check.

**Status: prototype.** It was built quickly to see the whole path work on real data. It has checks but no
test suite, and it has not been reviewed. Everything it outputs is a draft, not a diagnosis.

**Installing and running it:** [DEPLOY.md](DEPLOY.md), step by step. Own code is MIT ([LICENSE](LICENSE)); the
models it calls are Apache-2.0 and MIT (see "Models and licenses").

![The review page: baseline and follow-up scan side by side, the comparison findings, the draft category and the lesion list](pictures/review_page.png)

![The Alignment tab: the two skeletons seen from the front and from the side, the verdict, and the lines of the slices that are open](pictures/alignment_tab.png)

The page in the light theme, in Russian, in Spanish, and the Alignment tab in Chinese:
[light](pictures/light_theme.png) · [Русский](pictures/russian.png) · [Español](pictures/spanish_light.png) ·
[中文](pictures/chinese_alignment_tab.png). The scans in the pictures are from the challenge's dataset
(Rojas-Pizarro et al., Zenodo, doi 10.5281/zenodo.17788162, CC-BY-4.0).

## What it does

1. Loads each scan from a NIfTI file, a DICOM folder or a DICOM zip.
2. Checks whether the two scans can be compared (slice thickness, pixel size, field of view, scan range).
3. Aligns the follow-up scan to the baseline scan (rigid, then deformable). Alignment is used to find and
   match lesions and to build subtraction maps. No measurement is taken on a warped image.
4. Proposes lesions with published open models: liver lesions and lung nodules (TotalSegmentator).
   Anything else, lymph nodes included, the physician adds by drawing a box on one slice (SegVol outlines it).
5. Matches lesions between the two scans, including splits and merges. A baseline lesion with no counterpart is
   looked for at follow-up by carrying a click through the alignment; what it finds is a proposal to accept or reject.
6. Measures each lesion on its own scan: volume, longest diameter in an axial slice, perpendicular short axis.
7. Suggests targets (at most five, two per organ), sums the diameters and drafts the category (CR, PR, SD, PD, NE).
8. Lists follow-up lesions with no baseline counterpart as new-lesion candidates and builds two subtraction maps.
9. Shows it all on a local review page where the physician edits, confirms targets and exports a PDF report.

The work is done in stages (load a scan, align the pair, find lesions), so the page can load one scan per panel
and show what is known so far. The alignment always comes with a verdict (lined up / not sure / probably not
lined up). If its first try scores below "lined up" the tool tries once more by itself, from where the two
skeletons match best, and keeps the better result. The physician can overrule it on the "Alignment" tab: the page
shows both skeletons overlaid, and the follow-up one can be dragged onto the baseline one. The position the
physician sets is kept: the tool may shift it by at most 10 mm and straighten it by at most 10 degrees to fit
the bones (aligning soft tissue may move the skeleton as a whole at most 5 mm more), says what it did, and
offers anything further only as a suggestion. It then says how well the result
fits compared with the automatic alignment and matches the lesions again while keeping everything the physician
set by hand.

## Run it

Install it first: [DEPLOY.md](DEPLOY.md). Then, from the `prototype/` folder:

```
# build a case (about 2 minutes with the models; --region picks the proposal models)
.venv/bin/python -m recist_assistant.cli run --baseline <scan> --followup <scan> --case <name> --region abdomen|thorax|both

# open the review page: http://127.0.0.1:8765
.venv/bin/python -m recist_assistant.cli serve

# write the PDF again (--lang en|es|ru|zh), or confirm targets without the page
.venv/bin/python -m recist_assistant.cli report <name> --lang en
.venv/bin/python -m recist_assistant.cli confirm <name> --physician "<name>"
```

`--slice-thickness B F` gives the slice thickness for NIfTI input, which does not carry it. With
`--baseline-mask/--followup-mask` (and `--*-names`) existing outlines are used and no model is run.
`--preset` lists the case under Examples.

### On the review page

- **Your own scans:** each panel has "Load scan...": choose a NIfTI file, a zip of DICOM files, the DICOM files
  or folder of one series, drop them on the panel, or type a path on this computer. "New case" starts empty.
  The prepared cases are listed as Examples and are never overwritten: loading a scan into one of their panels
  starts a new case that keeps the other panel's scan. As soon as both scans are there the pair is aligned and
  "Can the two scans be compared?" (open by default) is filled in; "Find lesions" is then one click.
- **Can the two scans be compared?** The heading carries the answer in words: "no problems found", "2 notes",
  "1 warning, 1 note", and next to it what the tool did not look at ("not checked: contrast phase"), which is
  not counted as a note because it is true of every pair. In the list, what needs a look comes first: each
  such line starts with the word Note or Warning and has a second line saying what it means for the read, with
  a link to the Alignment tab where that tab shows it. What was checked and is fine follows as one line that
  names the things ("Checked and fine (6): slice thickness, ..."); a click shows the values, and with nothing
  above it the values are shown from the start. A click on the count opens the list if it was folded and
  lights up the lines it counts; only the heading text folds the list away.
- **Looking:** wheel = slices (Shift: five at a time), Ctrl+wheel = zoom at the cursor, drag = move,
  right-drag = brightness and contrast, slider under each scan, arrow keys and PageUp/PageDown. Both panels
  show the same scale in millimetres. The scan is sent to the browser once, in blocks starting at the slice
  being looked at, and slices are drawn there, so scrolling does not wait for the server.
- **Undo and Redo:** two buttons at the right of the tab row, and Ctrl+Z / Ctrl+Shift+Z (or Ctrl+Y). Undo takes
  back the last change to the case, whatever it was: a deleted lesion, a changed target or status, an outline
  drawn with a box, a diameter drawn by hand, a match made or broken by hand, a confirmation, a search for
  lesions, a new alignment. The button's tooltip says what it would undo ("Undo: delete L3"), the page says
  what was undone, and a lesion that comes back is selected. Up to 30 steps are kept per case (3 of them may
  be alignments, whose files are large); they survive closing the page and restarting the server. Loading
  another scan into a case starts a new history. A move on the Alignment tab that was not applied yet is what
  Undo takes back first. The case's list of events is never shortened: it shows the change and then that it
  was undone.
- **What the marks mean:** a line above the scans says in words what is drawn on them: the outline colours
  (target, other lesion, to check, new at follow-up, selected), the two diameter lines (longest diameter, short
  axis) and the blue cross. A lesion's label on the scan gives its name and diameter with the unit
  ("L1  44.1 mm"). The line under each scan is written out ("Slice 127 of 167 · zoom 3.0× · window 400,
  level 40 · under the pointer: 163 HU") and explains window, level and HU when pointed at. In the side panel the
  draft category carries its name ("PR partial response"), the sums are a sentence, every column has a word for
  a heading, and "Mouse and keys" unfolds the help.
- **Light or dark:** the switch "Dark | Light" in the header; the scans stay on black in both. The choice is
  remembered in the browser.
- **Language:** English, Español, Русский, 中文 in the header, remembered in the browser (first visit: the
  browser's language if it is one of the four). Everything the page says is translated, including what the
  server writes: the comparison findings, the reason for the category, how a lesion was matched, progress and
  the errors a user can cause. The PDF report is written in the language the page is in. See "Languages" below
  for what stays in English.
- **The follow-up scan fitted to the baseline slice:** the switch "Baseline | Follow-up, fitted" on the baseline
  picture (key F) shows, in place of the baseline slice, the follow-up scan reshaped by the alignment to that
  slice, so the two can be flicked between on the spot. It is for looking only (a note on the picture says so);
  picking up the ruler or a diameter's end brings the baseline scan back.
- **What changed:** the switch "Changes since baseline: Off | Image | Lesions" on the baseline panel (key S)
  colours the baseline scan by the image subtraction or by the lesion-outline comparison, with a colour key.
- **Alignment:** the area with the scans has two tabs, "Scans" and "Alignment". The Alignment tab carries the
  verdict ("lined up", "not sure" or "probably not lined up"); in the last two cases a bar above the scans says
  so too, and after a failed alignment the tab opens by itself. It shows two pictures, the skeletons of both
  scans seen from the front and from the side: baseline magenta, follow-up green, white where they are in the
  same place, with a dashed frame for where each scan begins and ends. If the green skeleton is not on the
  magenta one, drag it there in either picture (arrow keys nudge by 2 mm). The page then shows "Preview" with
  **Apply** and **Cancel** right under the verdict; nothing changes until Apply.
  - Two lines across each picture mark the slices that are open on the Scans tab, one for each scan in that
    scan's colour, with the slice number. The mouse wheel over a picture (or PageUp/PageDown) moves them, as it
    moves through the slices on the Scans tab, and a click on a lesion in the list takes them to that lesion.
  - The two lines are not always at the same height, and the page says why. The pictures show bones. "Scroll
    together" by default follows the soft tissue at the place the scans were paired at (see "Scrolling together"
    below), and where the organs sit
    higher or lower against the skeleton than at baseline the follow-up line is that much higher or lower and
    says so: "slice 160: soft tissue is 22 mm higher here". In the patient 7 example that is 25 mm at the top
    of the scan and nothing in the pelvis; the sentence under the verdict and a line in the comparison panel
    ("Organs against bones") give the figure for the pair. The switch "Scroll together: Off | Soft tissue |
    Bones" is repeated next to the legend: on Bones the two lines fall together. Where the follow-up scan does
    not reach the level of the baseline slice its line is dashed and says "the follow-up scan ends here".
    The browser check `ui/check_page.py pairing` writes screenshots of both settings to `checks/out/ui/`.
  - What Apply does with your position: it is kept. To fit the bones the tool may shift it by at most 10 mm
    (measured at the middle of the skeleton; less than half the distance between two vertebrae, so it cannot
    hop to the next one) and turn it by at most 10 degrees (a drag cannot turn). Both are measured on the part
    of the skeleton that both scans show. Aligning soft tissue may then move the skeleton as a whole by at
    most 5 mm more (ribs that moved with breathing do not count; the measure is the quarter of the skeleton
    that moved least); if it would move it further, that step is left out. The page says what was done ("the
    tool shifted it 6 mm"), and **Use exactly my position** takes even that out.
  - If the bones would fit better further away, the position stays exactly where you put it and the page says
    "The tool would shift it N mm from there" with **Show me**, which previews it; Apply or Cancel as for your
    own move.
  - **Reset to automatic** goes back to the automatic alignment. Under "Advanced": whether the tool may adjust
    a position you set, whether soft tissue is aligned as well, and the figure the verdict is taken from
    (how much of the bone of one scan has bone of the other within 3 mm).
    **Align again**, also there, computes the alignment once more with the same settings: for a case that
    was aligned by an earlier version of the tool. It matches the lesions again as well, so a lesion you drew
    by hand may be joined with one the tool found; Undo brings the earlier alignment and matching back.
  The browser check `ui/check_page.py align` writes screenshots to `checks/out/ui/`.
- **Scrolling together:** the switch "Scroll together: Off | Soft tissue | Bones" in the toolbar (key L
  switches it off and back on). Which follow-up slice belongs to a baseline slice depends on the place in the
  picture (within one baseline slice of the patient 7 example the answer runs over 11 slices), so the page pairs
  the two scans at one place: **the place under the mouse pointer**, or the middle of what the panel shows when
  the pointer is not over the patient (on the air beside the patient, on the toolbar, on the slider).
  - Soft tissue (the default): the other scan follows to the slice where the whole alignment puts that place.
    With the pointer on the liver the other panel shows the same part of the liver; with the pointer on the
    spine, the same vertebra.
  - Bones: the place is carried over by the rigid part of the alignment alone. When the breath was held at a
    different depth the organs are then at different levels in the two panels, by as much as they moved.
  - Off: each scan scrolls on its own and the panel still offers "aligned slice N - go".
  - **The blue cross** in the other scan marks the place under the pointer, where the alignment puts it. Moving
    the pointer scrolls nothing. Where the place lies on another slice than the one shown, the cross is dashed
    and says "this place is on slice N: click to show it"; a click on the place (not a drag) then brings the
    other scan to that slice and leaves this one where it is. With Off the cross is still shown and a click
    moves nothing.
  - The page looks places up in a table of the alignment that the server sends once per alignment (about 15 MB
    per direction, on the alignment's own 3 mm grid, so it gives what the alignment itself gives to 0.05 mm),
    so scrolling asks the server nothing.
  A click on a lesion shows that lesion in both panels whatever the switch says.
- **Lesions:** click a lesion or its row; "Draw box" adds one; "Accept outline", "Disappeared", "Too small to
  measure", "Outline again with a box", "Measure by hand", "Same lesion as...", "Not the same lesion" and
  "Delete lesion" act on the selected one. The tick in the first column makes a lesion a target; the tool ticks its own suggestion and never changes a tick the physician set.
- **Measuring by hand:** every diameter of the selected lesion has a round end on each side; drag an end and the
  line is yours. "Measure by hand" (key M) draws a new line for the selected lesion on either scan: its longest
  diameter, or the short axis for a node. "Ruler" in the toolbar draws a line where there is no lesion yet: a
  new lesion that has no outline, only your diameter; on the follow-up scan a dashed marker then shows where the
  alignment puts that line ("measure here"), and dragging its ends measures the lesion there. No model runs for
  any of this, so a whole read can be done by hand. A diameter drawn by hand is used instead of the tool's in
  the sum and the category, has a small bar across each end on the scan, a pencil mark in the list (hover: what
  the tool's outline gave) and a "*" with a footnote in the report. "Back to the tool's measurement" drops it.
  The tool does not comment on how your line compares with its own in size. It only guards against slips: a
  line under 2 mm is ignored, and a line drawn more than 10 mm from the selected lesion's outline gets a hint
  that it may belong to another lesion.
  The browser check `ui/check_page.py measure` writes screenshots to `checks/out/ui/`.

## Languages

The page, the sentences the engine writes and the PDF report exist in English, Spanish, Russian and Chinese
(simplified): one file per language in `recist_assistant/locales/`, English being the reference and the fallback.

- **What is translated:** every text of the page; what the engine says about a case (the comparison findings,
  the reason for the draft category, what is wrong with a choice of targets, how a lesion was matched, the
  alignment's notes, progress, the errors a user can cause); the PDF report, which is written in the language
  the page is in (from the command line: `recist-assistant report <case> --lang ru`).
- **How:** the engine does not write sentences itself. It names a sentence in the language file and gives its
  values (`i18n.M("compat.range.text", pct="78")`); the case keeps both the English sentence and the name with
  its values (`text` and `text_m`, `reason` and `reason_m`, `match_how` and `match_how_m`, ...). So English and
  the translations are made from the same files, a case built in one language reads correctly in another, and
  a program that reads `case.json` or an error reply still finds the English sentence where it was. Counts use
  each language's own forms (Russian: 1 замечание, 2 замечания, 5 замечаний).
- **Cases stored before 2026-12-25:** findings and reasons are worded again from the case's figures when the
  case is opened. Stored match notes and alignment notes are recognised from their English wording
  (`i18n.back`); where a note has another phrase inside it ("shifted it 6 mm and turned it 2 degrees"), that
  inner phrase stays English until the pair is aligned again.
- **What stays in English, or as typed:** what is data (case names, the physician's name, values from DICOM
  headers, an organ name the tool does not know: the organs it knows are translated, and a name typed in the
  page's language is stored under the tool's own name, so "печень", "hígado" and "liver" count as one organ);
  names of models and licences; the server log; what a library reports when something fails inside it; a
  handful of errors only a program can cause ("bad region"); the command line. Numbers are written with a
  decimal point in every language.
- **The PDF needs a font that has the language's letters.** English and Spanish use the PDF's built-in
  Helvetica. For Russian the report embeds DejaVu Sans (or Liberation Sans), for Chinese Droid Sans Fallback,
  looked for in the usual places of a Linux system; Latin letters and digits inside Chinese text are set in
  Helvetica, because that Chinese font has none. Elsewhere, name a TrueType file as `"report_font"` (and
  `"report_font_bold"`) in `config.json`. If no font is found the report is written in English and says why.
- **How good the translations are:** they were written by the model: one translator per language, working
  from the English file, a RECIST glossary and the rules for how the sentences are put together. They are
  checked by machine for completeness (`checks/check_locales.py`) and in the browser for fit and for English
  left over (`checks/ui/check_labels.py languages`). **No radiologist who speaks the language has read them.**
- **Another language:** copy `en.json` to `<code>.json`, translate, set `lang.name` and `lang.script` (latin,
  cyrillic or han), add the language's count forms to `FORMS` in `checks/check_locales.py` and `_FORMS` in
  `i18n.py`, and run the two checks.

## Layout

| Path | What |
|---|---|
| `recist_assistant/io.py` | loading NIfTI and DICOM into one internal form (LPS orientation, Hounsfield units) |
| `recist_assistant/register.py` | alignment: rigid on bone, then demons; matched bone that the demons step carries further than 10 mm is put back; the tool's own second try; a position set by dragging and how far the tool may move it; marked places; bone-overlap quality score; skeleton pictures; the table of where each place of one scan lies in the other |
| `recist_assistant/lesions.py` | lesion instances and baseline-to-follow-up matching |
| `recist_assistant/measure.py` | volume and diameters |
| `recist_assistant/rules.py` | RECIST 1.1 rules |
| `recist_assistant/pipeline.py` | the stages (scan, alignment, lesions), the case file, and the physician's edits, including diameters drawn by hand |
| `recist_assistant/history.py` | undo and redo: copies of the files a change can alter, kept in `cases/<name>/history/` |
| `recist_assistant/report.py`, `render.py` | PDF report and slice pictures |
| `recist_assistant/app.py`, `static/index.html` | local review page (binds to 127.0.0.1 only; refuses requests from other hosts or sites) |
| `recist_assistant/i18n.py`, `locales/en.json`, `es.json`, `ru.json`, `zh.json` | every text of the page and the report, one file per language; the sentences the engine writes are made from the same files (`i18n.M`), so English and the translations cannot drift apart. Another language: add `locales/<lang>.json` and run `checks/check_locales.py` |
| `workers/` | model programs; each runs in its own Python environment and talks through files |
| `checks/` | scripts that measure the pieces against the HCUCH dataset, with results in `checks/out/` (`*_train*` from the 14 training patients, `*_test_final*` from the one run on the 8 test patients) |
| `checks/ui/` | checks that drive the page in a real browser (Playwright in `.venv_test`, Apache-2.0, development only, uses the system Chromium) |
| `cases/<name>/` | one folder per case: `case.json` (the record), scans, outlines, alignment, maps, `report.pdf`. Not in the repository |
| `DEPLOY.md`, `config.example.json`, `requirements.txt`, `workers/requirements-*.txt` | installing and running: the guide, the settings to copy, and the packages of the three environments |
| `pictures/` | the screenshots shown at the top of this file |

The engine imports no model code. `config.json` (copied from `config.example.json`) says where the worker
environments and weights are; [DEPLOY.md](DEPLOY.md) sets them up. Other settings it takes: `"name_bones": false` skips
naming the bones (the alignment then falls back to the 10 mm rule, see "Known weaknesses"); `"report_font"`
and `"report_font_bold"` name the TrueType files the PDF uses for a language Helvetica cannot write.

The server reads the page and the language files once, when it starts, so that a page is never served half
changed while a file is being edited; restart it to see a change, or start it with `RECIST_ASSISTANT_DEV=1`
to have them read again on every request.

## Models and licenses

| Model | Used for | License | Note |
|---|---|---|---|
| TotalSegmentator `liver_lesions` | liver lesion proposals | Apache-2.0 | not MIT/BSD; training data CC-BY-4.0 |
| TotalSegmentator `lung_nodules` | lung nodule proposals | Apache-2.0 | not MIT/BSD; no paper of its own, training data partly undisclosed |
| TotalSegmentator `total`, fast (3 mm) | names the bones of each scan so the alignment can line up the skeleton apart from the organs (about 35 s per scan the first time, kept in the case folder; `"name_bones": false` in `config.json` switches it off) | Apache-2.0 | not MIT/BSD; published: Wasserthal et al., Radiology: Artificial Intelligence 2023 |
| SegVol | outline from a physician's box or a carried-over click | MIT | trained on public datasets that include non-commercial ones |

Own code: MIT ([LICENSE](LICENSE)). It uses SimpleITK (Apache-2.0), NumPy/SciPy (BSD), pydicom (MIT),
ReportLab (BSD), FastAPI (MIT), uvicorn (BSD) and Pillow (MIT-CMU).

The two worker environments bring more, as declared by the installed packages: TotalSegmentator, nnU-Net
(`nnunetv2` and its helper packages), MONAI, transformers, huggingface-hub, tokenizers and safetensors are
Apache-2.0; PyTorch is BSD-3-Clause; einops and nibabel are MIT. **Not open source:** on a machine with an
NVIDIA card, PyTorch installs NVIDIA's CUDA libraries (the `nvidia-*` packages), which are proprietary (free
to use). The engine and the page do not use them; the two models do.

Nothing is sent off this machine: TotalSegmentator's usage statistics are switched off and the worker refuses
to run if they are on; the model libraries are set to offline mode. A whole case was built with the network
switched off ([DEPLOY.md](DEPLOY.md), sections 3 and 5.5; section 3 also says what the browser keeps).

## Demo cases

Built by `checks/build_demo_cases.sh` from HCUCH training patients (2 to 3 minutes each, of which the proposal
models take 100 to 130 s). "Radiologist" is the dataset's `recist_measurements.csv` for the same two dates.

| Case | Input | Unattended draft | Radiologist | Notes |
|---|---|---|---|---|
| `p008_abdomen` | NIfTI | PR, -52.9% | PR, -49.4% | one tool target is the radiologist's (33.1 -> 26.3 vs 36 -> 25 mm); the other is a different liver lesion; the node target is not proposed |
| `p007_abdomen_dicom` | DICOM zips | PD, +46.1% | PD, +26.3% | both tool targets are the radiologist's (23.0 -> 36.3 vs 24 -> 35; 28.6 -> 39.0 vs 33 -> 37 mm) |
| `p012_thorax` | NIfTI | SD, -12.7% | SD, +5.6% | 97 lesions; the tool picked other lesions as targets; the radiologist's two were tracked as 22.4 -> 20.3 (21 -> 21) and 14.2 -> 15.8 (15 -> 17) |
| `p016_thorax` | NIfTI | PR, -42.0% | SD, -20.3% | **wrong**: a false detection was suggested as a target and a 39 mm target was missed at baseline |
| `p016_thorax_reviewed` | | SD, -17.5% | SD, -20.3% | after a simulated review: false target deselected, missed target added with one box (38.6 -> 31.0 vs 39 -> 30 mm) |
| `p008_abdomen_reviewed` | | PR, -53.8% | PR, -49.4% | after a simulated review: node added with a box (20.9 vs 20 mm); its carried-over outline (6.2 mm) was rejected and redrawn (8.95 vs 9 mm) |

`p008_abdomen` was edited by hand on the page on 2026-12-24 (a box added, its targets unticked), so it shows no
draft category now; `checks/build_demo_cases.sh` rebuilds the unattended examples from scratch.

The simulated reviews (`checks/simulate_physician.py`) drive the review server's API and place boxes from the
dataset's hand-drawn outlines. They show the correction path works; they are not a physician's review.

The DICOM zips are written from the dataset's NIfTI volumes for testing by `checks/make_test_dicom.py` (into
`prototype/data/derived_dicom/`); they are not scanner exports. The demo cases themselves are not in
the repository, because they contain the scans: [DEPLOY.md](DEPLOY.md), section 12, says how to build them.

## What was measured

All on HCUCH (22 patients; 23 pairs share at least one tracked target; 49 tracked target rows, 32 from the 14
training patients and 17 from the 8 test patients). Scripts in `checks/`, results in `checks/out/`.

| Check | Result |
|---|---|
| DICOM loading (`check_dicom.py`) | a DICOM folder and a DICOM zip load back identical to the NIfTI (largest difference 0 HU) |
| RECIST rules, diameters, matching (`check_rules.py`) | 24 known-answer checks pass |
| Diameters from hand-drawn outlines vs reported (`check_measure.py`, 82 rows) | metastases: mean +5.2 mm, 42 of 56 within 20%; nodes (short axis): mean -3.0 mm, 15 of 23 within 20% |
| Alignment (`check_register.py`) | distance between the aligned baseline centre and the follow-up centre of a target: median 2.5 mm, worst 9.7 mm, 37 of 49 within 5 mm (rigid only: median 6.7, worst 31.3); 2 to 4 s per pair |
| Matching on hand-drawn outlines (`check_match.py`) | 49 of 49 targets matched one to one. Before a 20% overlap threshold was added: 47 of 49 (two training rows were grouped with neighbours) |
| Scrolling on the page (`ui/measure_scroll.py`, 375-slice chest pair) | from a wheel notch to both panels showing the new slice: 3 ms (median, measured in the page) with no request to the server; before this change 81 ms and two picture requests per step. On a simulated 20 Mbit/s link, 40 fast notches used to leave the picture 10 s behind; now 0 s once the scan is in the browser (92 s for this pair at that speed, nearest slices first) and about 0.2 s per step in parts that have not arrived yet |
| Alignment verdict (`check_score_tolerant.py`, 19 training pairs; `align_snap_train_near.csv` and `align_drag_train_near.csv`, 155 simulated alignments) | the verdict is taken from the share of bone that has bone of the other scan within 3 mm. Pairs as the tool aligns them: 0.79 to 0.99; the same alignments moved on purpose by 15 mm or more: at most 0.72; by 20 mm or more: at most 0.66. Limits: lined up from 0.74, probably not lined up below 0.65. With these, all 19 pairs are called lined up, none of the 38 positions moved by 15 mm, and 110 of the 114 moved by 20 mm are called probably not lined up. Of 155 simulated alignments with outlined targets: 83 of the 84 with every target within 10 mm are called lined up, and all 39 with a target 20 mm or more off are called probably not lined up. The plain bone overlap used before (limits 0.50 and 0.40; `check_align_score.py`) did not separate: aligned chest pairs scored as low as 0.48 and positions moved by 15 mm as high as 0.51; it called 77 of the 84 lined up and 36 of the 39 probably not. The limits sit in a gap of 0.03 found on 19 pairs. The plain overlap still makes the engine's own comparisons (second try, refined against placed position), so those behave as before |
| The tool's own second try (`check_align_drag.py`) | pairs made hard on purpose (40% of the follow-up scan cut away, position information reset; 13 training pairs, 7 held-out test pairs run once). First try alone: a target more than 15 mm off in 3 of 13 training pairs (44 to 173 mm) and 2 of 7 test pairs (82 and 102 mm); none of the five was called "looks right". With the second try: 13 of 13 and 7 of 7 within 15 mm (worst 11.5 and 8.9 mm). On the original pairs the second try changed nothing for the worse (13 of 13 and 7 of 7 within 15 mm) |
| A position set by dragging (`check_align_snap.py`, 13 training pairs; not run on the test pairs) | same hard pairs. The drag is simulated: the right drag (taken from the alignment of the uncut pair) plus a deliberate miss. **6 mm off** (13 pairs): the tool adjusted all 13 within its limits (rigid step at most 9.8 mm and 6.1 degrees, soft-tissue step at most 4.0 mm more); soft tissue aligned in 13 of 13; every target within 9.4 mm of the radiologist's outline in 13 of 13 (median of the pairs' medians 2.9 mm); 12 "lined up", 1 "not sure". **12 mm off**: in 11 of 13 the position stayed exactly as placed (8 "probably not lined up", 3 "not sure") and the tool offered a suggestion; in 2 it was within the limits and adjusted. After taking the suggestion: all targets within 7.6 mm in 11 of 11, no further suggestion. **25 mm off**: stayed exactly as placed in 13 of 13 (shift 0.0 mm, turn 0.0 degrees), all 13 "probably not lined up", suggestion offered in 13 of 13; after taking it all targets within 9.4 mm in 13 of 13 (12 "lined up", 1 "not sure"), no further suggestion. Going to the follow-up scan and back through the two directions of the alignment returns a target to within 4.0 mm of where it started (median 1.1 mm, 39 alignments). Before this rule (`check_align_drag.py`, results in `checks/out/align_drag_train.csv`) the tool moved a position 25 mm off all the way back by itself, which is what the limits now forbid. No person did the dragging. Earlier versions of the rule and why each was dropped: `checks/out/align_snap_train_*.csv` and section 14.4 of the design notes |
| What the soft-tissue step does to the skeleton (`check_soft_step.py`, 13 training pairs) | on the part of the skeleton both scans show. In normal use (after the rigid step found its fit) the median move was up to 11.9 mm (patient 7, ribs moved with breathing), so the median cannot be the limit; the quarter of the skeleton that moved least moved at most 3.8 mm. With the rigid position held 12 mm / 25 mm off, where the step can only be undoing that position, that quarter moved at least 7.1 mm / 12.9 mm. The limit is 5 mm on that quarter. It was chosen from these 13 pairs and has not been checked on others |
| The tool's own second try after these changes (`check_align_drag.py` again, `checks/out/align_drag_train_after_review.csv`) | unchanged: original pairs 13 of 13 within 15 mm (worst 9.7 mm, no pair's worst target changed); hard pairs with the second try 13 of 13 (worst 11.6 mm, was 11.5), second try kept in 5 as before. Between the two runs one pair's worst target differed by 2.1 mm with no change to the code on that path; I did not find out why (the rigid step samples at random across threads) |
| **The alignment checks on the held-out test pairs, run once** (2026-12-25; 11 pairs of 6 patients, 3 of them chest; 7 with two or more outlined targets. What would count as passing was written down before the run; scored by `summarize_alignment_run.py`; every row in `checks/out/test_final_summary.txt`) | 14 of 14 lines passed. Verdict: all 7 pairs aligned with every target within 10 mm are called lined up (0.763 to 0.927; the 4 pairs without outlines too); of 154 positions moved on purpose by 15 mm or more none is called lined up (highest 0.700); all 132 moved by 20 mm or more are called probably not lined up. The old limits on the plain overlap called the two chest pairs of patient 30 "not sure" (0.484 and 0.489, targets 1.6 and 2.5 mm off) and 4 of the 22 positions moved by 15 mm "lined up". Second try: original pairs 7 of 7 and hard pairs 7 of 7 with all targets within 15 mm (worst 8.9 mm); the first try alone failed on 2 hard pairs (82 and 102 mm), both called probably not lined up. Placed position: 6 mm off, 7 of 7 adjusted within the limits, targets within 8.9 mm, called lined up in 6 of 7; 12 mm off, 7 of 7 kept exactly with a suggestion; 25 mm off, 7 of 7 kept exactly, called probably not lined up, with a suggestion; after taking a suggestion, targets within 8.9 mm in 14 of 14. Soft-tissue step: moved the least-moving quarter of the skeleton by 0.6 to 2.8 mm in normal use and by 6.0 mm or more when undoing a position 12 mm off (limit 5 mm). What this does not show: see "Known weaknesses" |
| Which follow-up slice belongs to a baseline slice (`check_slice_pairing.py`, 16 training pairs, 32 outlined targets) | two pairings, both taken at the middle of the picture: through the whole alignment (follows soft tissue; what "Scroll together" does by default) and through its rigid part (follows the bones). Distance along the body from the paired follow-up slice to the slice where the radiologist outlined the target: by soft tissue median 1.9 mm, within 5 mm in 28 of 32, worst 9.7 mm; by bones median 3.7 mm, within 5 mm in 21 of 32, worst 30.1 mm. Soft tissue closer by 2.5 mm or more in 14 targets, bones in 3. Through the whole alignment at the target itself, which is what the page does since 2026-12-25 when the pointer is on the lesion: median 1.2 mm, within 5 mm in 26 of 32, worst 6.4 mm (so closer in the middle and at the worst, not in every target). With bone held as described above all these figures are the same. How far apart the two pairings are: nowhere 5 mm in 7 of 16 pairs, somewhere 10 mm or more in 2 (patient 22: 10.6 mm; patient 7, the DICOM example: 25.2 mm, 5 mm or more on 78% of the slices) |
| Would lining up a chosen part help? (`check_align_part.py`, 32 targets in 16 training pairs; an experiment, nothing of it is in the tool) | after the rigid step the bone match differs along the body in every pair (best against worst 30 mm level: 0.14 to 0.59 apart; patient 7: 0.92 to 0.98 in the lower part, 0.60 to 0.86 in the upper). Fitting only the bones within 40 mm of a target's level: with the rigid step alone the target ends closer by 2 mm or more in 11, further in 3, the same in 18. With the deformable step on top it ends within 2 mm of the whole-scan result in 32 of 32 (median change 0.0 mm). On patient 7 the liver targets are 21 and 31 mm off after either rigid fit and 1.8 and 6.7 mm off after the deformable step |
| Bone carried along by the soft-tissue step (`check_hold_bones.py`, 19 training pairs, 32 outlined targets; one rigid and one soft-tissue run per pair, then three versions of the same field) | **nothing held** (the tool before): bone match after the soft-tissue step is worse than after the rigid step in 7 of 262 bands of 30 mm, in 3 pairs (worst: 0.50 against 0.74). **Matched bone held where it is carried further than 10 mm** (the tool now): 4 of 262 bands in 3 pairs; something is held in 9 of 19 pairs, at most 12% of the compact bone; mean difference in bone between the scans better by more than 1 HU in 3 pairs (-10.7, -2.4, -1.3), worse in 2 (+4.0, +1.6). **All matched bone held** (tried, not kept): 1 of 262 bands, but the difference in bone worse in 13 of 19 pairs, by up to 32 HU. Targets: 32 of 32 end at the same distance from the radiologist's outline in all three (median 2.0 mm, worst 9.7 mm; largest change 0.0 mm). The rule only applies when the soft-tissue step moved the skeleton as a whole by 5 mm or less: so in 19 of 19 pairs (largest 3.6 mm). Other distances and a local test of how well the rigid step fitted were tried on the same pairs and did not separate better (`checks/out/hold_bones_threshold_train.csv`, `hold_bones_local_train.csv`). Training pairs only. |
| The four alignment checks again with that rule in the tool (`check_score_tolerant.py`, `check_align_drag.py`, `check_align_snap.py`, `check_soft_step.py` on the training pairs, scored by `summarize_alignment_run.py` against the same 14 lines that were fixed for the test run; `checks/out/hold_train_summary.txt`) | 14 of 14 lines pass. 19 of 19 aligned pairs called lined up; moved 15 mm or more: 0 of 266 called lined up; hard pairs after the second try: 13 of 13 with every target within 15 mm; placed 6 mm off: 13 of 13 adjusted and lined up; placed 25 mm off: 13 of 13 kept exactly, flagged, with a suggestion; the soft-tissue step in normal use moves the skeleton as a whole by at most 3.1 mm. Training pairs only: the test pairs are not used a second time. |
| The skeleton aligned on its own (`check_bone_layer.py train`, 19 training pairs, 262 levels of 30 mm, 32 outlined targets; bones named by TotalSegmentator `total` on the full-size scans, masks made by `make_bone_masks.py`; **training pairs only, no held-out figure**) | soft-tissue step alone / the 10 mm rule above / bones aligned on their own. Levels where the named bones match worse than after the rigid step: 18 / 18 / 1. Vertebrae lying on the same vertebra: 0.789 / 0.795 / 0.829 (rigid 0.738). Ribs on the same rib: 0.543 / 0.554 / 0.604 (rigid 0.408). **Worse:** ribs lying on a neighbouring rib 0.014 / 0.015 / 0.025, all of it from the two patient 7 pairs. Difference between the scans inside bone 122.3 / 121.8 / 116.3 HU. Organs and all 32 targets where they were. Details and what is left under "Known weaknesses" |
| The table the page looks places up in (`check_point_map.py`, the patient 7 example after re-alignment; about 1,350 places per row against the alignment itself) | nodes every 3 mm (what the page gets, 16 MB and 14 MB for the two directions, made in 0.6 s): 95% within 0.05 mm, in bone worst 0.1 mm; one place of 1,330 at the edge of the scan 16 mm off. Coarser tables smear the field at held bone: nodes every 6 mm put 8.5% of bone places more than one slice off, every 18 mm 14% (and 3% of all places in the patient). |
| Undo and redo, engine (`check_undo.py`, through the server on a copy of an example) | 30 of 30: a deleted lesion comes back with the same record and the same outlines pixel for pixel, and with it the sum, the category and the confirmation; three changes are undone in reverse order; a new change ends Redo; a line drawn by hand goes and comes back; a change that fails adds nothing; an undone alignment is the earlier one byte for byte (0.7 s, nothing computed) with the lesions matched as before; the list of events keeps the change and the undo |
| Marked places (`check_align_hints.py`; in the engine and the API, no longer on the page) | same hard pairs: with one "same level" hint 13 of 13 training pairs within 15 mm (worst 8.2 mm), with one "same place" hint 13 of 13 (worst 7.7 mm); held-out test 7 of 7 for both (worst 9.0 mm) |
| Installing by the guide (`DEPLOY.md`, followed as written from a fresh clone on one machine, 2026-12-25) | the three environments, both sets of weights and the settings file as the guide gives them. The four demo cases and the two reviewed copies built there give the figures of the table above (PR -52.9%, PD +46.1%, SD -12.7%, PR -42.0%; reviewed: SD -17.5%, PR -53.8%). A chest case built with the network switched off for the process gave the same result as with it. Six installation mistakes made on purpose each gave the message the guide lists. Not tried: starting through systemd, an SSH tunnel end to end, another operating system, a machine without a graphics card; the Python packages came from a local download cache, the model weights were downloaded |
| The page driven by a real browser (`ui/check_page.py`; last run 2026-12-25 in that fresh installation, on a second server, started just before, with its own copies of the examples) | view: 37 of 37 checks (while the change colours of a slice are on their way the panel says it is loading, and no longer when they are there; the comparison list: "no problems found" in words with what was not checked named beside it, that line apart in the list, the fine things shown in full when nothing is above them, a click on the count leaves the list open and opens it when it was folded; wheel, keys, slider, zoom at the cursor, moving, brightness, selecting, overlays, scrolling apart, opening the Alignment tab, the slice lines on the skeleton pictures: at the right height for the first and last slice of each scan, moved by the wheel, moved by a click on a lesion). pairing: 28 of 28, on the patient 7 example (the comparison list: the count reads "2 notes", the two notes come first with the word Note and a line saying what they mean, a click on the count lights them up, the list takes 289 of the side panel's 960 pixels and leaves the lesions 209, the fine things are one line that a click unfolds and that stays unfolded, the note about organs and bones links to the Alignment tab; the three-way "Scroll together" switch on both tabs; following soft tissue the lines are up to 25 mm apart and the follow-up line says how far and which way, the same distance as between the lines in the picture; on Bones the lines fall together at seven levels and the wheel keeps them together on both tabs; the dashed line where the follow-up scan ends; Off and key L; a lesion click shows the lesion in both scans whatever the switch says). point: 15 of 15, on a re-aligned copy of the patient 7 example (the table of places against the alignment itself at 470 places: 95% within 0.05 mm; two places on baseline slice 174 that belong to follow-up slices 154 and 164, and the wheel takes the other scan to each; the blue cross where the alignment puts the place; moving the pointer scrolls nothing and turns the cross dashed with the slice named; a click on the place brings the other scan there and a drag does not; no cross and pairing at the middle with the pointer on the air beside the patient; the same from the follow-up scan; with the pointer on the spine the other scan goes to the slice the bones give, 151, and on the liver to 164; Bones; Off; the cross goes when the pointer leaves). On the stored example, aligned before bone was held, the spine check is left out: 14 of 14. fitted: 13 of 13, on the same copy (the switch "Baseline \| Follow-up, fitted" and key F; nothing of the reshaped scan fetched before it is asked for; the reshaped picture holds the follow-up's own values at the places the alignment gives and is closer to the baseline slice than the follow-up slice the page pairs with it; neither picture moves or changes size; the colours of "Changes since baseline" drawn over it; one scroll step under 50 ms; the ruler brings the baseline back, says why, and measures nothing by that press). undo: 26 of 26 ("Align again" under Advanced computes the alignment again and Undo brings the earlier one back; Undo and Redo buttons and their tooltips, a deleted lesion back with one click and selected, Ctrl+Z and Ctrl+Shift+Z, Ctrl+Z left alone inside a text field, a changed target tick, an applied alignment move undone in under a second with pictures and verdict as before, an unapplied move undone first). load: 20 of 20 (new case, NIfTI by path, NIfTI upload, DICOM zip, 199 separate DICOM files, an unreadable file refused, examples left unchanged). align: 32 of 32 (the Alignment tab and its plain button names, what to do written right under the verdict, help text for the tab, the same words in the comparison box, skeleton pictures, dragging with the mouse in both pictures, arrow keys, a move kept while looking at the scans, Cancel, a position 100 mm off applied and left where it was put, the tab opening by itself, a position 14 mm short kept as placed with the rest offered as a suggestion, "Show me" and applying it, a position 6 mm off adjusted within the limit, "Use exactly my position", "Reset to automatic", the soft-tissue switch, a pair that needs the second try). lesions: 18 of 18 (find lesions gives the same draft as the unattended run, boxes dragged with the mouse, matching by hand, re-aligning keeps the physician's decisions, confirm, PDF). measure: 44 of 44 (next two rows) |
| Labels, the light theme and the four languages on the page (`ui/check_labels.py`, on a copy of `p008_abdomen_reviewed`; last run 2026-12-25) | 66 of 66 checks (labels 20, theme 9, languages 37). labels: the key above the scans names every outline colour, the two diameter lines and the blue cross, in the colours they are drawn in; the label by a lesion has its unit; the line under a scan is written out and explains window, level and HU; the category has its name beside its letters; the sum line and the reason are sentences without "nadir"; every table heading is a word and explains itself; no button is a bare sign; the sentence beside the blue cross lies inside the picture. theme: a switch with two positions; in both themes and on both tabs every visible text has a contrast of 4.5 or more against what is behind it; the scans stay on black and the picture of the scan is the same pixel for pixel; the choice is kept. languages, each of Spanish, Russian and Chinese: nothing on either tab left in English and no text showing its key; the server's sentences, the words drawn on the scan and an error in that language (the reply keeps the English sentence); nothing cut off or overflowing, the toolbar groups unbroken, pictures level; readable in the light theme; the PDF in that language with its letters, the numbers and the Latin names readable and no heading broken in the middle of a word; then English reads as before. What it cannot check: whether a radiologist would use those words |
| The language files (`check_locales.py`) | Spanish 534 of 534 texts, Russian 552 of 552, Chinese 525 of 525 (the numbers differ because a count has two forms in English and Spanish, four in Russian, one in Chinese): every text present, the same `{values}` as in English, no text left identical to the English where it should differ, no stray spaces or line breaks |
| Old and new English wording of the engine's sentences (one comparison while the sentences were moved into the language file) | the findings of "Can the two scans be compared?", 608 of them over 13 stored cases and variants of them: 0 differ from what the engine wrote before. The reasons for the category were reworded on purpose (no "nadir", no "gone") and are covered by `check_rules.py`; match notes and alignment notes were not compared this way |
| Diameters drawn by hand, engine (`check_by_hand.py`, on a copy of `p008_abdomen_reviewed`) | 35 of 35: a line's length is its geometric length; it replaces the tool's diameter in the sum and the category (PR with 45.3 mm becomes SD with 79.4 mm when one target's follow-up line is drawn as long as at baseline) and nothing else changes; going back restores the tool's values exactly; for a node the line is the short axis; a lesion that is only a line can be a target, matched, separated, deleted, saved and reported; matching again after a new alignment keeps hand-drawn diameters; lines that are too short, outside the scan or not numbers are refused |
| Diameters drawn by hand, page (`ui/check_page.py measure`, real mouse) | on a copy of an example, 37 checks, among them that the two panels go on showing the same place after a line is drawn (the "measure here" marker lands at the same spot of the follow-up panel as the line has on the baseline panel, 0.889, 0.218 against 0.890, 0.219 of the panel; moving and scrolling afterwards keep the panels together; a line on the follow-up scan moves neither). The others: dragging an end of a diameter (the tool's 10.0 mm became 16.2 mm, the mouse was aimed at 16.2), the ruler for the selected lesion, the ruler for a new lesion, the "measure here" marker, marks in the list, going back, reload, and the two guards against slips (a line under 2 mm is ignored; a line drawn 52 mm from the selected lesion's outline is accepted with a hint that it may be another lesion). Then a whole read by hand on a new case with no model (7 checks): the dataset radiologist's three targets of patient 8 drawn with the mouse at the reported lengths, on both scans. Lines came out within 0.17 mm of the length aimed for; the page gave sum 89.2 -> 45.0 mm, -49.5 %, PR, against 89 -> 45 mm, -49.4 %, PR from the reported numbers. The marker was 5.5 to 7.1 mm in the slice and 2.5 to 5 mm along the body from the middle of the radiologist's follow-up outline (3 targets, one pair) |
| Carrying a target to follow-up (`check_propagate.py`) | follow-up diameter within 20% of the reported one: carried click 27 of 32 training rows (13 of 17 test), carried box 19 (8), outline warped by the alignment 14 (9); hand-drawn follow-up outlines 22 (13) |

Things these numbers do not cover: unattended target choice (4 pairs looked at, above), new-lesion candidates
(no ground truth was checked), a real physician using the page, real DICOM from a scanner, and any data other
than HCUCH. The test patients were included in the alignment, matching and carry-over checks; the one choice
made from those checks (click instead of box) is supported by the training rows alone.

## Known weaknesses seen so far

- The lung nodule model can miss a large mass (39 mm in `p016_thorax`) and can report a false one; the largest
  detections become suggested targets, so a false detection can drive the draft category.
- Where the proposal models split or join lesions differently on the two scans, the group is labelled
  split or merged and its diameters are summed. Merged groups are no longer suggested as targets.
- The outline model draws something wherever it is asked. Carried-over outlines are therefore proposals that
  do not count until accepted.
- Diameters come from outlines and run a few millimetres larger than the radiologist's calipers. A diameter
  can now be drawn by hand instead; the tool does not check such a line (that it is the longest, that a node's
  short axis is perpendicular to its long one, or that the slice is the one where the lesion is largest).
- Measuring by hand was driven by a scripted mouse that knew where to draw. No physician has used it, so
  whether the round ends are easy to grab and the marks easy to read is not known. The whole read by hand was
  done on one pair.
- A lesion measured only by hand has no outline: it has no volume, is absent from the "Lesions" change layer,
  and the tool does not match it by itself (the physician measures it on both scans, or matches two entries).
  The "measure here" marker is only as good as the alignment.
- In a new case, once the first lesion is added by hand or by box, "Find lesions automatically" is no longer
  offered (it would replace the list). Search first, then add what is missing.
- Lines can only be drawn on the axial slices shown; there are no other viewing planes.
- The alignment verdict is a single number: how much of the bone of one scan has bone of the other within
  3 mm. It looks at bones only, and its two limits (0.74 and 0.65) were chosen on 19 training pairs. What the
  one run on the test pairs showed about its edges:
  - Chest scans sit close to the limit: the three test chest pairs scored 0.763 to 0.777, and the cut-down
    version of one of them 0.731, which is "not sure" for an alignment whose targets are 1.7 mm off. Three
    chest pairs from two patients is all the chest evidence there is.
  - An alignment that is 10 mm off is often not noticed: 13 of 66 such positions on the test pairs and 12 of
    114 on the training pairs were called "lined up", all of them shifted along the body in abdomen scans.
  - The two chest pairs of test patient 30 are what the change was made for (their low plain scores were seen
    in an earlier run), so their now being called "lined up" is not independent evidence. The limits were not
    touched after the test run.
  - The test pairs are now used up for alignment questions: a further change to the score, the limits or the
    placed-position rule has no untouched pairs left to be checked on.
- Aligning the same pair twice does not give exactly the same result (the sampling seed is fixed, the work
  is spread over 12 threads): in 91 repeated alignments (`checks/out/align_drag_train_near.csv` against `align_drag_train_repeat.csv`) the score differed in 10, by at most 0.011, and the
  worst target distance by at most 3.4 mm. No verdict changed, but 0.011 is a third of the gap the limits sit
  in. Not fixed.
- The soft-tissue limit (5 mm) left 1 mm of room on a test chest pair: undoing a position 12 mm off moved the
  least-moving quarter of the skeleton by 6.0 mm there (training: 7.1 mm or more).
- The soft-tissue step drags bone along where an organ slid past it. On the patient 7 example the step brings
  the two liver targets from 21 and 31 mm off to 1.8 and 6.7 mm, and carries the spine and ribs at the top of
  the scan along with the liver, by up to 27 mm (a vertebra carried by its own height lies on the next one, so
  the pictures still look matched). Since 2026-12-25 the skeleton is therefore aligned on its own
  (`register._bone_layer`): TotalSegmentator's fast `total` model names the bones of both scans, a second
  deformable run that sees only those bones (density clipped to 200-800 HU, within 6 mm of named bone) starts
  from the rigid step, and inside the baseline's named bone its result replaces the soft-tissue one.
  `check_bone_layer.py` on the 19 training pairs (262 levels of 30 mm, 32 outlined targets; one rigid and one
  soft-tissue run per pair, then the versions compared on the same field, scored against TotalSegmentator's
  labels of the full-size scans): levels where the named bones match worse than after the rigid step: 18 with
  the soft-tissue step alone, 18 with the earlier rule, 1 now; better than rigid: 169, 169, 194. Vertebrae
  lying on the same vertebra: rigid 0.738, soft-tissue step 0.789, earlier rule 0.795, now 0.829; on another
  vertebra 0.020, 0.033, 0.029, 0.014. Ribs on the same rib 0.408, 0.543, 0.554, 0.604. Difference between
  the scans inside bone 165.0, 122.3, 121.8, 116.3 HU (better than the earlier rule on 17 of 19 pairs, none
  worse by more than 1 HU). Organs (0.903) and all 32 targets are where they were. What is left:
  - Ribs lying on a neighbouring rib went up, from 0.015 to 0.025 of rib over all pairs, and that comes from
    the two patient 7 pairs (0.12 to 0.18 and 0.14 to 0.26): a run that sees only bone still cannot tell a rib
    from its neighbour when the chest was at a different breath. Aligning each named bone to its namesake
    would fix that; it is not built.
  - One of the 262 levels is still worse than after the rigid step.
  - The settings (200-800 HU, 6 mm, two resolution levels) were tried on two training pairs and then checked
    on all 19. Nothing was run on the test pairs: they were spent on the earlier alignment run, so this rule
    has no held-out figure.
  - A skeleton taken from density alone (dense in both scans) was tried first and dropped: on chest scans with
    contrast it took in 77-94% of the heart and aorta.
  - The earlier rule (`register._hold_bones`: bone the rigid step had put on bone and the soft-tissue step
    carries further than 10 mm is put back) is still what happens when the bones cannot be named (no
    TotalSegmentator environment, `"name_bones": false`, or next to no bone found); its 10 mm is a reasoned
    limit, not a measured optimum.
  - The field has a jump at the edge of named bone, and soft tissue touching bone still carries the organ's
    displacement. The jump is meant (organs do slide past the ribs, and blending the two would bring the rib
    dragging back), but nobody has looked at those edges slice by slice. What to expect there, by reasoning
    and from a review of the method, not from looking: where an organ slid far, a narrow seam
    of torn or doubled tissue along ribs and spine in "Follow-up, fitted" and in the image subtraction; a
    lesion lying against bone (pleura, beside a vertebra) cut by the seam when its outline is carried over
    for matching; the blue cross jumping when the pointer crosses the edge of a bone. Diameters and volumes
    are not affected: they are measured on each scan as it is.
  - Naming the bones adds about 35 s per scan to the first alignment of a pair (both scans at once; 72 s in
    all for the patient 7 example against 24 s when the masks are already in the case folder) and uses about
    2 GB of the graphics card.
  - Examples aligned before the change keep their old alignment until "Align again" is pressed.
- Pairing the scans at the place under the pointer does not make the whole slice match. Organs do not move as
  one block: within baseline slice 174 of patient 7 the matching follow-up level runs from slice 153 to 164
  across the body. The page now shows the right slice for the place pointed at and marks that place; the rest
  of the picture can still be from another level, and no flat slice of the follow-up scan could be right
  everywhere. Showing the follow-up scan reshaped onto the baseline scan would do that, and is not offered,
  because lesions must be measured on the scan as it was taken. Other limits: with the pointer resting on a
  place by accident the pairing is for that place (the cross shows which); the test for "over the patient"
  counts the scanner table as patient; a place within 3 mm of the scan's edge can be looked up wrongly. The
  words "as a different depth of breathing does" are the usual cause, not something the tool has established
  for the pair.
- Lining up a part of the body chosen by the user is not in the tool. It was tried as an experiment (see the
  table above): it changes which bones fit, and with the soft-tissue step on it does not change where lesions
  are looked for.
- Undo keeps whole copies of the case's files, so a step that changed the alignment costs about 150 MB on
  disk; only the last 3 such steps and the last 30 steps in all are kept. Loading another scan into a case
  empties the history. Deleting a lesion still asks "are you sure" although it can now be undone.
- Bones lined up does not mean organs lined up: on one training pair a liver target was 30 mm off after a
  correct rigid alignment (breathing), and the soft-tissue step has to make that up. The skeleton pictures do
  not show this; the "Image" change layer on the scans does.
- The hard pairs are artificial (a real pair cut short and moved). No pair was found on which both automatic
  tries fail, so the drag has only been exercised from positions made wrong on purpose.
- A drag can shift the follow-up skeleton but not turn it. A tilt of up to 10 degrees is left to the tool; for
  more than that the only ways out are the tool's suggestion and "Reset to automatic".
- "Show me" previews the shift of the tool's suggestion. If the suggestion also turns the scan, the page says so
  in words; the pictures show the turn only after Apply.
- The 10 mm and 10 degree limits are choices, not fitted values: 10 mm is under half the distance between two
  vertebrae, and in the simulation the turns the tool wanted were at most 6.1 degrees. The 5 mm for the
  soft-tissue step was fitted on the 13 training pairs (`check_soft_step.py`) and not checked on others. With
  both steps at their limits a placed position can end 15 mm from where it was put; the page then says so.
- The soft-tissue limit looks at the quarter of the shared bone (above 300 HU) that moved least. If a quarter
  or more of what is sampled as bone does not belong to the patient and stays still (bright table hardware,
  metal), the limit would not notice the skeleton being moved. Not seen in the 13 training pairs, not tested
  (raised in review).
- The second try starts from a crude match of two pictures. On its own that match was wrong in 1 of 13 training
  pairs (about 80 mm); it is only safe because its result is kept only when the bones fit better.
- The image-change layer is busy in the lungs, where breathing changes everything; the threshold slider helps
  only partly.
- A scan is held in the browser's memory (about 0.2 GB per 375-slice chest scan) and takes as long to arrive
  as the link allows; until then slices are shown as stand-in pictures from the server.

## Not in the prototype

- DICOM SR and DICOM SEG export
- choosing a series when a DICOM folder or zip holds several: the one with the most files is taken
- contrast-phase check
- manual brush editing of outlines (redo with a box, override its diameter by hand, or delete, instead)
- measurement history over more than two time points (the nadir can be set in `case.json`)
- new-lesion detection from the image subtraction itself (candidates come from the proposal models; the image
  subtraction is shown as a visual aid)
- automatic lymph node proposals (no openly licensed model was found)
- packaging (a container or an installer): installing is by hand, following [DEPLOY.md](DEPLOY.md)
- a login, encryption and separate users: one person on their own machine (DEPLOY.md, section 8)
