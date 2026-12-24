# TECHNICAL SPECIFICATION (GOST 34.602-2020)
for the creation of an automated system
**"Automated Radiologist's Assistant for Detecting New Lesions Based on Paired CT Studies"**

## 1. General Information

### 1.1. Full Name of the Automated System:
Automated System for Assisting Radiologists in Detecting New Lesions Based on Paired Computed Tomography Studies.

## 2. Goals and Purpose of Creating the Automated System

### 2.1. Goals of Creation

2.1.1. **Goal 1.** Reduction of the median time required for assessing pathological process dynamics when comparing paired CT studies.

2.1.2. **Goal 2.** Decrease in the number of diagnostic errors.

2.1.3. **Goal 3.** Improvement of inter-expert consistency in measuring and matching target lesions.

2.1.4. **Goal 4.** Enhancement of result clarity for oncologists.

### 2.2. Purpose of the System

#### 2.2.1. Type of Automated Activity:
The system automates the measurement and analysis stage of the radiologist's activity during comparative analysis of paired CT studies of a single patient, performed at different times, in the context of evaluating tumor process dynamics according to RECIST criteria.

#### 2.2.2. Scope of Automated Activities Includes:

-   Import and initial validation of DICOM studies;
-   Assessment of quality and compatibility of the pair of CT studies;
-   Spatial registration of images;
-   Construction of subtraction maps;
-   Detection of "new" lesions based on subtraction images;
-   Transfer of results to the physician for editing, confirmation, and final use in the report;
-   Generation of a draft brief conclusion regarding the appearance or absence of "new" lesions.

#### 2.2.3. Not Automated (Remains with the Radiologist):

-   Establishment of diagnosis;
-   Final determination of RECIST response category;
-   Decision on study compatibility in controversial clinical cases;
-   Approval of the final report.

#### 2.2.4. Result Status:
The system generates results in **"draft"** or **"proposal"** status requiring physician confirmation. The final report is formed by the physician after confirming or correcting the system's results.

## 3. Characteristics of Automation Objects

### 3.1. Object of Automation

3.1.1. The object of automation is the radiologist's activity in performing comparative analysis of paired CT studies of oncology patients to evaluate the dynamics of measured target lesions.

3.1.2. Current Process Without System:

-   Physician opens two CT studies of one patient in PACS or on a workstation;
-   Visually finds "new" lesions that appeared between studies;
-   Manually measures lesion diameters and assesses changes;
-   Formulates conclusion on dynamics.

3.1.3. Main Problems of Current Process:

-   Time costs for visual search of "new" lesions;
-   High labor intensity of the search process when there are many lesions.

### 3.2. Operating Conditions

3.2.1. The system operates at the radiologist's workstation.

3.2.2. Technical Means Used: To be specified.

3.2.3. Data Placement Requirements:
Processing of personal data and medical images is performed strictly within the organization's secure perimeter. Data must not be transmitted to external cloud services without separate approval and compliance with Russian Federation laws regarding personal data protection and medical confidentiality.
Only anonymized datasets are used for development and testing.

### 3.3. Domain Objects and Terminology

3.3.1. Domain Objects: "New" pathological measurable lesions compliant with RECIST 1.1 criteria, which are visualized on the Control CT and were not visualized on the Primary CT.

3.3.2. Key Terms:

-   **Primary CT (Baseline):** The first, initial study against which dynamics are evaluated;
-   **Control CT (Follow-up):** The repeated study compared with the Primary CT;
-   **Target Lesion:** A measurable lesion selected for monitoring dynamics;
-   **Non-target Lesion:** A lesion not selected as a target but subject to evaluation by the physician;
-   **Subtraction Map:** Additional synthetic series obtained during post-processing.

3.3.3. Scenario for First Version: Comparison of two studies: Primary and Control CT.

## 4. Requirements for the Automated System

### 4.1. General System Requirements

4.1.1. The system must consist of the following main components:

-   DICOM data import module;
-   Quality control and study compatibility module;
-   Image spatial registration module;
-   Subtraction map construction module;
-   Draft conclusion generation module;
-   User interface for physician;
-   Report export module.

### 4.2. Functional Requirements

| ID | Requirement |
| :--- | :--- |
| **F-01** | Import DICOM series of two studies of one patient from local folder, series selection. |
| **F-02** | Automatic compatibility check of CT images. |
| **F-03** | Spatial registration of CT2 and CT1:<br>- Rigid for bone/static areas,<br>- Deformable for chest and abdomen. |
| **F-04** | Construction of subtraction map. |
| **F-05** | Draft Conclusion:<br>- Measurements and % dynamics per lesion and total;<br>- Proposal of response category per RECIST 1.1 rules. |
| **F-06** | Export structured report (PDF; DICOM SR); saving measurements for next time point. |
