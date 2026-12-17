# Software Testing & QA Semester Project: Wagtail CMS 8.1.1

Quality assurance and testing of an existing open-source CMS, **Wagtail 8.1.1** (Django 6.0.11) with its official
"Wagtail Bakery" demo site (bakerydemo commit b9db427). Testing was carried out on 17 December 2026 in three
execution rounds: a baseline round and two regression cycles.

| Folder | Contents |
|---|---|
| `01_Report/` | Full project report (Word + PDF, 18 sections) and the test-case / defect workbook (Excel) |
| `02_Presentation/` | Presentation slides (PowerPoint + PDF) with speaker notes |
| `03_Panaflex/` | Project banner, 6 ft x 3 ft (print PNG 7200x3600 and vector PDF) |
| `04_Evidence/` | Screenshots per test case and round, `results.json` / `nfr_results.json`, terminal evidence, charts |
| `05_Test_Automation/` | Automated functional and non-functional test suites, test data and the fix change set (see its README) |

## Results at a glance

| | Round 1 (baseline) | Round 2 (regression 1) | Round 3 (regression 2) |
|---|---|---|---|
| Test cases executed | 82 | 80 | 82 |
| Pass rate | 86.6 % | 92.5 % | 97.6 % |

- 19 defects reported (1 Critical, 6 High, 8 Medium, 4 Low); 15 closed (78.9 %), 3 deferred, 1 open.
- All Critical and High defects were fixed and re-tested.
- Verdict: not deployable as shipped by the demo instructions; conditionally suitable after the verified fixes.

## Team

National University of Modern Languages (NUML), Department of Computer Science, BSCS 7th semester.
Course: Software Testing & Quality Assurance. Instructor: Ms. Maryam Mehmood.

| Name | NUML registration ID | Roll no. | Role |
|---|---|---|---|
| Muhammad Abdullah Qureshi | NUML-F23-81067 | BSCS-MP-34 | Test Lead / QA Manager |
| Muhammad Fasseh Hussain | NUML-F23-52381 | BSCS-MP-24 | Test Automation Engineer |
| Zaryab Ansar | NUML-F23-84572 | BSCS-MP-36 | Test Designer |
| Muhammad Ali Choudhary | NUML-F23-86972 | BSCS-MP-40 | Non-Functional Test Engineer |
| Zain Ul Hassan | NUML-F23-80908 | BSCS-MP-33 | Defect Manager |
| Syeda Baseerat Fatima | NUML-S23-66471 | BSCS-MP-12 | Metrics & Documentation Lead |
The public demo API token is redacted in all evidence.
