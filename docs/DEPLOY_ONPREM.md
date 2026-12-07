# Running Payrolls on your own server (on-premises, with Caddy)

This guide puts the whole system on one Linux server in your office or data centre, reachable at your own domain over HTTPS. Caddy obtains and renews the certificates automatically.

```
Browser ──HTTPS──> Caddy (ports 80/443)
                     ├── payroll.yourcompany.in ──> web (nginx: screens, /api) ──> api (Django)
                     └── files.payroll.yourcompany.in ──> minio (payslips, exports, documents)
                                         api, worker, beat ──> PostgreSQL, Redis, MinIO
```

Everything runs in Docker from `docker-compose.prod.yml`. Only Caddy is exposed to the network. On a Windows server without Docker, use [DEPLOY_WINDOWS.md](DEPLOY_WINDOWS.md) instead.

## 1. What you need

| | Minimum | Comfortable (up to ~5,000 employees) |
|---|---|---|
| CPU / RAM | 2 cores / 4 GB | 4 cores / 8 GB |
| Disk | 40 GB SSD | 100 GB SSD, plus backup space elsewhere |
| OS | Ubuntu 24.04 LTS (any Linux with Docker works) | |

Also:
- **A domain you control**, with two names for this server, e.g. `payroll.yourcompany.in` (the app) and `files.payroll.yourcompany.in` (downloads).
- **An SMTP account** for email (password resets, payslip emails, approvals). Google Workspace, Microsoft 365, Zoho Mail, Amazon SES or your own mail server all work.
- **Ports 80 and 443 reachable from the internet**, so Let's Encrypt can issue certificates. No internet access at all? See [section 8](#8-certificates-without-internet-access).

## 2. DNS and firewall

1. At your DNS provider, create two **A records** pointing to the server's public IP address:
   - `payroll.yourcompany.in` → `203.0.113.10`
   - `files.payroll.yourcompany.in` → `203.0.113.10`
2. If the server is behind an office router or firewall, **forward TCP 80, TCP 443 and UDP 443** to the server's private IP.
3. On the server, allow only what is needed:

   ```
   sudo ufw allow OpenSSH
   sudo ufw allow 80/tcp
   sudo ufw allow 443/tcp
   sudo ufw allow 443/udp
   sudo ufw enable
   ```

   > Docker publishes ports past `ufw`. That is fine here, because only Caddy publishes any (80 and 443). Don't add `ports:` to other services.

Check DNS before going on: `nslookup payroll.yourcompany.in` should return your IP.

## 3. Install Docker and get the code

```
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER        # log out and back in after this

sudo mkdir -p /opt/payrolls && sudo chown $USER /opt/payrolls
git clone https://github.com/ARhero/Payroll_Management.git /opt/payrolls
cd /opt/payrolls
```

## 4. Configure

```
cp deploy/env.prod.example .env.prod
chmod 600 .env.prod
nano .env.prod
```

Fill in every value. Generate the secrets on the server:

```
openssl rand -hex 32                          # DJANGO_SECRET_KEY
openssl rand -hex 24                          # POSTGRES_PASSWORD
openssl rand -hex 24                          # MINIO_ROOT_PASSWORD
openssl rand -base64 32 | tr '+/' '-_'        # FIELD_ENCRYPTION_KEYS
openssl rand -hex 32                          # BLIND_INDEX_KEY
```

> **Back up `.env.prod` somewhere safe and separate**, such as a password manager or an encrypted USB drive. PAN, Aadhaar, bank account and UAN numbers are encrypted with `FIELD_ENCRYPTION_KEYS`. If you lose that key, that data is gone for good, even if you have a database backup.

Keep `SIGNUP_ENABLED=false` unless you want anyone on the internet to be able to create an organisation on your server.

## 5. Start

```
docker compose --env-file .env.prod -f docker-compose.prod.yml up -d --build
```

The first build takes 5 to 10 minutes. Then:

```
docker compose --env-file .env.prod -f docker-compose.prod.yml ps
docker compose --env-file .env.prod -f docker-compose.prod.yml logs -f caddy   # watch certificates
```

