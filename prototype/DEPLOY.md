# Installing and running the RECIST 1.1 assistant prototype

This is the long version. It is written for someone who will install the prototype on a machine of their own,
for one person to use, with the scans staying on that machine. The commands of sections 4, 5, 6.1, 6.3 and 12
were run as written, from a fresh clone, on the machine described in section 2 (2026-12-25); only folder
names and the port differed. What was not tried is marked "not tested" where it stands: the systemd unit
(6.2) was only verified, not started, and the SSH tunnel (7) was not tried end to end.

**What this is not:** a hospital deployment. There is no login, no encryption and no audit trail, and one
person works at a time. Section 8 says what that rules out.

Contents: 1. What gets installed · 2. What you need · 3. Network and privacy · 4. Installing · 5. Checking the
installation · 6. Running it · 7. Using it from another computer · 8. What is not supported · 9. Settings ·
10. Where the data is · 11. Updating and removing · 12. The checks · 13. When something goes wrong

## 1. What gets installed

```
browser  --http, this machine only-->  review server (engine + page)       Python 3.12, prototype/.venv
                                          |  starts, talks through files
                                          +--> TotalSegmentator worker      Python 3.12, prototype/envs/totalseg
                                          |      lesion proposals (liver, lung), names the bones
                                          +--> SegVol worker                Python 3.11, prototype/envs/segvol
                                                 outlines a lesion from a box or a click
cases/<name>/   one folder per case: the two scans, outlines, alignment, maps, case.json, report.pdf
```

- **Three Python environments.** The engine imports no model code. Each model runs as a separate program in its
  own environment, because the two models need different versions of the same libraries (torch 2.16 against
  torch 2.8 with MONAI 1.3).
- **Two sets of model weights**, downloaded once: TotalSegmentator (Apache-2.0) and SegVol (MIT).
- **One settings file**, `config.json`, that says where the environments, the weights and the cases are.
- **No database and no other service.** A case is a folder.

Everything below lives inside `prototype/`. Nothing is installed system-wide.

## 2. What you need

