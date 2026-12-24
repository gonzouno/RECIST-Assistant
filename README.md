# AutoRECIST Assistant: Automated Radiologist's Helper

**Project:** Development of an automated system to assist radiologists in assessing tumor dynamics based on paired CT studies according to RECIST 1.1 criteria.

## 📋 Project Description

This project aims to create software that automates routine stages of analyzing CT images for oncology patients. The system is designed to assist physicians by providing preliminary calculations and visualizations.

### Key Functions:

1. **Assessment of Target Lesion Dynamics:**
   - Import and compatibility check of DICOM series.
   - Spatial registration of images.
   - Automatic detection and segmentation of known lesions.
   - Calculation of volumes and linear measurements (sum of long diameters).
   - Generation of draft conclusions with proposed response categories per RECIST 1.1.

2. **Detection of New Lesions:**
   - Construction and analysis of subtraction maps to identify pathologies absent in the primary study.
   - Search for "new" lesions not present in the baseline study.
   - Transfer of results to the physician for clinical interpretation.

## 🗂️ Documentation

Detailed technical specifications are stored in the `/docs` folder:

- **[TZ_AutoRECIST_Masks.md](./docs/TZ_AutoRECIST_Masks.md)** — Specification for the module segmenting and calculating dynamics of existing target lesions.
- **[TZ_Subtraction_NewLesions.md](./docs/TZ_Subtraction_NewLesions.md)** — Specification for the subtraction module detecting new formations.

Documents are prepared in accordance with GOST 34.602-2020 standards.

## 💾 Dataset

For developing segmentation algorithms and training models, we use an open dataset from the Zenodo platform.

**Data Source:**
Rojas-Pizarro, R., et al. (2025). *A CT Dataset with RECIST Measurements and Comprehensive Segmentation Masks for Tumors and Lymph Nodes* (Version 1.1.0). 
DOI: [10.5281/zenodo.17788162](https://doi.org/10.5281/zenodo.17788162)

**Dataset Structure:**
- The archive contains 58 CT series from 22 patients with annotated segmentation masks (1,246 lesions).
- Images and masks: `.nii.gz` format.
- Metadata: `patients.csv`, `series.json`.
- RECIST measurements: `recist_measurements.csv` (for 82 target lesions).

<div align="center">

[![Download Dataset](https://img.shields.io/badge/⬇️_Download_Zenodo_Dataset-green?style=for-the-badge)](https://zenodo.org/records/17788162/files/final-formatted.zip?download=1)

</div>

<br>
