# TECHNICAL SPECIFICATION (GOST 34.602-2020)
for the creation of an automated system
**"Automated Radiologist's Assistant for Assessing Target Lesion Dynamics Based on Paired CT Studies"**

## 1. General Information

### 1.1. Full Name of the Automated System:
Automated System for Assisting Radiologists in Evaluating the Dynamics of Target Lesions Based on Paired Computed Tomography Studies.

## 2. Goals and Purpose of Creating the Automated System

### 2.1. Goals of Creation

2.1.1. **Goal 1.** Reduction of the median time required for assessing target lesion dynamics when comparing paired CT studies.

2.1.2. **Goal 2.** Improvement of inter-expert consistency in measuring and matching target lesions.

2.1.3. **Goal 3.** Enhancement of result clarity for oncologists.

### 2.2. Purpose of the System

#### 2.2.1. Type of Automated Activity:
The system automates the measurement and analysis stage of the radiologist's activity during comparative analysis of paired CT studies of a single patient, performed at different times, in the context of evaluating tumor process dynamics according to RECIST criteria.

#### 2.2.2. Scope of Automated Activities Includes:

-   Import and initial validation of DICOM studies;
-   Assessment of quality and compatibility of the pair of CT studies;
-   Spatial registration of images;
-   Automatic detection and segmentation of lesions across studies;
-   Calculation of lesion volumes and linear measurements;
-   Ranking lesions by size and forming a list of candidate target lesions;
-   Construction of subtraction maps for segmentation masks;
-   Calculation of volume and diameter dynamics in percentages relative to the selected reference point;
-   Assessment of presence of "new" lesions;
-   Transfer of results to the physician for editing, confirmation, and final use in the report;
-   Generation of a draft brief conclusion regarding changes in target lesions;
-   Formulation of a proposal for response category only for the part of target lesions confirmed by the physician.

#### 2.2.3. Not Automated (Remains with the Radiologist):

-   Establishment of diagnosis;
-   Final determination of RECIST response category;
-   Clinical interpretation of new lesions;
-   Evaluation of non-target lesions;
-   Evaluation of extra-lesional findings (non-tumor pathology: traumatic, degenerative changes, etc.);
-   Decision on study compatibility in controversial clinical cases;
-   Approval of the final report.

#### 2.2.4. Result Status:
The system generates results in **"draft"** or **"proposal"** status requiring physician confirmation. The final report is formed by the physician after confirming or correcting the system's results.

## 3. Characteristics of Automation Objects

### 3.1. Object of Automation

3.1.1. The object of automation is the radiologist's activity in performing comparative analysis of paired CT studies of oncology patients to evaluate the dynamics of measured target lesions.

3.1.2. Current Process Without System:

-   Physician opens two CT studies of one patient in PACS or on a workstation;
-   Visually finds corresponding lesions between studies;
-   Manually measures lesion diameters and assesses changes;
-   Formulates conclusion on dynamics.

3.1.3. Main Problems of Current Process:

-   Time costs for visual search of corresponding lesions;
-   Subjectivity in selecting target lesions;
-   Inter-physician subjectivity in measurements;
-   Difficulties due to changes in shape, density, and position of lesions;
-   Need for manual calculation of percentages and sums of diameters.

### 3.2. Operating Conditions

3.2.1. The system operates at the radiologist's workstation.

3.2.2. Technical Means Used: To be specified.

3.2.3. Data Placement Requirements:
Processing of personal data and medical images is performed strictly within the organization's secure perimeter. Data must not be transmitted to external cloud services without separate approval and compliance with Russian Federation laws regarding personal data protection and medical confidentiality.
Only anonymized datasets are used for development and testing.

### 3.3. Domain Objects and Terminology

3.3.1. Domain Objects: Pathological measurable lesions compliant with RECIST 1.1 criteria, and their dynamics between two CT studies.

3.3.2. Key Terms:

-   **Primary CT (Baseline):** The first, initial study against which dynamics are evaluated;
-   **Control CT (Follow-up):** The repeated study compared with the Primary CT;
-   **Target Lesion:** A measurable lesion selected for monitoring dynamics;
-   **Non-target Lesion:** A lesion not selected as a target but subject to evaluation by the physician;
-   **Sum of Diameters:** Sum of maximum diameters of target lesions;
-   **Lesion Volume:** Three-dimensional volume calculated via segmentation mask;
-   **Subtraction Map:** Additional synthetic series obtained during post-processing.

3.3.3. Scenario for First Version: Comparison of two studies: CT-baseline and CT-control.

## 4. Requirements for the Automated System

### 4.1. General System Requirements

4.1.1. The system must consist of the following main components:

-   DICOM data import module;
-   Quality control and study compatibility module;
-   Image spatial registration module;
-   Detection, segmentation, and lesion matching module;
-   Measurement and dynamics calculation module;
-   Subtraction map construction module;
-   Draft conclusion generation module;
-   User interface for physician;
-   Report export module.

### 4.2. Functional Requirements

| ID | Requirement | Note / Detail |
| :--- | :--- | :--- |
| **F-01** | Import DICOM series of two studies of one patient from local folder, series selection. | Support formats .dcm, .zip archives of series. |
| **F-02** | Automatic compatibility check of CT images. | Check slice thickness, field of view, contrast. |
| **F-03** | Spatial registration of CT2 and CT1. | 1. Rigid registration for bone structures.<br>2. Deformable registration for soft tissues/abdominal organs. |
| **F-04** | Auto-detection, segmentation, and matching of target lesions across studies. | Using deep learning models (U-Net, ResNet, etc.). |
| **F-05** | Lesion measurements. | 1. Volume (mm³).<br>2. Maximum diameter (mm).<br>3. Short axis for lymph nodes.<br>4. Sum of diameters.<br>5. Dynamics in % relative to reference point (baseline/control). |
| **F-06** | Construction of subtraction map for segmentation masks. | Visualization of "before" and "after" changes. |
| **F-07** | Draft Conclusion. | 1. Table of measurements and dynamics.<br>2. Proposal of response category per RECIST 1.1 rules (PR, SD, PD, CR). |
| **F-08** | Export structured report. | Formats: PDF, DICOM SR. Saving measurement history. |
