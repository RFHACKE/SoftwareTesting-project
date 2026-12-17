# Test automation – Wagtail CMS 8.1.1 QA project

| File | Purpose |
|---|---|
| `qa_suite.py` | 82 functional test cases (TC-01 … TC-82), Playwright + requests. Writes `results.json` and one screenshot per test case. |
| `nfr_suite.py` | Non-functional tests: performance, load (1/10/25/50 users), reliability, compatibility (5 device profiles), security configuration, accessibility (axe-core). Writes `nfr_results.json`. |
| `setup_test_fixtures.py` | Creates the test accounts `qa_lock` (lockout test) and `qa_reset` (password-reset test). Run inside the CMS project with `python manage.py shell < setup_test_fixtures.py`. |
| `testdata/` | Upload test files: a valid JPEG/PNG, a text file renamed to `.jpg`, a dummy `.exe`, a text file and a PDF. |
| `fixes/` | The change set applied in the fix cycles (`apply_fixes.sh`, `local.py`, `qa_security.py`, `form_page.html`, `data_fixes.py`, `env_additions.txt`) and the resulting source diff `code_changes.diff`. |

## Prerequisites

* Wagtail bakery demo installed as described in Section 2.3 of the report and running on `http://127.0.0.1:8000`
* Python 3.10+ with `playwright` and `requests`; a Chromium browser (set `QA_CHROME` to its path)
* For `nfr_suite.py` accessibility checks: `npm install axe-core` in this folder (or set `QA_AXE`)
* The Django console e-mail backend, with the server output written to a log file (password-reset tests read the reset link from it)

## Running

```bash
export QA_BASE=http://127.0.0.1:8000 QA_ROUND=1 QA_PW=changeme QA_SERVER_LOG=/path/to/server.log
python qa_suite.py                 # all test cases
python qa_suite.py TC-07 TC-75     # selected test cases (merged into results.json)
QA_CMS_SRC=/path/to/bakerydemo QA_RESTART_CMD="<command that restarts the server>" python nfr_suite.py
```

Other variables: `QA_OUT` (evidence folder, default `../04_Evidence/round<N>`), `QA_API_TOKEN` (token for TC-72; the
public demo token was used in Round 1 and is redacted in all evidence), `QA_BIGDATA` (folder with the boundary-value
PNG files for TC-52/53/81).

The three boundary files (10,485,759 / 10,485,760 / 10,485,761 bytes) are not stored here because of their size; create
them by padding a valid PNG with zero bytes after its end (the files used in this project were 1600×1600 noise PNGs
padded this way), for example:

```python
import shutil
for name, size in [("size_limit_minus1.png", 10485759), ("size_limit_exact.png", 10485760), ("size_limit_plus1.png", 10485761)]:
    data = open("testdata/valid_bread.png", "rb").read()
    open(name, "wb").write(data + b"\0" * (size - len(data)))
```

Restore the baseline database before every round so that results are comparable (see SQAP §4.7).
