# Performance

Requirement (PROMPT.md §7): a payroll run for 5,000 employees finishes in under 2 minutes as a background job, with progress shown in the UI.

## How to reproduce

```
cd backend
uv run python manage.py load_test --employees 5000 --month 2026-09
```

The command does the following:
- creates a separate tenant (`loadtest`) with 3 branches in different states, 6 departments and N employees. Each employee gets:
  - a salary from ₹1.8 lakh to ₹30 lakh, so some are under the ESI ceiling and some above the PF ceiling;
  - a bank account;
  - a PAN for 80% of employees;
  - a mix of old and new tax regimes;
- locks attendance for the month, with 5% of employees given two days of loss of pay;
- times each step: processing the payroll run, rendering every payslip, the salary register report, its Excel export and the payroll dashboard.

The organisation is reused by later runs. Locked attendance is never edited, so pick a month that has not been locked yet. Runs are processed but not locked, so a month can be processed again.

## Results (30-11-2026, developer laptop, Windows 11, local PostgreSQL 16, test settings)

| Step | 5,000 employees |
|---|---|
| Seed employees (one-off) | 238.5 s |
| Lock attendance (5,000 monthly summaries) | 32.4 s |
| **Process payroll run** | **14.7 s (≈ 340 employees a second): PASS, target under 120 s** |
| Render payslips (HTML backend) | 17.8 s |
| Salary register report (5,000 rows, 21 columns) | 2.4 s |
| Salary register Excel export (425 KB) | 4.5 s |
| Payroll dashboard | < 0.1 s |

Notes:
- **Processing** loads everything in a few bulk queries: salaries and their lines, attendance summaries, loans, claims, adjustments, FBP, holds, bank accounts and tax context. The engine is pure and runs per employee. Lines are written with `bulk_create` in batches of 250.
- **Progress** for the UI is published through the cache every 250 employees (D-054).
- **Payslips** were measured with the HTML backend. WeasyPrint PDFs cost more per page, which is why generation fans out into 250-payslip Celery tasks: with four workers, 5,000 PDFs take about a quarter of the time of a single worker. Measure the PDF figure on the target hardware with the Docker image, where WeasyPrint's system libraries are installed.
- **Locking attendance** is the slowest monthly step. It runs once a month, before payroll, and stays well within the budget.

## Where to look if numbers regress

- `apps/payroll/services.py::_compute`: the single place that loads inputs for a run; look for per-employee queries creeping in.
- `apps/tax/services.py::TDSContext.load`: the tax context is loaded once per run.
- `apps/attendance/services.py::lock_period`: summaries per employee.
