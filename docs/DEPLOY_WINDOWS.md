# Running Payrolls on a Windows server (no Docker)

`setup-prod.bat` installs everything on one Windows server and runs the app as Windows services that start at boot. Caddy serves it at your own domain over HTTPS and gets and renews the certificate automatically.

```
Browser ──HTTPS──> Caddy (ports 80/443): screens, /static, and /api + /django-admin ──> API (waitress, 127.0.0.1:8000)
                                                    API, worker, scheduler ──> PostgreSQL 16, Memurai (Redis), C:\ProgramData\Payrolls\files
```

Prefer Linux? Use the Docker guide instead: [DEPLOY_ONPREM.md](DEPLOY_ONPREM.md).

## 1. What you need

| | Minimum | Comfortable (up to ~5,000 employees) |
|---|---|---|
| CPU / RAM | 2 cores / 4 GB | 4 cores / 8 GB |
| Disk | 40 GB SSD | 100 GB SSD, plus backup space elsewhere |
| OS | Windows Server 2025, or Windows 10/11 Pro (64-bit) | |

Also:
- **winget** (Windows Package Manager). It is built into Windows 11 and Windows Server 2025. On older Windows Server, install it first; see [Microsoft's instructions](https://learn.microsoft.com/windows/package-manager/winget/).
- **A domain name** for the app, e.g. `payroll.yourcompany.in`, with a DNS **A record** pointing at the server's public IP.
- **Ports 80 and 443 reachable from the internet**, so Let's Encrypt can issue the certificate. If the server is behind an office router, forward TCP 80, TCP 443 and UDP 443 to it. No internet access at all? See [section 7](#7-certificates-without-internet-access).
- **An SMTP account** for email (password resets, payslips, approvals): Google Workspace, Microsoft 365, Zoho Mail, Amazon SES or your own mail server.
- **Nothing else on ports 80/443.** If IIS is installed, stop it, or remove the "Default Web Site" binding.

## 2. Install

1. Install Git if it isn't there (`winget install Git.Git`), or download the code as a ZIP.
2. Get the code into a folder **without spaces**:

   ```
   git clone https://github.com/ARhero/Payroll_Management.git C:\Payrolls
   ```

3. Double-click **`C:\Payrolls\setup-prod.bat`** and allow administrator access.
4. Answer the questions:
   - the app's web address;
   - an email for certificate notices;
   - your SMTP server, user name and password (or leave it empty for now);
   - your company name and the admin login.

That's it. The script (about 15 to 30 minutes the first time):

| Step | What happens |
|---|---|
| Settings | Writes `backend\.env` with generated secrets (Django key, database password, encryption keys). Only Administrators and SYSTEM can read it. |
| Tools | Installs Git, uv, Python 3.12, Node.js LTS and NSSM, downloads Caddy, and installs MSYS2 + Pango for PDF payslips. |
| Database | Installs PostgreSQL 16 (admin password saved to `C:\ProgramData\Payrolls\secrets`) and Memurai, then creates the `payrolls` database and user. |
| App | Installs the Python packages, creates the tables, collects static files and builds the screens. |
| Services | `Payrolls-API`, `Payrolls-Worker`, `Payrolls-Scheduler` and `Payrolls-Caddy`. They start at boot and restart if they stop. |
| Network | Opens ports 80 and 443 in Windows Firewall. |
| Backups | Adds a scheduled task, "Payrolls backup", that runs every night at 01:30. |
| Your company | Runs `create_organisation`, which prints a set-password link (also emailed). |

Open `https://payroll.yourcompany.in`. You should see the sign-in page with a padlock. Open the set-password link, choose a password and sign in. The **Getting started** checklist on Home takes you through company details, branches, departments, leave and holidays, payroll settings and employees.

You can skip the questions by passing them as options (from an administrator prompt):

```
setup-prod.bat -AppDomain payroll.yourcompany.in -AcmeEmail it@yourcompany.in
```

Other options:
- `-DataDir D:\PayrollsData` keeps data on another drive (default `C:\ProgramData\Payrolls`).
- `-SkipPdf` skips MSYS2; payslips are then stored as HTML.
- `-SkipFirewall` skips the firewall rules.

> **Back up `backend\.env` now**, to a password manager or an encrypted USB drive. PAN, Aadhaar, bank account and UAN numbers are encrypted with the keys in it. If you lose it, that data is gone for good, even if you have a database backup.

> **Before paying real salaries:** have your payroll consultant or CA check the statutory rules for the current year (PF and ESI ceilings and rates, PT slabs for your states, LWF, income-tax slabs), and run one month in parallel with your current payroll.

## 3. Where things are

| What | Where |
|---|---|
| Settings and secrets | `C:\Payrolls\backend\.env` |
| Uploaded and generated files (payslips, documents, exports) | `C:\ProgramData\Payrolls\files` |
| Logs (rotated at 10 MB) | `C:\ProgramData\Payrolls\logs\Payrolls-*.log`, `caddy-access.log`, `backup.log` |
| Backups | `C:\ProgramData\Payrolls\backups` |
| Caddy certificates | `C:\ProgramData\Payrolls\caddy` |
| Python used by the services | `C:\ProgramData\Payrolls\python` |
| PostgreSQL admin password | `C:\ProgramData\Payrolls\secrets\postgres-admin-password.txt` |

Downloads go through links like `https://payroll.yourcompany.in/api/v1/files/<signed token>/`. The app hands them out only to people allowed to see the file, and they expire after 5 minutes (`S3_SIGNED_URL_TTL`).

## 4. Backups

The "Payrolls backup" task writes `db_<date>.dump` (PostgreSQL) and `files_<date>.tar.gz` every night and keeps 30 days. Run it now to check it works:

```
powershell -ExecutionPolicy Bypass -File C:\Payrolls\deploy\windows\backup.ps1
```

**Copy the backups folder off the server every day**, for example with `robocopy` to a NAS in a scheduled task, or to OneDrive or other cloud storage. A backup on the same disk doesn't help when the disk fails. Keep a copy of `backend\.env` with them, stored separately and securely.

To restore onto a fresh server:
1. Run `setup-prod.bat` with the **same `backend\.env`**: copy it into `C:\Payrolls\backend` before running.
2. Then, from an administrator prompt:

```
net stop Payrolls-API & net stop Payrolls-Worker & net stop Payrolls-Scheduler
set PGPASSWORD=<POSTGRES_PASSWORD from backend\.env>
"C:\Program Files\PostgreSQL\16\bin\pg_restore.exe" -h 127.0.0.1 -U payrolls -d payrolls --clean --if-exists C:\path\to\db_2026-12-05_0130.dump
tar -xzf C:\path\to\files_2026-12-05_0130.tar.gz -C C:\ProgramData\Payrolls\files
net start Payrolls-API & net start Payrolls-Worker & net start Payrolls-Scheduler
```

Practise a restore once, so you know it works.

## 5. Updating

```
cd C:\Payrolls
git pull
setup-prod.bat
```

The script keeps your settings and data. It stops the app services, installs new packages, runs migrations, rebuilds the screens and starts everything again. Read `docs/CHANGELOG.md` before each update. Changing the domain or SMTP settings works the same way: edit `backend\.env`, then run `setup-prod.bat`.

## 6. Day-to-day

| Task | Command (administrator prompt) |
|---|---|
| Status | `sc query Payrolls-API` (or open `services.msc` and look for "Payrolls-") |
| Restart the app | `net stop Payrolls-API && net start Payrolls-API` (same for `-Worker`, `-Scheduler`, `-Caddy`) |
| Follow the API log | `powershell Get-Content C:\ProgramData\Payrolls\logs\Payrolls-API.log -Wait -Tail 50` |
| Django shell | `cd C:\Payrolls\backend` then `set DJANGO_SETTINGS_MODULE=config.settings.prod` and `.venv\Scripts\python manage.py shell` |
| Platform admin for `/django-admin/` | same folder and setting, then `.venv\Scripts\python manage.py createsuperuser` |

**Email check:** use **Forgot password** on the sign-in page. If no email arrives, look in `Payrolls-Worker.log` and `Payrolls-API.log` for SMTP errors.

## 7. Certificates without internet access

If the server is only reachable inside your office network, Let's Encrypt can't reach it. Choose one:

- **Caddy's own certificate authority.**
  - Add `local_certs` to the global block at the top of `deploy\windows\Caddyfile`, then run `setup-prod.bat`.
  - Install `C:\ProgramData\Payrolls\caddy\caddy\pki\authorities\local\root.crt` on staff computers as a trusted root, through Group Policy or Intune.
- **Your company's own certificate.** In the Caddyfile's site block, add `tls C:/certs/payroll.crt C:/certs/payroll.key`, then run `setup-prod.bat`.

## 8. Troubleshooting

| Symptom | Likely cause |
|---|---|
| Certificate errors, or `Payrolls-Caddy.log` shows ACME errors | DNS doesn't point at the server yet, or ports 80/443 aren't forwarded. Fix it, then `net stop Payrolls-Caddy && net start Payrolls-Caddy`. Let's Encrypt rate-limits repeated failures, so check DNS first. |
| `Payrolls-Caddy` stops right after starting | Something else uses port 80 or 443 (usually IIS). `netstat -ano \| findstr :443` shows the process ID. |
| "Too many redirects" | A proxy in front of Caddy (such as Cloudflare) terminates HTTPS and talks HTTP to Caddy. Use "Full (strict)" SSL mode. |
| `400 Bad Request` on every page | `APP_DOMAIN` in `backend\.env` doesn't match the address in the browser. |
| `Payrolls-API` keeps restarting | Read `Payrolls-API.log`. "FIELD_ENCRYPTION_KEYS and BLIND_INDEX_KEY must be set" means `backend\.env` is incomplete. |
| Payslips open as web pages instead of PDFs | WeasyPrint can't find Pango. Run `setup-prod.bat` again and read the PDF step's message, or check that `C:\msys64\mingw64\bin` exists. `PDF_BACKEND` in `backend\.env` shows which one is in use. |
| winget not found | See section 1. |

## 9. Security checklist

- [ ] `backend\.env` is backed up offline. Only Administrators and SYSTEM can read it (the script sets this).
- [ ] Only ports 80 and 443 are open to the internet. Remote Desktop is not exposed, or is behind a VPN.
- [ ] `SIGNUP_ENABLED=false`, unless you run a service for other companies.
- [ ] Admin accounts use two-factor sign-in (Settings → Security).
- [ ] Backups are copied off the server daily, and a restore has been tested.
- [ ] Windows Update is on.
- [ ] Redis: Memurai Developer is licensed for development and testing. For production, get a Memurai licence, or point `REDIS_URL` at a Redis server elsewhere.
- [ ] `docs/SECURITY_REVIEW.md` has been read, especially the operations section.
