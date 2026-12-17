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

Group member names, roll numbers, instructor and institution in the documents are placeholders.
The public demo API token is redacted in all evidence.