`migrate` and `minio-init` show **Exited (0)**: they run once on each start. Everything else should be **running**/**healthy**. Open `https://payroll.yourcompany.in`: you should see the sign-in page with a padlock.

To save typing, add an alias to `~/.bashrc`:

```
alias pr='docker compose --env-file /opt/payrolls/.env.prod -f /opt/payrolls/docker-compose.prod.yml'
```

The rest of this guide uses `pr` for that command.

## 6. Create your company

```
pr exec api uv run --no-sync python manage.py create_organisation \
    --company "Your Company Private Limited" \
    --admin-email you@yourcompany.in --admin-name "Your Name"
```

The command prints a **set-password link** (it is also emailed to you). Open it, choose a password and sign in. The **Getting started** checklist on Home takes you through:

1. company details (PAN, TAN, address and state, PF and ESI codes);
2. branches (their state decides professional tax and LWF);
3. departments and designations;
4. leave types and holidays;
5. payroll settings (pay heads, salary structure, the bank account salaries are paid from);
6. employees, one at a time or imported from a spreadsheet.

Then, in Settings → **Users & roles**, give HR, payroll and finance staff their roles. Turn on two-factor sign-in for admins under Settings → Security.

> **Before paying real salaries:** have your payroll consultant or CA check the statutory rules for the current year: PF and ESI ceilings and rates, PT slabs for your states, LWF, and income-tax slabs. Run one month in parallel with your current payroll and compare the results.

Optional: a platform super-admin login for the Django admin at `/django-admin/`:

```
pr exec api uv run --no-sync python manage.py createsuperuser
```

## 7. Backups (do this on day one)

`deploy/backup.sh` dumps the database and archives the uploaded files into `./backups`, keeping 30 days:

```
chmod +x deploy/backup.sh
./deploy/backup.sh                   # try it once
crontab -e
# add:  30 1 * * * cd /opt/payrolls && ./deploy/backup.sh >> /var/log/payrolls-backup.log 2>&1
```

**Copy `./backups` off the server every day**, with `rsync` to a NAS, `rclone` to cloud storage, or similar. A backup on the same disk doesn't help when the disk fails.

Restoring onto a fresh server (after steps 1–5):

```
pr stop api worker beat
pr exec -T db pg_restore -U payrolls -d payrolls --clean --if-exists < backups/db_2026-12-05_0130.dump
docker run --rm -v payrolls_minio-data:/data -v "$PWD/backups:/backup" alpine \
    sh -c "cd /data && tar xzf /backup/files_2026-12-05_0130.tar.gz"
pr up -d
```

Use the same `.env.prod` as the original server, because the encryption keys must match. Practise a restore once, so you know it works.

## 8. Certificates without internet access

If the server is only reachable inside your office network, Let's Encrypt can't reach it. Choose one:

- **Caddy's own certificate authority.** Add `local_certs` to the global block at the top of `deploy/Caddyfile`.
  - Install Caddy's root certificate on staff computers. Get it with `pr exec caddy cat /data/caddy/pki/authorities/local/root.crt > caddy-root.crt` and distribute it through Group Policy or MDM.
  - The API reaches the file store over HTTPS too, so it must trust that root. Add this line to `.env.prod` (the compose file already gives the API read-only access to Caddy's data), then run `pr up -d`:

    ```
    AWS_CA_BUNDLE=/caddy/caddy/pki/authorities/local/root.crt
    ```
- **Your company's own certificates.** Put them on the server and replace the automatic certificate in each site block with `tls /path/cert.pem /path/key.pem` (mount the folder into the caddy container).
- **Let's Encrypt via DNS challenge.** This works without inbound access, but needs a Caddy image built with your DNS provider's plugin (`xcaddy build --with github.com/caddy-dns/cloudflare`, for example). See the Caddy documentation.

## 9. Updating

```
cd /opt/payrolls
./deploy/backup.sh
git pull
pr up -d --build
```

Migrations run automatically on start. Read `docs/CHANGELOG.md` before each update.

## 10. Day-to-day operations

| Task | Command |
|---|---|
| See status | `pr ps` |
| Follow logs | `pr logs -f api worker` |
| Restart everything | `pr restart` |
| Stop everything | `pr down` (data is kept in Docker volumes) |
| Django shell | `pr exec api uv run --no-sync python manage.py shell` |
| Disk usage | `docker system df` |

**Email check:** use **Forgot password** on the sign-in page. If no email arrives, run `pr logs worker api | grep -i smtp`.

## 11. Troubleshooting

| Symptom | Likely cause |
|---|---|
| Browser says the certificate is invalid, or `caddy` logs show ACME errors | DNS doesn't point at the server yet, or ports 80/443 aren't forwarded. Fix it, then `pr restart caddy`. Let's Encrypt rate-limits repeated failures, so check DNS first. |
| "Too many redirects" | Something in front of Caddy (such as a Cloudflare proxy) terminates HTTPS and talks HTTP to Caddy. Use "Full (strict)" SSL mode, or turn the proxy off for these names. |
| `400 Bad Request` on every page | `APP_DOMAIN` in `.env.prod` doesn't match the address in the browser. |
| Payslip or export downloads fail | `FILES_DOMAIN` has no DNS record or certificate, or a firewall blocks it. Open `https://files.…` directly: an XML "Access Denied" page means it works. |
| `api` keeps restarting | `pr logs api`. "FIELD_ENCRYPTION_KEYS and BLIND_INDEX_KEY must be set" means `.env.prod` is incomplete. |
| Pages load but nothing saves | `pr logs api`. Check that `migrate` finished with exit code 0 (`pr ps -a`). |

## 12. Security checklist

- [ ] `.env.prod` is `chmod 600`, not in git, and backed up offline.
- [ ] Only ports 80 and 443 are open. SSH uses keys, not passwords.
- [ ] `SIGNUP_ENABLED=false` (unless you run a service for other companies).
- [ ] Admin accounts use two-factor sign-in.
- [ ] Daily backups are copied off the server, and a restore has been tested.
- [ ] OS updates are automatic (`sudo apt install unattended-upgrades`).
- [ ] `docs/SECURITY_REVIEW.md` has been read, especially the operations section.