| | Tested with | Notes |
|---|---|---|
| Operating system | Linux, x86-64 (Fedora 44) | Other Linux distributions should work the same way (not tested). Windows and macOS: not tested |
| Graphics card | one NVIDIA card with 16 GB (RTX A4000), driver 580 | The models were only ever run on this card. See "Memory on the graphics card" below. Without a card: not tested, and expect minutes instead of seconds per model |
| Disk | about 16 GB for the installation | as measured after installing: engine environment 0.5 GB, TotalSegmentator environment 6.9 GB, SegVol environment 6.6 GB, weights 1.4 GB + 0.8 GB. Plus 0.2 to 0.5 GB per case |
| Memory | 62 GB in the test machine | How little is enough was not measured. A 512 x 512 x 375 chest pair was the largest case run |
| Tools | `git`, [`uv`](https://docs.astral.sh/uv/) 0.12 | `uv` creates the environments and fetches Python 3.12 and 3.11 by itself. Plain `python -m venv` and `pip` with those Python versions should do the same (not tested) |
| Browser | Chromium | The page was checked with Chromium only. It uses nothing unusual; Firefox should work (not tested) |
| For Russian and Chinese PDF reports | the fonts DejaVu Sans and Droid Sans Fallback | See "Fonts for the PDF report" in section 9. Without them the page still works in every language; only the PDF falls back to English and says so |

**Memory on the graphics card.** One model step runs at a time. Measured on the test machine with `nvidia-smi`:
building a whole case took at most 2.4 GB of the card; the SegVol worker, which starts the first time an
outline is asked for, holds 1.5 GB until the server stops; a TotalSegmentator step frees the card when it
ends. If another program fills the card, a step fails with an out-of-memory message and can simply be run
again (this happened once during testing).

**Time,** measured in the fresh installation: building a case from two scans, unattended, 3 min 14 s for an
abdomen pair and 4 min 21 s for a chest pair; the first outline from a box 12 s (the model loads), the next
one 3 s (the outline is also carried over to the other scan). Aligning alone, on the page, takes about 25 s,
plus about 35 s per scan the first time, when its bones are named.

## 3. Network and privacy

**During installation** the machine needs the internet. These are all the downloads:

| From | What | Step |
|---|---|---|
| github.com (this repository) | the code | 4.1 |
| pypi.org; github.com for the Python builds `uv` fetches | the Python packages; Python 3.12 and 3.11 | 4.2 to 4.4 |
| github.com/wasserth/TotalSegmentator (release files) | TotalSegmentator weights, four files | 4.3 |
| huggingface.co/yuxindu/segvol | SegVol weights and model code, one fixed revision | 4.4 |

**After installation nothing needs the network, and nothing uses it.** Section 5.5 shows how this was checked:
a whole case was built with the network switched off for the process. One exception to know about: if a
TotalSegmentator model's weights are missing (step 4.3 skipped or incomplete), TotalSegmentator fetches them
from GitHub when that model is first needed. That is a download; no scan data is sent.

- The review server answers only requests addressed to `127.0.0.1`, `localhost` or `[::1]`, and refuses
  changes that come from another web site. The page loads no font, script or picture from anywhere else.
- **"This machine" is not "this user".** Anyone with an account on the same machine can open
  `http://127.0.0.1:8765` while the server runs, and on most systems new folders can be read by every account.
  Section 8 says what that means and step 4.5 closes the folder.
- **TotalSegmentator sends usage statistics by default** (a random installation id, the task, the platform, the
  version; not the images). Step 4.3 switches that off before TotalSegmentator runs for the first time, and
  the worker refuses to start unless it is off (`refusing to run: 'send_usage_stats' is not false ...`).
- The workers run with `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1` and `HF_HUB_DISABLE_TELEMETRY=1`, and any
  Hugging Face token in the environment is not passed on to them.
- The three TotalSegmentator models used here are the openly licensed ones. They need no licence number, and
  their download is a plain file download from GitHub.
- The server writes scans, outlines and reports to the case folder and nowhere else. Uploaded DICOM files are
  unpacked inside the case folder.
- **The browser gets a copy of the scans.** So that scrolling is instant, the page loads both scans whole, and
  the server allows the browser to keep them in its cache for a day (slice pictures for ten minutes). On the
  same machine that is a second copy in the browser's profile folder. Through an SSH tunnel (section 7) it is
  a copy on the other computer. Where that matters, use a private window, which keeps nothing on disk, or
  clear the browser's cache.

## 4. Installing

All commands are run from the `prototype/` folder of the clone unless a line says otherwise.

### 4.1 Get the code

```
git clone <the address of this repository> RECIST-Assistant
cd RECIST-Assistant/prototype
```

### 4.2 The engine

```
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

Eight packages and what they pull in, about 0.5 GB. Check:

```
.venv/bin/python -m recist_assistant.cli --help
```

### 4.3 TotalSegmentator: environment, statistics off, weights

```
uv venv --python 3.12 envs/totalseg
uv pip install --python envs/totalseg/bin/python -r workers/requirements-totalsegmentator.txt
```

About 6.9 GB (torch brings its own CUDA libraries; the card's driver is the only thing taken from the system).

**Switch the usage statistics off before anything else**, by writing TotalSegmentator's settings file yourself.
If the file does not exist, TotalSegmentator creates it with the statistics switched on.

```
mkdir -p models/totalseg_home
cat > models/totalseg_home/config.json <<'EOF'
{
    "totalseg_id": "totalseg_LOCAL000",
    "send_usage_stats": false,
    "prediction_counter": 0
}
EOF
```

Then fetch the weights into that folder (1.4 GB; `total_fast` brings two files, the other two one each):

```
export TOTALSEG_HOME_DIR="$PWD/models/totalseg_home"
envs/totalseg/bin/totalseg_download_weights -t total_fast
envs/totalseg/bin/totalseg_download_weights -t liver_lesions
envs/totalseg/bin/totalseg_download_weights -t lung_nodules
unset TOTALSEG_HOME_DIR
```

Check that the four models are there and the statistics are still off:

```
ls models/totalseg_home/nnunet/results
grep send_usage_stats models/totalseg_home/config.json
```

The first command must list `Dataset297_TotalSegmentator_total_3mm_1559subj`,
`Dataset298_TotalSegmentator_total_6mm_1559subj`, `Dataset591_ct_liver_lesions_842subj` and
`Dataset913_lung_nodules`; the second must print `"send_usage_stats": false`.

### 4.4 SegVol: environment and weights

```
uv venv --python 3.11 envs/segvol
uv pip install --python envs/segvol/bin/python -r workers/requirements-segvol.txt
```

About 6.6 GB. Then the model, at one fixed revision (0.8 GB):

```
HF_HUB_DISABLE_TELEMETRY=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1 envs/segvol/bin/python -c "
from huggingface_hub import snapshot_download
snapshot_download('yuxindu/segvol', revision='7c6382db08ef67b5d7ae1d0fdd172a007969056c', local_dir='models/segvol')"
```

**That folder contains program code, not only weights.** `model_segvol_single.py` is run when the model is
loaded. This is why the revision is fixed, and why you should compare the two files that matter with the ones
the prototype was run with:

```
sha256sum models/segvol/pytorch_model.bin models/segvol/model_segvol_single.py
```

```
500f2758a8f989339b2b2baf09a819169bc87549795193d3cfe505726ac0b399  models/segvol/pytorch_model.bin
709ffb7866f97a95d30c63a2a72477fb4508092420d12bb6b2375fa15c7f7e70  models/segvol/model_segvol_single.py
```

### 4.5 The settings file

```
cp config.example.json config.json
mkdir -p cases && chmod 700 cases
```

The second line makes the cases folder readable by your account only; without it the folder is created
readable by every account of the machine (mode 755 on the test machine). Do the same for another folder if
you set `cases_dir` to one. The example already points at the folders used above (paths that do not start with `/` are taken from the
folder `config.json` is in). Set `"threads"` to the number of processor cores the alignment may use. Section 9
lists every setting.

## 5. Checking the installation

Each step checks one more part. Stop at the first one that fails and look it up in section 13.

### 5.1 The rules and the texts (no scans, no models)

```
.venv/bin/python checks/check_rules.py
.venv/bin/python checks/check_locales.py
```

Expected last lines: `all 24 checks passed` and `all language files are complete`.

### 5.2 The TotalSegmentator worker by itself

You need one CT scan as a NIfTI file (`.nii.gz`). The challenge's dataset has 58 (see section 12 for the
download); any abdominal or chest CT will do.

```
envs/totalseg/bin/python workers/ts_worker.py --image <scan.nii.gz> --task bones \
    --out /tmp/bones.nii.gz --home "$PWD/models/totalseg_home"
```

It ends with one line such as
`{"ok": true, "task": "bones", "out": "/tmp/bones.nii.gz", "voxels": 1651942, "seconds": 48.5, "peak_gpu_mb": 1638}`.
`peak_gpu_mb` above zero means the graphics card was used. (Before that line TotalSegmentator may print its
own notes, among them a request to cite it.)

### 5.3 A whole case from the command line

```
.venv/bin/python -m recist_assistant.cli run --baseline <baseline scan> --followup <follow-up scan> \
    --case first_case --region abdomen
```

A scan is a NIfTI file, a folder of DICOM files or a zip of DICOM files. `--region` is `abdomen`, `thorax` or
`both` and decides which proposal models run. NIfTI files do not say how thick the slices are: add
`--slice-thickness <baseline mm> <follow-up mm>` if you know it. The run prints what it does and ends with
`case written to ...` and `report: .../cases/first_case/report.pdf`.

With the challenge's dataset unpacked (section 12), this builds the same pair as one of the demo cases:

```
mapfile -t ARGS < <(.venv/bin/python checks/case_args.py 8 abdomen 3)
.venv/bin/python -m recist_assistant.cli run "${ARGS[@]}" --case first_case
```

### 5.4 The review page

```
.venv/bin/python -m recist_assistant.cli serve --port 8765
```

Open `http://127.0.0.1:8765` in a browser on the same machine and pick `first_case` under "Your cases". Drawing
a box around something ("New lesion: Draw box") starts the SegVol worker; the first box takes about 12 s while
the model loads. Stop the server with Ctrl+C.

### 5.5 That nothing needs the network

On Linux a command can be run with no network at all. This builds a case that way:

```
unshare --user --map-root-user --net -- \
  .venv/bin/python -m recist_assistant.cli run --baseline <baseline scan> --followup <follow-up scan> \
      --case offline_case --region abdomen
```

It must end like the run in 5.3. This was done with a chest pair (`--region thorax`), which also runs the
lung model: the result was the same as with the network. (If `unshare` is refused, user namespaces are
switched off on that system; pull the network cable for the test instead.)

## 6. Running it

### 6.1 By hand

```
cd RECIST-Assistant/prototype
.venv/bin/python -m recist_assistant.cli serve --port 8765 >> cases/server.log 2>&1 &
```

- The server prints nothing in normal use. Errors of a job are shown on the page; the full error text goes to
  the output, here `cases/server.log`. The SegVol worker's own messages go to `cases/segvol_worker.log`.
- Stop it with `kill <process number>`; `ss -ltnp | grep 8765` shows the number. Stopping the server also
  stops the SegVol worker.
- **Do not stop it while a job runs** (aligning, finding lesions): the job is lost. What a job that was cut
  off leaves in the case folder was not tested.
  `curl -s http://127.0.0.1:8765/api/case/<case>/job` answers `"job":null` when none is running on that case.
- The server reads the page and the texts once, when it starts. After an update, restart it.

### 6.2 As a service of your own user (systemd)

Save as `~/.config/systemd/user/recist-assistant.service`, with the path of your clone in place of
`%h/RECIST-Assistant` (`%h` is your home folder):

```
[Unit]
Description=RECIST 1.1 assistant review page (this machine only)

[Service]
WorkingDirectory=%h/RECIST-Assistant/prototype
ExecStart=%h/RECIST-Assistant/prototype/.venv/bin/python -m recist_assistant.cli serve --port 8765
StandardOutput=append:%h/RECIST-Assistant/prototype/cases/server.log
StandardError=inherit
Restart=on-failure

[Install]
WantedBy=default.target
```

```
systemctl --user daemon-reload
systemctl --user enable --now recist-assistant
systemctl --user status recist-assistant
```

The unit file passes `systemd-analyze --user verify` (with the paths of a real clone in it). **Starting the
prototype through systemd was not tried**; the commands above are the standard ones. For the service to keep
running after you log out: `loginctl enable-linger <your user>`.

### 6.3 Without the page

```
.venv/bin/python -m recist_assistant.cli run ...                              # build a case (5.3)
.venv/bin/python -m recist_assistant.cli confirm <case> --physician "<name>"  # confirm the selected targets
.venv/bin/python -m recist_assistant.cli report <case> --lang en              # write report.pdf again (en, es, ru, zh)
```

## 7. Using it from another computer

The server refuses every request that is not addressed to the machine itself, so it cannot be opened from
another computer directly, whatever `--host` says. That is on purpose: there is no login.

The supported way is an SSH tunnel. On the other computer:

```
ssh -N -L 127.0.0.1:8765:127.0.0.1:8765 <user>@<the machine with the prototype>
```

and then open `http://127.0.0.1:8765` in the browser of that computer. The first `127.0.0.1` keeps the
tunnel's entrance on your own computer even if its SSH is set up to share forwarded ports (`GatewayPorts`).
The number after it is the port on your side and may be any free one (`-L 127.0.0.1:9000:127.0.0.1:8765`,
then `http://127.0.0.1:9000`). Access is whatever your SSH access is. The case folders stay on the machine with the prototype, but the page loads both scans
whole into the browser of the other computer, which may keep them in its cache for a day (section 3): use a
private window there if the scans must not stay on that computer.

**Not tested end to end:** no second computer was at hand. What was tested is the part the tunnel depends on:
requests addressed to `127.0.0.1` with another port in the address, as a tunnel sends them, are answered, and
changes sent with that address are accepted.

Scans can be loaded on the page in two ways: by a path, which is a path on the machine with the prototype, or
by choosing files, which uploads them from the computer the browser runs on (up to 6 GB and 6000 files a scan).

## 8. What is not supported

- **More than one person at a time.** There are no users: two people on the same case would be editing one
  record with nothing to tell them apart, and one model job runs at a time for the whole server.
- **A machine that other people log in to.** There is no login, and `127.0.0.1` is the same for every
  account of a machine: while the server runs, anyone logged in to that machine can open the page, see and
  change every case, start jobs, and load any scan file that your account can read, by its path. They can
  also read the cases folder directly unless it is closed (`chmod 700`, step 4.5). Use a machine only you
  log in to, or run the server only while you use it.
- **Putting it on a network or the internet.** No login, no TLS. A proxy in front of it that rewrites the
  address would get past the "this machine only" rule and expose every case to whoever reaches the proxy. Do
  not do this with patient data.
- **Patient data without your institution's say-so.** The prototype stores scans unencrypted in a folder and
  keeps no record of who looked at what.
- **Clinical use.** Everything it outputs is a draft for a physician. It is a prototype and has not been
  validated.
- **Examples are only half protected.** A case listed under "Examples" cannot be deleted from the page and is
  copied when you load your own scans into it, but edits to its lesions, targets and alignment change it like
  any other case (Undo takes them back, up to 30 steps).
- **Machines without an NVIDIA card, Windows, macOS, containers:** not tested. Nothing was built for them and
  nothing is known to prevent them.

## 9. Settings

### `config.json`

| Key | Meaning | In the example |
|---|---|---|
| `ts_python` | the Python of the TotalSegmentator environment | `envs/totalseg/bin/python` |
| `ts_home` | TotalSegmentator's folder: its `config.json` (statistics off) and weights | `models/totalseg_home` |
| `segvol_python` | the Python of the SegVol environment | `envs/segvol/bin/python` |
| `segvol_model` | the SegVol folder from step 4.4 | `models/segvol` |
| `cases_dir` | where cases are kept. Put it on a disk with room; point it elsewhere to keep scans off the system disk | `cases` |
| `threads` | processor threads for the alignment | `8` |
| `name_bones` | `true`: name the bones of each scan (TotalSegmentator) and align the skeleton apart from the organs. `false`: skip that; bone carried too far by the soft-tissue step is then only put back by a simpler rule (see README, "Known weaknesses") | `true` |
| `report_font`, `report_font_bold` | TrueType files for the PDF report in a language the built-in font cannot write. Not needed where the fonts below are installed | not set |

A path that does not start with `/` is taken from the folder the settings file is in.

### Environment variables

| Variable | Meaning |
|---|---|
| `RECIST_ASSISTANT_CONFIG` | use this settings file instead of `prototype/config.json` |
| `RECIST_ASSISTANT_CASES` | use this folder for the cases instead of `cases_dir` from the settings file. This is how a second server with its own cases is run (section 12) |
| `RECIST_ASSISTANT_DEV=1` | read the page and the texts again on every request. For working on the page; not for normal use |

`serve` takes `--port` (default 8765) and `--host` (default `127.0.0.1`; see section 7 for why another value
does not open it to other machines).

### Fonts for the PDF report

English and Spanish use the PDF's built-in Helvetica. For Russian the report looks for DejaVu Sans or
Liberation Sans, for Chinese for Droid Sans Fallback or WenQuanYi Micro Hei, in the font folders Fedora and
Debian/Ubuntu use (Fedora: packages `dejavu-sans-fonts` and `google-droid-sans-fonts`; only the Fedora
locations were tried). Elsewhere, set `report_font` (and `report_font_bold`) to a TrueType file that has the
letters. If none is found, the report is written in English with a line that says why.

### Language and theme of the page

Chosen in the page's header and remembered by the browser. Nothing to set on the server.

## 10. Where the data is

```
cases/
  <case name>/
    case.json                         the record: scans, findings, lesions, targets, draft category, who confirmed
    baseline.nii.gz, followup.nii.gz  the two scans as loaded (a DICOM series is stored converted)
    *_lesions.nii.gz, ...             outlines
    bones_*.nii.gz, bones_*.json      the named bones of each scan (with "name_bones")
    reg_b2f.h5, reg_f2b.h5            the alignment, both directions
    subtraction.nii.gz, mask_change.nii.gz
    report.pdf
    history/                          what Undo needs: up to 30 steps, of which up to 3 changes of the alignment
    upload_*/, scratch_*/             files chosen on the page and unpacked zips, only while a scan is being loaded
  server.log, segvol_worker.log       only if you start the server as in section 6
```

- **Size:** 0.2 to 0.5 GB per case as measured on six cases; `history/` can add about 150 MB for each
  alignment change it keeps.
- **Backup:** copy the case folder while no job runs on it. A copied folder is a complete case.
- **Removing a case:** "Delete case" on the page (not offered for examples), or delete its folder and reload
  the page.
- **Moving to another machine:** copy the folder into that machine's `cases/`.
- **Treat a case folder as patient data.** It holds the scans. From the first file of a DICOM series these
  header values are copied into `case.json`: PatientID, StudyDate, StudyInstanceUID, SeriesInstanceUID,
  FrameOfReferenceUID, SeriesDescription, Modality, SliceThickness, KVP, ConvolutionKernel,
  ContrastBolusAgent, Manufacturer. The patient's name is not read. Files chosen on the page are stored in the
  case folder while they are read and removed after that. The names of the files or folders you load are
  stored in `case.json` and become the case's label, so a file name with a patient's name in it ends up on the
  page and in the list of cases. The name typed under "Physician name" is stored in `case.json` and printed in
  the report. Times in `case.json` are the machine's local time with its time zone.

## 11. Updating and removing

**Updating:**

```
cd RECIST-Assistant && git pull
cd prototype
uv pip install --python .venv/bin/python -r requirements.txt       # and the two worker files if they changed
```

then restart the server. A case keeps the alignment and the results it was built with: an update computes
nothing again. "Align again" on the Alignment tab (under Advanced) computes the alignment with the current
code, and Undo takes that back.

**Removing:** stop the server and delete the clone. Everything the installation added is inside `prototype/`
(`.venv`, `envs/`, `models/`, `cases/`, `config.json`, and `data/` and `.venv_test` if you ran the checks), except `uv`'s own download cache (`uv cache clean`) and
the Python versions it fetched (`uv python list`).

## 12. The checks

The checks are scripts, not a test suite. Most of them need the challenge's dataset.

**The dataset** (4.4 GB zipped, CC-BY-4.0; Rojas-Pizarro et al., Zenodo, doi 10.5281/zenodo.17788162):

```
mkdir -p data/zenodo_17788162/unpacked && cd data/zenodo_17788162
curl -L -o final-formatted.zip "https://zenodo.org/records/17788162/files/final-formatted.zip?download=1"
unzip -q final-formatted.zip -d unpacked && cd ../..
```

The scripts look for it in `prototype/data/zenodo_17788162/unpacked/final-formatted`; set `RECIST_DATA` to
that `final-formatted` folder if it is somewhere else. `prototype/data/` is ignored by git, like the cases.
(The address is the one in this repository's `data_link.txt`. The download was not repeated for the test of
this guide: an earlier copy was used, 4,661,273,139 bytes, the size Zenodo lists for the file.)

| What | Command | Needs |
|---|---|---|
| RECIST rules, diameters, matching | `.venv/bin/python checks/check_rules.py` | nothing |
| The language files | `.venv/bin/python checks/check_locales.py` | nothing |
| DICOM loading | `.venv/bin/python checks/check_dicom.py` | dataset |
| Diameters against the reported ones | `.venv/bin/python checks/check_measure.py` | dataset |
| The two DICOM zips used below | `.venv/bin/python checks/make_test_dicom.py` | dataset; writes `data/derived_dicom/p007_abdomen/` (`RECIST_DERIVED_DICOM` for another place) |
| The four demo cases ("Examples" on the page) | `checks/build_demo_cases.sh` | dataset, the two zips, both models; 15 minutes; **replaces** cases of those names |
| The two reviewed copies of them | see below | the demo cases and a running server |
| Diameters drawn by hand, engine | `.venv/bin/python checks/check_by_hand.py` | the reviewed copy `p008_abdomen_reviewed`; works on a temporary copy of it |
| Undo and redo, engine | `.venv/bin/python checks/check_undo.py <server address> <case> <case folder>` | a running server and a throw-away copy of a case **without its `history` folder** (the top of the script gives the command) |
| Alignment, matching, carrying targets over | `checks/check_register.py`, `check_match.py`, `check_propagate.py`, `check_bone_layer.py train` and others | dataset, models; minutes to an hour each. The README's "What was measured" names the script behind every figure |

**The two reviewed copies** are demo cases on which a physician's corrections are played back through the
server (a box where the dataset's radiologist tracked a target, then confirm). With the server of section 6
running:

```
cp -r cases/p008_abdomen cases/p008_abdomen_reviewed
.venv/bin/python checks/simulate_physician.py p008_abdomen_reviewed 8 abdomen 3 A
cp -r cases/p016_thorax cases/p016_thorax_reviewed
.venv/bin/python checks/simulate_physician.py p016_thorax_reviewed 16 thorax 2 B
```

**The checks that drive the page in a browser** (`checks/ui/`) click, drag and edit, so they are run against a
second server with its own copy of the cases, never against cases you care about:

```
uv venv --python 3.12 .venv_test
uv pip install --python .venv_test/bin/python -r checks/ui/requirements.txt

mkdir -p /tmp/recist_check && cp -r cases /tmp/recist_check/cases
RECIST_ASSISTANT_CASES=/tmp/recist_check/cases .venv/bin/python -m recist_assistant.cli serve --port 8766 &

export CHECK_URL=http://127.0.0.1:8766 CHECK_CASES=/tmp/recist_check/cases
.venv_test/bin/python checks/ui/check_labels.py                 # labels, light theme, four languages
.venv_test/bin/python checks/ui/check_page.py view              # and: fitted, pairing, point, undo, align, load, measure

.venv/bin/python checks/ui/target_boxes.py 8 abdomen 3 /tmp/recist_check/p008_boxes.json
.venv_test/bin/python checks/ui/check_page.py lesions /tmp/recist_check/p008_boxes.json   # uses the graphics card
.venv_test/bin/python checks/ui/check_page.py measure /tmp/recist_check/p008_boxes.json   # measure again, with a whole read done by hand
```

In the test of this guide all of them passed: labels 66 of 66, view 37, fitted 13, pairing 28, point 15, undo 26,
align 32, load 20, measure 44 (with the boxes), lesions 18; about 15 minutes together.

They expect the four demo cases and the two reviewed copies. `checks/ui/check_page.py` starts with a list of
the sets and what each one needs. What the checks take from the environment:

| Variable | Meaning | Default |
|---|---|---|
| `RECIST_DATA` | the dataset's `final-formatted` folder | `prototype/data/zenodo_17788162/unpacked/final-formatted` |
| `RECIST_DERIVED_DICOM` | where `make_test_dicom.py` writes the test DICOM zips and the checks read them | `prototype/data/derived_dicom` |
| `CHECK_URL` | the server the browser checks and `simulate_physician.py` talk to | `http://127.0.0.1:8765` |
| `CHECK_CASES` | that server's cases folder (the checks make and remove copies of cases in it) | `prototype/cases` |
| `CHECK_CHROMIUM` | the Chromium to drive | `/usr/bin/chromium-browser` |
| `RECIST_CHECK_TMP` | where temporary files and the checks' screenshots go | the system's temporary folder |
| `CHECK_SHOTS` | where `check_labels.py` puts its screenshots | a folder in the system's temporary folder |
| `CHECK_LABELS_CASE`, `CHECK_PAIRING_CASE`, `CHECK_POINT_SLICE` | another case (or slice) for `check_labels.py` and for the `pairing`, `point` and `fitted` sets | `p008_abdomen_reviewed`, `p007_abdomen_dicom`, the slice at 87% of the scan |

## 13. When something goes wrong

| What you see | What it means | What to do |
|---|---|---|
| `no settings file at .../config.json` | step 4.5 was skipped | `cp config.example.json config.json` |
| `TotalSegmentator worker failed (...): refusing to run: 'send_usage_stats' is not false in ...` | TotalSegmentator's settings file is missing or has the statistics on, or `ts_home` points at another folder | write the file as in step 4.3. The worker will not run otherwise |
| `TotalSegmentator worker failed (...)` followed by text with `CUDA out of memory` in it | another program holds the graphics card's memory | free the card (`nvidia-smi` shows who uses it) and run the step again |
| `TotalSegmentator worker failed (...)` with `ConnectionError` and an address at `github.com/wasserth/TotalSegmentator/releases/...` | a model's weights are missing and TotalSegmentator tried to fetch them. (With a network it fetches them by itself at that moment: the only case in which a run uses the network) | run the three downloads of step 4.3 |
| `[Errno 2] No such file or directory: '.../envs/totalseg/bin/python'` | `ts_python` in `config.json` points nowhere | check the path; a relative path counts from the folder of `config.json` |
| `SegVol worker did not start; see segvol_worker.log` | wrong `segvol_python`, missing or incomplete `segvol_model` folder, or a package missing | read the end of `cases/segvol_worker.log` (a missing model folder ends it with `HFValidationError: Repo id must be in the form ...`); repeat step 4.4 |
| The browser shows `this server only answers on the local machine` | the page was opened under another name or address than `127.0.0.1` or `localhost` | open `http://127.0.0.1:<port>`; from another computer use the tunnel of section 7 |
| `request from another site refused` | a change was sent from a page of another origin | use the page the server itself serves |
| `the case is busy: ...` | a job (aligning, finding lesions, an outline) is still running on this case | wait for it; the page shows its progress |
| `serve` ends at once with `[Errno 98] ... address already in use` | the port is taken, perhaps by a server still running | `ss -ltnp \| grep 8765`; stop the old one or pick another `--port` |
| The page looks as before after an update | the server read the page when it started; the browser may hold the old one | restart the server, then reload the page |
| The Russian or Chinese PDF is in English, with a note | no font with those letters was found | install the fonts of section 9 or set `report_font` |
| Loading a scan fails with "this file could not be read as a scan" | not a NIfTI file, DICOM folder or DICOM zip, or a zip with no CT series in it | check the file; a zip may hold one series in sub-folders |
| The alignment says "probably not lined up" | the automatic alignment failed for this pair | the Alignment tab: drag the follow-up skeleton onto the baseline one and press Apply (README, "Alignment") |

Rows 1 to 8 and the one about the port were produced in the test installation and their messages copied from
it (the out-of-memory one happened by itself, once). If none of this fits: the full error text of a failed job is in the server's output (`cases/server.log` when
started as in section 6).
