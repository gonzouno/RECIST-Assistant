#!/bin/bash
# Build the prepared demo cases from the HCUCH dataset. Usage: checks/build_demo_cases.sh
set -u
cd "$(dirname "$0")/.."
PY=.venv/bin/python
run() {  # name, patient, region, nth follow-up
  rm -rf "cases/$1"
  mapfile -t ARGS < <($PY checks/case_args.py "$2" "$3" "$4")
  $PY -m recist_assistant.cli run "${ARGS[@]}" --preset --case "$1" 2>&1 | grep -E "^(.*scan loaded|aligned|lesions|looking|case written|report:|Traceback|.*Error)" | cut -c1-220
}
run p008_abdomen 8 abdomen 3
run p016_thorax 16 thorax 2
run p012_thorax 12 thorax 1
# the same pipeline from DICOM zip files (converted from NIfTI for testing; they are in data/derived_dicom)
D="${RECIST_DERIVED_DICOM:-data/derived_dicom}/p007_abdomen"   # made with checks/make_test_dicom.py
rm -rf cases/p007_abdomen_dicom
$PY -m recist_assistant.cli run --baseline "$D/baseline_20210526.zip" --followup "$D/followup_20211007.zip" --region abdomen \
    --label "HCUCH patient 7 abdomen 20210526 to 20211007 (DICOM input)" --preset --case p007_abdomen_dicom 2>&1 | grep -E "^(.*scan loaded|aligned|lesions|looking|case written|report:|Traceback|.*Error)" | cut -c1-220
echo "demo cases done"
