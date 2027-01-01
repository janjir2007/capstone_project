# Deploy runbook — one Linux server, HTTPS (tasks 6.1 / 6.3 / 8.3)

- **Version:** 1.4 (2026-11-06, task 8.2c: off-server copy, §12) · 1.3 (2026-10-30, task 8.5r: 30-day login cookie, §13) · 1.2 (2026-10-22, task 8.3: own domain, §11) · 1.1 (2026-10-19, tasks 6.3 + 6.4: deployed, §10 results) · **Owner:** Backend Engineer
- **Deployed (6.3):** DigitalOcean droplet, Singapore, Ubuntu 24.04, 1 vCPU / 2 GB → **https://app.geoexpert.mn**
  (task 8.3; the first address https://168.144.143.203.sslip.io now redirects there, §11)
- **Host-agnostic:** any Linux VPS with Docker.
  Sizing: measured on the Mac with the full stack running, **~430 MiB RAM** in total
  (api 261, ui 75, caddy 56, db 39 MiB) → **2 GB RAM** is enough (D-067); **≥ 15 GB disk**
  (images ≈ 2 GB unpacked + build cache + database).
- **What runs** (`docker-compose.prod.yml`): `db` (Postgres 16) · `api` (FastAPI + models) ·
  `ui` (Streamlit) · `caddy` (HTTPS). **Only Caddy is reachable from outside** (ports 80/443).
  The API is private (D-061); only `GET /health` and the login pages `/auth/*` are passed
  through (D-117). Every UI request is first checked by the API (`forward_auth`, §13).

```
phone browser ──HTTPS──> caddy :443 ──(cookie ok?)──> ui :8501 ──HTTP──> api :8000 ──> db :5432
                                   ├──> /health, /auth/* ──────────────> api
                                   └──> forward_auth: GET /auth/check ─> api
```

Below, `dc` means `docker compose -f docker-compose.prod.yml`. Make the alias once per shell:

```bash
alias dc='docker compose -f docker-compose.prod.yml'
```

## 0. Before Sunday (needs Ari)

| Need | Why | If missing |
|---|---|---|
| Server: Ubuntu 22.04/24.04, 2 GB RAM, public IPv4, SSH access | runs everything | — (blocker) |
| Ports **80 and 443** open in the provider's firewall | Let's Encrypt + HTTPS | certificate fails (§8) |
| A name: `app.<company-domain>` with a DNS **A record → server IP** (live: `app.geoexpert.mn`), or no domain: `<server-ip>.sslip.io` | HTTPS needs a name; the phone camera needs HTTPS (D-061) | use sslip.io (works at once, no DNS setup) |
| `UI_PASSWORD` chosen | company login; instructor gets it | — |
| `AUTH_SECRET` (`openssl rand -hex 32`, typed by Ari) | signs the 30-day login cookie (§13) | compose refuses to start |
| Real `GEO_EXPERT_PHONE` (optional) | reminder message contact (D-068) | placeholder 99000000, UI warns |

## 1. Server: install Docker (once)

```bash
ssh root@<server-ip>
export DEBIAN_FRONTEND=noninteractive
apt-get update && apt-get -y upgrade            # security updates first
# Firewall: deny incoming, allow 22/80/443 only. The SSH rule goes in BEFORE enable (no lock-out).
ufw default deny incoming && ufw default allow outgoing
ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp && ufw allow 443/udp && ufw --force enable
# Key-only SSH: a 00- file is read before the provider's 50-cloud-init.conf, so it wins.
printf "PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin prohibit-password\n" \
  > /etc/ssh/sshd_config.d/00-keys-only.conf && sshd -t && systemctl reload ssh
# 2 GB swap: safety margin for image builds on a 2 GB server.
fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
echo "/swapfile none swap sw 0 0" >> /etc/fstab && echo "vm.swappiness=10" > /etc/sysctl.d/99-swappiness.conf
curl -fsSL https://get.docker.com | sh          # official Docker install script (Engine + compose plugin)
docker compose version                          # must print v2.x or newer (6.3: Docker 29.9.1, Compose v5.6.0)
```

Test a NEW ssh login after the SSH change, while the old session is still open. Docker can publish
ports past ufw, but only Caddy publishes any (80/443); db, api and ui publish none.

## 2. Clone the code + `.env`

```bash
# Private repo: read-only deploy key (made on the server, public half added in GitHub ->
# repo Settings -> Deploy keys, "Allow write access" OFF).
ssh-keygen -t ed25519 -N "" -C "ocp-server-deploy" -f ~/.ssh/github_deploy && cat ~/.ssh/github_deploy.pub
printf "Host github.com\n  IdentityFile ~/.ssh/github_deploy\n  IdentitiesOnly yes\n" > ~/.ssh/config
git clone git@github.com:janjir2007/capstone_project.git oil-change-predictor
cd oil-change-predictor
cp .env.prod.example .env
nano .env               # replace every CHANGE_ME: DOMAIN, POSTGRES_PASSWORD, UI_PASSWORD, AUTH_SECRET (OLD_DOMAIN: §11)
chmod 600 .env          # only root can read the secrets
```

`POSTGRES_PASSWORD`: e.g. `openssl rand -base64 24 | tr -d '/+='`. `.env` is git-ignored — never commit it.
`AUTH_SECRET`: `openssl rand -hex 32` (never shared, not even with the instructor).
Compose refuses to start if `DOMAIN`, `POSTGRES_PASSWORD`, `UI_PASSWORD` or `AUTH_SECRET` is empty.

## 3. Model files (from the Mac)

Models are git-ignored (D-015), so they are copied, not cloned. First, **on the Mac**, refresh the
serving numbers (D-069; needs the synthetic data that only exists on the Mac):

```bash
cd ~/Downloads/Capstone/oil-change-predictor
.venv/bin/python -m ml.training.export_serving       # writes models/serving_params.json
```

Then copy exactly the 5 files the API loads (nothing else; no `.pt`, no training output).
Run it from **inside** `models/`: macOS ships `openrsync`, which ignores the `models/./` marker
(6.3: files landed in `models/models/…` and had to be moved).

```bash
cd ~/Downloads/Capstone/oil-change-predictor/models
rsync -avR \
  next_change_model.joblib \
  serving_params.json \
  plate_yolo/yolo26n.onnx \
  plate_ocr/char_cnn.onnx \
  plate_ocr/char_cnn_version.json \
  root@<server-ip>:oil-change-predictor/models/
```

`char_cnn_version.json` says which CNN is served (v1) and its auto-fill threshold (D-089); the
recognizer refuses a CNN file whose hash does not match it (503 + log line).
On the server, check: `ls -R models` shows those 5 files.

## 4. Build, migrate, seed, start

```bash
dc build                                                   # ~3–5 min the first time
dc run --rm api python -m backend.database.migrate                  # starts db; applies 001, 002, 003, 004
dc run --rm api python -m backend.database.migrate                  # again: "nothing to apply" (idempotent)
dc run --rm api python -m backend.database.seed_demo --as-of 2026-10-20   # demo DB for defense day (D-071)
dc up -d
dc ps                                                      # api, db, ui "healthy"; caddy "Up"
```

- `migrate` works on a fresh volume: the db container runs `schema.sql` once, then the script
  applies every missing `backend/database/migrations/*.up.sql` in order, each in its own transaction, and
  records it in `schema_migrations` (D-041, D-069).
- `seed_demo` refuses a database that already has data (never mixes with real records). It prints
  40 trucks, 105 services, segments new 8 / returning 11 / loyal 17 / at risk 4, 8 due reminders
  (as of 2026-10-20; same as docs/guides/demo_data.md).

## 5. Check

```bash
curl https://<DOMAIN>/health                # {"status":"ok","db":"ok"}
dc logs caddy | grep -i "certificate obtained"   # Let's Encrypt worked (first start, ~10–30 s)
```

Then on the **phone** (mobile data, not office Wi-Fi, to test from outside):

1. Open `https://<DOMAIN>` → padlock shown → login page → `UI_PASSWORD`, «Намайг сана» ticked →
   the phone offers to save the password. Close the browser, open again → still logged in (§13).
2. «Хайх» → `1001 УБА` → card: Байнгын, prediction «Загварын таамаглал».
3. «Бүртгэх» → take a photo of a plate (Ari's own car or the printed demo plate, D-078 — never a
   customer's plate on the projector) → the camera opens (it only does on HTTPS) → plate read or
   «гараар оруулна уу» (manual) → no error message.
4. «Сануулга» → due list with «Эрсдэлтэй» group.

## 6. Local rehearsal on the Mac (https://localhost)

Same file, with a separate env file so the dev `.env` is not used. The dev stack can keep running
(different project name `ocp-prod`, no shared ports except 80/443).

```bash
cat > /tmp/prod-local.env <<'EOF'
DOMAIN=localhost
POSTGRES_PASSWORD=local-prod-test
UI_PASSWORD=demo-pass
AUTH_SECRET=local-test-secret-0123456789
EOF
alias dcl='docker compose -f docker-compose.prod.yml --env-file /tmp/prod-local.env'
dcl build && dcl run --rm api python -m backend.database.migrate \
  && dcl run --rm api python -m backend.database.seed_demo --as-of 2026-10-20 && dcl up -d
curl -k https://localhost/health        # -k: Caddy's local certificate is not trusted by curl
open https://localhost                  # Chrome warns once ("Advanced → Proceed")
STACK_AUTH=1 STACK_PASSWORD=demo-pass .venv/bin/pytest -v tests/test_stack_auth.py   # login via Caddy (§13)
dcl down -v                             # remove everything (incl. the test database)
```

## 7. Day-to-day

| Task | Command |
|---|---|
| Update code | `git pull && dc build && dc run --rm api python -m backend.database.migrate && dc up -d` |
| Logs | `dc logs -f api` (or `ui`, `caddy`, `db`) |
| Restart | `dc restart` (data stays in the `pgdata` volume) |
| Backup DB | automatic daily 03:00 (§12); now: `deploy/scripts/backup.sh` → `/root/backups/` |
| Re-seed demo | `dc down && docker volume rm ocp-prod_pgdata && dc up -d db` → §4 migrate + seed → `dc up -d`. **Deletes all data** — demo only, never once real records exist |
| Remove demo data before real use | `deploy/scripts/wipe_demo.sh` (§12: backup first, typed confirmation) |
| Existing DB from before the runner | `dc run --rm api python -m backend.database.migrate --mark-applied 001 002 003` then migrate |

Never `dc down -v` on the server without a backup: `-v` also deletes the certificates volume
(Let's Encrypt allows only a few new certificates per name per week).

## 8. Troubleshooting

| Symptom | Cause → fix |
|---|---|
| Browser: certificate error / `dc logs caddy` shows ACME errors | DNS A record not pointing at the server yet, or port 80/443 closed in the provider firewall. Check `dig +short <DOMAIN>` = server IP; or switch `DOMAIN` to `<ip>.sslip.io` and `dc up -d caddy` |
| `/health` → `{"status":"error","db":"error"}` 503 | db not healthy: `dc ps`, `dc logs db` |
| Card has no prediction / reminders 503 | model files missing or wrong place: `ls -R models`; `dc logs api` shows a `... not loaded from /app/models: ...` warning naming the missing file |
| Plate photo always manual + `dc logs api` shows hash mismatch | `char_cnn.onnx` does not match `char_cnn_version.json` (D-089): copy both again from the Mac |
| `migrate: FAILED: migrations were applied by hand…` | database older than the runner: `--mark-applied` the versions it has (§7) |
| `seed_demo`: `NOT seeded: database is not empty …` | it never writes into a database with data: re-seed only per §7 |
| Login page loops / "connection error" after login | WebSocket blocked by a proxy in front of Caddy (e.g. a provider load balancer): Caddy must be the first hop |
| `api` does not start, log: `AUTH_SECRET must be set too` | `.env` has `UI_PASSWORD` but no `AUTH_SECRET` (or < 16 chars): add it (§2), `dc up -d api` |
| «Нууц үгийг олон удаа буруу оруулсан …» for a worker who typed nothing | someone on the same IP (same Wi-Fi / mobile network) typed 5 wrong passwords: wait 15 min, or `dc restart api` (clears all locks) |
| After login the phone is back on the login page | cookie not saved: page not opened via `https://<DOMAIN>` (the cookie is Secure), or the browser blocks cookies (Settings → Safari → «Block All Cookies» off) |
| Camera button missing on the phone | page opened over `http://` or an IP without HTTPS → use `https://<DOMAIN>` |
| Caddy restarts in a loop, log says `server block without any key is global configuration` | a site address is empty. `OLD_DOMAIN` is optional (compose fills in `old.localhost`); check `dc config \| grep DOMAIN` |

## 9. Managed Postgres instead of the `db` container (option, not used now)

Set `DATABASE_URL` for the `api` service and remove `db` from the file. There is no init script
there, so run `schema.sql` once by hand (`psql "$DATABASE_URL" -f backend/database/schema.sql`), then
`python -m backend.database.migrate` as above.

## 10. Results on the deployed server (tasks 6.3 + 6.4, 2026-10-19)

**6.3 checks:** `/health` from the Mac over the internet → `{"status":"ok","db":"ok"}`; certificate
Let's Encrypt for `168.144.143.203.sslip.io`, valid to 2027-01-17 (Caddy renews it); `http://` → 308
to `https://`; only `/health` reaches the API (other paths get the Streamlit page); ports 5432, 8000,
8501 closed from outside. Build 3 min 36 s; images api 1.14 GB, ui 805 MB; disk 7.4 GB used of 48 GB.

**6.4 latency** (raw numbers: `docs/reports/latency_6_4.json`). Two **separate** measurements, one client,
sequential calls, 10 warm-up calls then 200 timed calls each, all HTTP 200:

| Measurement | Where it runs | P50 | P95 | P99 | Max |
|---|---|---|---|---|---|
| **A1.** `POST /plates/recognize`, round trip (synthetic 12 MP JPEG, no plate → CNN skipped) | on the server, private network → `http://api:8000` | 430 ms | 905 ms | **1,105 ms** | 1,335 ms |
| ↳ A1 model time inside the API (`server_ms`) | same | 158 ms | 353 ms | 464 ms | 544 ms |
| **A2.** `GET /vehicles/{id}/prediction` (demo trucks 1–40) | same | 33 ms | 91 ms | **111 ms** | 129 ms |
| **B.** `GET /health` over HTTPS (new TCP + TLS connection per call) | Ari's Mac in Ulaanbaatar (home Wi-Fi) → internet → Caddy (Singapore) → api → db | 326 ms | 409 ms | **463 ms** | 1,629 ms |

How to read it:
- A = speed of the API itself. Same script as task 7.1c (`ml/tools/latency_bench.py`), run once in a
  throw-away container from the api image; the server has **1 vCPU**, shared by the benchmark and the
  API, so A is ~8× the Mac numbers (7.1c: recognize P99 84 ms, prediction P99 12 ms) and slightly
  pessimistic. Real plate photos add the char-CNN time (not measured here).
- B = what one browser request waits over the internet. Ping Mac → server was 86–163 ms (avg 111);
  a new HTTPS connection needs ~3 round trips (TCP, TLS, request), so B ≈ network, not the server.
  The one 1.6 s maximum was a single slow network call. Measured from Ulaanbaatar (home Wi-Fi);
  a phone on mobile data will differ.
- Not measured: many users at once (concurrency). One process on 1 vCPU serves one plate photo at
  a time; fine for one service desk, re-test before more users.

Re-run A (on the server; the script is not in the image, `git` is not either):
```bash
mkdir -p /root/bench && chmod 777 /root/bench        # then scp ml/tools/latency_bench.py there from the Mac
dc run --rm --no-deps -T -v /root/bench/latency_bench.py:/app/ml/tools/latency_bench.py:ro -v /root/bench:/bench \
  api python -c "import ml.tools.latency_bench as b; b.git_head=lambda:'<commit>'; \
  raise SystemExit(b.main(['--url','http://api:8000','--out','/bench/latency_6_4_server.json']))"
```

## 11. Own domain: app.geoexpert.mn (task 8.3, 2026-10-22)

DNS (done by Ari, not by these steps): A record `app.geoexpert.mn → 168.144.143.203`.

Two values in `.env` decide the addresses (no secret changes, no data touched):
- `DOMAIN=app.geoexpert.mn` → the site. Caddy gets a Let's Encrypt certificate for it on start.
- `OLD_DOMAIN=168.144.143.203.sslip.io` → the old address keeps its certificate (already in the
  `caddy_data` volume) and answers every request with **302 → same path on DOMAIN**, so old links
  and phone bookmarks keep working. Optional; without it nothing is redirected.

On the server (from the repo folder, after `git pull`):

```bash
dig +short app.geoexpert.mn                         # must print 168.144.143.203, else stop (§8)
cp .env .env.bak-8.3                                # rollback copy (stays on the server)
sed -i 's/^DOMAIN=.*/DOMAIN=app.geoexpert.mn/' .env
grep -q '^OLD_DOMAIN=' .env && sed -i 's/^OLD_DOMAIN=.*/OLD_DOMAIN=168.144.143.203.sslip.io/' .env \
  || echo 'OLD_DOMAIN=168.144.143.203.sslip.io' >> .env
grep -E '^(OLD_)?DOMAIN=' .env                      # shows the two lines only, no secrets
dc up -d caddy                                      # recreates only Caddy; db, api, ui keep running
dc logs caddy | grep -iE 'certificate obtained|error'   # wait ~10–30 s for app.geoexpert.mn
```

Check (from the Mac or any machine):

```bash
curl -s https://app.geoexpert.mn/health                               # {"status":"ok","db":"ok"}
curl -sI https://168.144.143.203.sslip.io/health | grep -iE '^HTTP|^location'
#   HTTP/2 302  +  location: https://app.geoexpert.mn/health
curl -sI http://app.geoexpert.mn | grep -iE '^HTTP|^location'         # 308 → https://app.geoexpert.mn/
echo | openssl s_client -connect app.geoexpert.mn:443 -servername app.geoexpert.mn 2>/dev/null \
  | openssl x509 -noout -issuer -subject -enddate                     # Let's Encrypt, CN=app.geoexpert.mn
```

Then §5 on the phone with `https://app.geoexpert.mn` (padlock, login, camera).

Rollback: `cp .env.bak-8.3 .env && dc up -d caddy` (back to the sslip.io address). The redirect
is a 302 (temporary): browsers do not cache it, so a rollback takes effect at once.

**Switch to 301 after 2 weeks stable** (PM review 8.3; earliest 2026-11-05): in `deploy/Caddyfile`
change `temporary` → `permanent`, update `test_old_domain_redirects_to_domain`, commit, then on the
server `git pull && dc up -d --force-recreate caddy` (the Caddyfile is a mounted file; recreate so
Caddy reads it). A 301 is cached by browsers, so after that switch a rollback no longer reaches
phones that already followed it.

## 12. Backups, restore test, removing the demo data (task 8.2)

**What runs:** `deploy/scripts/backup.sh` = `pg_dump` inside the `db` container → gzip →
`/root/backups/oil_change_<YYYY-MM-DD_HHMMSS>.sql.gz` (Ulaanbaatar time in the name, mode 600:
the file holds driver names and phones). A backup only counts if the gzip is intact and the dump
reached its last line; then files older than **14 days** are deleted (only `oil_change_*.sql.gz`).
A systemd timer runs it **every day at 03:00 Asia/Ulaanbaatar** (= 19:00 UTC; checked with
`systemd-analyze calendar` on systemd 255 / Ubuntu 24.04); `Persistent=true` catches up after a
power-off. An **encrypted copy goes to OneDrive** every night at 03:20 once the
"Off-server copy" setup below is done (task 8.2c).

Install once (server, repo folder, after `git pull`):

```bash
mkdir -p /root/backups && chmod 700 /root/backups
cp deploy/systemd/ocp-backup.service deploy/systemd/ocp-backup.timer /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now ocp-backup.timer
systemctl list-timers ocp-backup.timer            # NEXT = tomorrow 03:00 UB (19:00 UTC)
systemctl start ocp-backup.service                # one backup now
journalctl -u ocp-backup -n 5 --no-pager          # "backup: OK … (1 kept, 14 days)"
ls -l /root/backups
```

**Restore test** (monthly, and after any change to the database): loads a backup into a
throw-away database in the `db` container, compares every table's row count with the rows in
the dump, then drops it. The live database is only read.

```bash
deploy/scripts/restore_test.sh                           # newest backup; or: deploy/scripts/restore_test.sh <file>
#   table  in_dump  restored  live_now  result  … then "restore_test: OK, 8 tables …" (exit 0)
```

**Real restore** (data lost or wrong; stops the app for a minute):

```bash
dc stop api ui
dc exec -T db sh -c 'dropdb -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
gunzip -c /root/backups/<file>.sql.gz | dc exec -T db sh -c 'psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
dc run --rm api python -m backend.database.migrate         # "nothing to apply" if the backup was current
dc start api ui
```

**Remove the demo data** before real customers (once):

```bash
deploy/scripts/wipe_demo.sh
#   1) runs backup.sh (stops if it fails)  2) lists what is emptied / kept  3) asks you to type
#   WIPE oil_change   -> anything else deletes nothing
```

Emptied: companies, vehicles, service_records, reminders_sent and every table that references
them (found from the foreign keys: today predictions and reminders); ids restart at 1. Kept:
destinations and schema_migrations (the script stops if either would be touched). One
transaction: all or nothing. Undo = "Real restore" above with the backup it names.

### Off-server copy to OneDrive (task 8.2c, plan `docs/archive/plans/8.2c_plan.md`)

**Why:** a fire, a deleted droplet or a lost DigitalOcean account would take `/root/backups` with
it (RISK-23). So every night at **03:20 Ulaanbaatar** (20 min after the backup) the server sends an
**encrypted** copy of every new dump to Ari's OneDrive, folder **GeoExpert-Backups/db**.

**How, in one picture:**

```
03:00 backup.sh ──> /root/backups/oil_change_<date>.sql.gz   (plain, stays on the server)
03:20 offsite_backup.sh:
        check (dump fresh? keys ok? fence ok?) ──> age -R (2 PUBLIC keys) ──> .sql.gz.age
        ──> rclone copyto ──> OneDrive GeoExpert-Backups/db/  ──> size check ──> delete > 30 days
        ──> healthchecks.io ping "ok" (or "/fail" -> email to Ari)
```

- **Encrypted with age.** The server has only the two **public** keys (they can lock, not unlock).
  The private keys are on Ari's Mac and on paper. OneDrive never holds readable customer data.
- **Fence:** the script only ever touches `ocp-offsite:db` (= GeoExpert-Backups/db). The path is
  fixed in the script; it refuses to run if the rclone remote is not fenced (step B6).
- **Kept on OneDrive:** 30 days; the newest 7 copies always stay, however old. Other files in the
  folder are never touched. Deleted copies go to the OneDrive recycle bin.
- **Size:** today's real dump is **7.8 KB** (after the demo wipe; 15–16 KB with demo data), so
  30 copies are well under 1 MB.
- **Catch-up:** if the server was off, the next run uploads every local dump not on OneDrive yet
  (local dumps are kept 14 days).

**Files and where they live** (none of the secret ones ever go into git or a chat):

| File | Where | Secret? |
|---|---|---|
| rclone config (OneDrive token) | server `/root/.config/rclone/rclone.conf`, mode 600 | **yes** |
| 2 public age keys | server `/root/.config/ocp/age_recipients.txt` | no |
| healthchecks ping URL | server `/root/.config/ocp/offsite.env`, mode 600 (template `deploy/offsite.env.example`) | a little |
| Mac private key | Mac `~/ocp-keys/ocp-offsite-ari.key` (600) + password manager | **yes** |
| Paper private key | printed sheet, offline; no file anywhere | **yes** |

**Time needed:** about 45 minutes, once. You need: the Mac (Terminal), an SSH session to the
server as root, and your OneDrive with the folder GeoExpert-Backups (already made, not shared).
Do the parts in order. Each step says what to type, what it does, and how to check it worked.
If a check does not match, **stop** and send the PM the step number and the error line
(never a token, key or URL).

#### Part A — on the Mac

**A1. Install the two tools.**

```bash
brew install rclone age
```

What it does: installs rclone (talks to OneDrive) and age (encrypts / decrypts).
Check: `rclone version` prints `rclone v1.…` and `age --version` prints a version.

**A2. Make a private folder for the keys.**

```bash
mkdir -p ~/ocp-keys && chmod 700 ~/ocp-keys
```

What it does: a folder only you can open. Check: `ls -ld ~/ocp-keys` starts with `drwx------`.

**A3. Make key 1 (the Mac key).**

```bash
age-keygen -o ~/ocp-keys/ocp-offsite-ari.key
```

What it does: writes a new key pair to the file and prints `Public key: age1…`.
Copy that `age1…` line into a note (it is **not** secret). Then lock the file:

```bash
chmod 600 ~/ocp-keys/ocp-offsite-ari.key
```

Check: `ls -l ~/ocp-keys` shows `-rw-------` for the file. Also save the file's content
(`cat ~/ocp-keys/ocp-offsite-ari.key`, 3 lines) as a secure note in your password manager,
then press **Cmd+K** to clear the terminal.

**A4. Make key 2 (the paper key).**

```bash
age-keygen -o ~/ocp-keys/ocp-offsite-paper.key
```

Copy its `Public key: age1…` line into the same note (now you have **two** `age1…` lines).
Print the file (the secret is the line starting `AGE-SECRET-KEY-1`), write on the sheet the date,
"Geo-Expert backup key", and "OneDrive of Ari, folder GeoExpert-Backups/db". Check the print is
readable, put it in an envelope / safe. Keep the file for now: step C4 tests the paper copy,
then deletes the file.

**Never** put a private key (`AGE-SECRET-KEY-…`) on the server, in OneDrive, in git or in a chat.
The server script refuses to run if it finds one.

#### Part B — on the server (SSH as root)

**B1. Check the processor type.**

```bash
uname -m
```

Must print `x86_64` (the rclone download below is for that). Anything else: stop and report.

**B2. Install age and unzip from Ubuntu.**

```bash
apt install -y age unzip
```

Check: `age --version` prints a version.

**B3. Install rclone from the official release, pinned and checksum-checked** (not `apt`: the
Ubuntu package is old, PM decision A3). Pinned version: **v1.75.2** (released 2026-10-09; the
SHA-256 below is the `linux-amd64.zip` line of the release's `SHA256SUMS` file, and a download on
2026-11-06 gave the same value). Type one line at a time:

```bash
RCLONE_VERSION=v1.75.2
RCLONE_SHA256=349ac8fba6ff65d6247043f1750cdcb518ec5d500ef91463a10d37c0ccdf3702
cd /tmp
curl -fsSLO "https://downloads.rclone.org/${RCLONE_VERSION}/rclone-${RCLONE_VERSION}-linux-amd64.zip"
echo "${RCLONE_SHA256}  rclone-${RCLONE_VERSION}-linux-amd64.zip" | sha256sum -c -
```

What it does: the first two lines remember the version and its fingerprint; `curl` downloads the
zip; `sha256sum -c` compares the download's fingerprint with the pinned one.
Check: the last line prints `rclone-v1.75.2-linux-amd64.zip: OK`. If it says `FAILED`: **stop**,
delete the zip, report. Only after `OK`:

```bash
unzip -q "rclone-${RCLONE_VERSION}-linux-amd64.zip"
install -o root -g root -m 755 "rclone-${RCLONE_VERSION}-linux-amd64/rclone" /usr/local/bin/rclone
rm -rf "rclone-${RCLONE_VERSION}-linux-amd64" "rclone-${RCLONE_VERSION}-linux-amd64.zip"
cd ~
rclone version
```

What it does: unpacks, copies the program to `/usr/local/bin` (owner root, everyone may run it),
deletes the download. Check: `rclone version` prints `rclone v1.75.2` on the first line.
(If the SSH session closed in between, type the two `RCLONE_…=` lines again.)
Upgrading later = change both pinned values here on purpose, then repeat B3.

**B4. Connect rclone to OneDrive** (you need the Mac for one step in the middle).

```bash
rclone config
```

Answer the questions like this (wording can differ a little between versions):

| rclone asks | You type |
|---|---|
| `n) New remote` … | `n` |
| name | `ocp-offsite` |
| Storage | `onedrive` (type the word, or its number from the list) |
| client_id, client_secret | press Enter (empty) |
| region | `global` (or its number) |
| access_scopes (may be under "Edit advanced config? y/n" → `y`) | `Files.Read Files.ReadWrite offline_access` |
| any other advanced question | press Enter (keep default; `hard_delete` stays `false`) |
| Use web browser to automatically authenticate? | `n` (the server has no browser) |

rclone now prints a line like `rclone authorize "onedrive" "…"`. On the **Mac**, paste that
**exact** line into Terminal and press Enter. A browser opens: sign in with your Microsoft
account, read the permission page (it should list access to your files and "maintain access";
**not** SharePoint sites; if it does, note it for the report), click **Accept**. The Mac terminal
prints a block starting `{"access_token":`. Select it with the mouse, copy, paste it into the
**server** prompt. Then:

| rclone asks | You type |
|---|---|
| type of connection | `OneDrive Personal` (or its number) |
| drive / "Is that okay?" | `y` |
| keep this remote? | `y` |
| last menu | `q` |

Then on the Mac: **Cmd+K** (clear the terminal) and copy any other text (clears the clipboard).
Never use `rclone config create … token=…` (it would save the token in the shell history).

NEEDS VERIFICATION (report the result): where the menu asks for `access_scopes` in v1.75.2, and
whether rclone works with only these three scopes. If B6 or B10 fails with an "access denied" /
scope error, run `rclone config` again, edit `ocp-offsite`, set access_scopes to
`Files.Read Files.ReadWrite Files.Read.All Files.ReadWrite.All offline_access` (rclone's preset
without SharePoint), redo the browser step, and tell the PM.

**B5. Lock the rclone config.**

```bash
chmod 600 /root/.config/rclone/rclone.conf
ls -l /root/.config/rclone/rclone.conf
```

Check: the line starts with `-rw-------` and shows `root root`. Do **not** `cat` this file.

**B6. Fence rclone into the folder GeoExpert-Backups.** First find the folder's ID:

```bash
rclone lsjson --dirs-only ocp-offsite: | grep '"Name":"GeoExpert-Backups"'
```

What it does: lists your OneDrive's top folders (only on your screen) and keeps the line for
GeoExpert-Backups. Copy the value after `"ID":"` up to the next `"` (looks like
`ABC123…!101`; not secret). Then (replace `<ID>`):

```bash
rclone config update ocp-offsite root_folder_id '<ID>'
rclone lsf ocp-offsite:
```

Check: `rclone lsf ocp-offsite:` now shows **only** what is inside GeoExpert-Backups (nothing at
first) — **no** Documents, Pictures, etc. Then make the `db` folder:

```bash
rclone mkdir ocp-offsite:db
rclone lsf ocp-offsite:
```

Check: prints `db/`, and on onedrive.com GeoExpert-Backups now has a `db` folder.

NEEDS VERIFICATION: that `lsjson` shows an `ID` and that root_folder_id works on OneDrive Personal.
**If it does not** (lsf still shows Documents etc., or an error): use the PM-approved fallback.
Remove the fence line (`rclone config update ocp-offsite root_folder_id ''`, then check
`rclone lsf ocp-offsite:` shows your top folders again, including `GeoExpert-Backups/`), then
`rclone mkdir ocp-offsite:GeoExpert-Backups/db`, and in step B8 add the line
`OFFSITE_FENCE=fixed_path`. The script then uses only `ocp-offsite:GeoExpert-Backups/db` and
refuses any other path. Report which way you used.

**B7. Put the two PUBLIC keys on the server.**

```bash
mkdir -p /root/.config/ocp && chmod 700 /root/.config/ocp
nano /root/.config/ocp/age_recipients.txt
```

In nano type (paste) the two `age1…` lines from your note, one per line (a first line
`# Mac key, paper key` is allowed). Save: **Ctrl+O**, Enter, **Ctrl+X**. Then:

```bash
chmod 600 /root/.config/ocp/age_recipients.txt
grep -c '^age1' /root/.config/ocp/age_recipients.txt
```

Check: prints `2`. (The script refuses anything else, and refuses any `AGE-SECRET-KEY` line.)

**B8. Alert setup (healthchecks.io).** In a browser: sign up at healthchecks.io (free plan; read
the plan's limits once — NEEDS VERIFICATION), **Add Check** → name `ocp-offsite`, Period **1 day**,
Grace **2 hours**, email = your address. Copy its ping URL (`https://hc-ping.com/…`). On the server:

```bash
cd ~/oil-change-predictor && git pull
cp deploy/offsite.env.example /root/.config/ocp/offsite.env
chmod 600 /root/.config/ocp/offsite.env
nano /root/.config/ocp/offsite.env
```

Put the URL after `OFFSITE_PING_URL=` (no spaces, no quotes). If you used the fallback in B6,
also remove the `# ` in front of `OFFSITE_FENCE=fixed_path`. Save (Ctrl+O, Enter, Ctrl+X).
Check: `grep -c '^OFFSITE_PING_URL=https://hc-ping.com/' /root/.config/ocp/offsite.env` prints `1`.
The URL lives only in this file: not in git, not in the app `.env`, not in a chat.

**B9. Install the timer.**

```bash
cp deploy/systemd/ocp-offsite.service deploy/systemd/ocp-offsite.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now ocp-offsite.timer
systemctl list-timers ocp-offsite.timer
systemd-analyze calendar "*-*-* 03:20:00 Asia/Ulaanbaatar"
```

What it does: copies the two unit files, makes systemd read them, turns the timer on.
Check: `list-timers` shows NEXT at 19:20 UTC (03:20 Ulaanbaatar); `systemd-analyze` shows
"Next elapse" … `19:20:00 UTC`.

**B10. First run now.** The script needs a dump younger than 3 h, so make one first:

```bash
systemctl start ocp-backup.service
systemctl start ocp-offsite.service
journalctl -u ocp-offsite -n 5 --no-pager
rclone lsf ocp-offsite:db
```

Check: the journal shows `offsite: OK uploaded N (oil_change_…, 8K) -> ocp-offsite:db, N kept,
0 deleted` and `offsite: ping sent`; `rclone lsf` lists the `.sql.gz.age` names; healthchecks.io
shows the check green. Also run once and send the output (one line, names only):
`rclone backend features ocp-offsite: | grep -i hash` (NEEDS VERIFICATION that OneDrive's
`QuickXorHash` is listed: then rclone also checks the hash after each upload).

#### Part C — restore test on the Mac (now, then first week of every month)

This proves the copies can really be opened. It needs Docker Desktop running. Nothing readable is
left behind: temp folder + throw-away database in memory, both deleted at the end.

**C1. Mac rclone remote, read-only (once).** Same as B4, on the Mac, with these differences:
name `ocp-offsite`, access_scopes **`Files.Read offline_access`** (read-only), "Use web browser"
**`y`** (the browser opens directly). Then fence it like B6 (same folder ID):
`rclone config update ocp-offsite root_folder_id '<ID>'` and check `rclone lsf ocp-offsite:`
prints only `db/`. (Fallback way from B6: skip the fence and run C2 with
`OFFSITE_FENCE=fixed_path` in front.) No rclone on the Mac? You can also download a
`.sql.gz.age` file from onedrive.com and pass its path in C2.

**C2. Run the test.**

```bash
cd ~/Downloads/Capstone/oil-change-predictor
deploy/scripts/offsite_restore_test.sh --key ~/ocp-keys/ocp-offsite-ari.key
```

(or with a downloaded file: `deploy/scripts/offsite_restore_test.sh --key ~/ocp-keys/ocp-offsite-ari.key ~/Downloads/oil_change_<…>.sql.gz.age`)

What it does: downloads the newest copy, decrypts it with your key, loads it into a throw-away
Postgres 16 container, compares rows per table, deletes everything.
Check (**pass** = all of these): last line `offsite_restore_test: OK, N tables, every row count
matches, dump 0 days old`; every table line ends `OK`; the `top level of ocp-offsite:` line shows
only `db/`; exit code 0 (`echo $?` prints `0`). The output has only table names and numbers:
send it to the PM as it is. A dump more than 2 days old is **not** a pass (the nightly upload is
not working).

**C3. Keep one copy offline** (R1): after the monthly test, copy the tested `.age` file from
onedrive.com to a USB stick. It is encrypted, so this is safe.

**C4. Test the paper key once (now), then delete its file.**

```bash
deploy/scripts/offsite_restore_test.sh --key ~/ocp-keys/ocp-offsite-paper.key
```

Check: same OK as C2. Now type the `AGE-SECRET-KEY-1…` line **from the printed sheet** into a
new file and test that too (this proves the print is readable):

```bash
nano /tmp/paper-test.key
chmod 600 /tmp/paper-test.key
deploy/scripts/offsite_restore_test.sh --key /tmp/paper-test.key
```

Check: OK again (if "could not decrypt": a typo, compare with the sheet). Then delete both files:

```bash
rm /tmp/paper-test.key ~/ocp-keys/ocp-offsite-paper.key
```

Empty the printer queue. From now on the paper sheet is the only copy of key 2.

#### Part D — test the alert once

```bash
mv /root/.config/ocp/age_recipients.txt /root/.config/ocp/age_recipients.off
systemctl start ocp-offsite.service
journalctl -u ocp-offsite -n 3 --no-pager
```

Check: `offsite: FAILED step=check recipients file … missing`, and within a few minutes an
email from healthchecks.io says the check is **down**. Put the file back and run again:

```bash
mv /root/.config/ocp/age_recipients.off /root/.config/ocp/age_recipients.txt
systemctl start ocp-offsite.service
journalctl -u ocp-offsite -n 3 --no-pager
```

Check: `offsite: OK uploaded 0 …` and healthchecks.io is green again. Only after B10, C2, C4 and
D all passed is 8.2c done.

#### Day to day: what the log lines mean

`journalctl -u ocp-offsite -n 20 --no-pager` shows one clear line per night.

| Line | Meaning | What to do |
|---|---|---|
| `offsite: OK uploaded 1 (…) -> ocp-offsite:db, 30 kept, 1 deleted` | all good | nothing |
| `FAILED step=check newest dump … h old / is empty - did ocp-backup run?` | the 03:00 backup did not run or failed | `journalctl -u ocp-backup -n 20 --no-pager` |
| `FAILED step=check … recipients / rclone config / folder fence …` | a setup file was changed | redo that setup step (B5–B7) |
| `FAILED step=check dump … is damaged` | an old local dump is broken; others were uploaded | report; it ages out after 14 days |
| `FAILED step=list` or `step=upload` | OneDrive or the token does not work | try `rclone lsf ocp-offsite:db`; if it says the token is invalid or expired: `rclone config reconnect ocp-offsite:` (NEEDS VERIFICATION on a server without a browser), else redo B4 + B6 |
| `FAILED step=verify remote X bytes, local Y bytes` | the upload arrived broken | nothing is deleted; the next run re-uploads it; report if it repeats |
| `offsite: WARNING ping failed` | healthchecks.io not reachable | the backup itself is fine |

Nothing is ever deleted from OneDrive in a run that failed. Missed nights are uploaded by the next
good run (up to 14 days back).

**If the server may have been broken into:** the OneDrive token on it can reach your **whole**
OneDrive (no folder-only token exists for a personal account, plan §2a). At once: on
account.microsoft.com → Privacy → apps and services that can access your data (exact menu name
NEEDS VERIFICATION), remove rclone; change your Microsoft password.

**Restore from the off-site copy** (server gone): on a new server do §1–§4, then on the Mac
decrypt the newest copy (`age -d -i ~/ocp-keys/ocp-offsite-ari.key -o dump.sql.gz <file>.age`,
in a local folder, **not** in a OneDrive / iCloud folder), copy `dump.sql.gz` to the server
(`scp`), and follow "Real restore" above. Delete the Mac copy afterwards.

## 13. Login: 30-day "remember me" and logging everyone out (task 8.5r, D-117)

**How it works.** One shared password (`UI_PASSWORD`), checked by the **API** (not Streamlit):

- `https://<DOMAIN>/auth/login` is a plain HTML form, so the phone can save the password.
- «Намайг сана» (ticked by default) → cookie `ocp_session` for **30 days** on that phone/computer
  (HttpOnly, Secure, SameSite=Lax). Unticked → until the browser closes.
- Caddy asks the API (`forward_auth` → `/auth/check`) before **every** request to the UI,
  including Streamlit's websocket. No valid cookie → login page, then back to the same screen.
- The cookie is **signed** with a key made from `AUTH_SECRET` + `UI_PASSWORD`. Nothing is stored
  on the server, so a single phone cannot be logged out from here, but **all** can (below).
- 5 wrong passwords from one IP → that IP is locked for 15 minutes (even the right password).
- «Гарах» (home, at the bottom) deletes the cookie on that phone only.

### First deploy of 8.5r (once)

```bash
git pull
echo "AUTH_SECRET=$(openssl rand -hex 32)" >> .env   # BEFORE build/up; Ari runs this on the server
dc build && dc up -d                                  # api now reads UI_PASSWORD + AUTH_SECRET, ui none
curl -s -o /dev/null -w "%{http_code}\n" https://<DOMAIN>/            # 302 (to /auth/login)
curl -s -o /dev/null -w "%{http_code}\n" https://<DOMAIN>/vehicles/1  # 302 too: data routes stay private
```

Everyone logs in once more (old Streamlit sessions do not carry over). No migration.

### How to log everyone out (e.g. a worker leaves)

Change the password. Every cookie made with the old one stops working at once.

```bash
cd ~/oil-change-predictor
nano .env                    # UI_PASSWORD=<new password>   (do not touch AUTH_SECRET)
dc up -d api                 # recreates the api container with the new value (~10 s)
dc logs --tail 20 api        # "Application startup complete", no AUTH_SECRET error
curl -s -o /dev/null -w "%{http_code}\n" https://<DOMAIN>/   # 302 = login is asked again
```

Then give the new password to the workers who stay (in person or by phone, not in a group chat).
Each phone logs in once and is remembered for 30 days again.

- Only the **api** container reads `UI_PASSWORD` (`ui` does not need a restart).
- Lost or stolen phone: same procedure; there is no per-phone logout.
- `AUTH_SECRET` is changed only if `.env` itself may have leaked: new value
  (`openssl rand -hex 32`) + `dc up -d api` also logs everyone out.
- Rollback: put the old `UI_PASSWORD` back + `dc up -d api` — cookies made before the change work again
  (they are still valid for their 30 days), cookies made with the new password stop.

## 14. Messenger km bot (task 9.15a-2, plan `docs/archive/plans/9.15a_plan.md`)

Deployed **switched off** (`MESSENGER_ENABLED=false`): nothing changes for users until Meta is set up.
The bot only answers drivers who write first (D-131); replies go out within Meta's 24 h window.

### What this deploy changes

- **Migration 011** (5 `messenger_*` tables, `plate_mismatch`, channel `messenger`). It must run
  **before** the new API starts: the new `POST /services` writes a ref code into `messenger_refs`.
- **Caddy:** one new public path, `/messenger/webhook` (no login; the API refuses every POST that
  Meta did not sign, before reading it). Every other API route stays private (`tests/test_deploy.py`).
  `log_skip` keeps the path out of Caddy's access log (the verify token is in its query string).
- **New `.env` values** (names in `.env.prod.example`, all empty / false there). Real values only in the
  server `.env`, never in git, never in a chat:

| Name | What | Where from |
|---|---|---|
| `MESSENGER_ENABLED` | `true` = the bot works. Default `false` | — |
| `MESSENGER_OTN_ENABLED` | `true` = One-Time Notification reminders (needs `MESSENGER_ENABLED`). Default `false` | PM decides after the OTN check (step 11) |
| `META_APP_SECRET` | checks Meta's signature | App settings → Basic → App Secret |
| `META_VERIFY_TOKEN` | webhook set-up password | you make it: `openssl rand -hex 32` |
| `META_PAGE_TOKEN` | sends the replies | Messenger settings → Page access token |
| `META_PAGE_ID` | the Page's number | Page → About / Messenger settings |
| `META_GRAPH_VERSION` | Graph API version, e.g. `v26.0` (the only place it is set) | app dashboard |

`MESSENGER_ENABLED=true` with any `META_*` empty → the API **does not start** (`dc logs api` names the
missing setting, never a value).

### Deploy (Ari, on the server)

```bash
cd ~/oil-change-predictor
git pull
dc build
dc run --rm api python -m backend.database.migrate        # applies 011 — BEFORE `up`
dc up -d                                         # api + caddy pick up the new code / Caddyfile
dc restart caddy                                 # re-reads the Caddyfile (mounted read-only)
curl -s -o /dev/null -w "%{http_code}\n" "https://app.geoexpert.mn/messenger/webhook?hub.mode=subscribe&hub.verify_token=x&hub.challenge=1"
#   403 = public path reached the API, wrong token refused
curl -s -o /dev/null -w "%{http_code}\n" -X POST https://app.geoexpert.mn/messenger/webhook -d '{}'
#   403 = unsigned POST refused
curl -s -o /dev/null -w "%{http_code}\n" https://app.geoexpert.mn/vehicles/1   # 302: data routes still private
```

Daily cleanup (event ids > 7 days, expired «Зөв үү?» questions), once:

```bash
cp deploy/systemd/ocp-messenger-cleanup.service deploy/systemd/ocp-messenger-cleanup.timer /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now ocp-messenger-cleanup.timer
systemctl list-timers ocp-messenger-cleanup.timer      # NEXT = 03:30 Ulaanbaatar
systemctl start ocp-messenger-cleanup.service && journalctl -u ocp-messenger-cleanup -n 5
#   "messenger cleanup: 0 seen ids, 0 expired questions deleted"
```

Rollback (back up first, §12): check out the previous commit, then run the down file by hand
(`backend.database.migrate` only applies; it deletes `plate_mismatch` readings and `messenger` reminders first —
see the file) and remove its record:

```bash
dc exec -T db psql -U oil -d oil_change --single-transaction -v ON_ERROR_STOP=1 < backend/database/migrations/011_messenger.down.sql
dc exec -T db psql -U oil -d oil_change -c "DELETE FROM schema_migrations WHERE version = '011'"
```

### Meta set-up (after the deploy above; plan §8)

1. Confirm you are admin of the Geo-Expert Facebook Page. Note the **Page ID**. Page username =
   `WolfCenterMongolia` (`MESSENGER_PAGE_USERNAME`, 9.15a-3).
2. business.facebook.com → Settings → Security Center: is the business verified? (needed for App Review later)
3. developers.facebook.com → Create app (Business) → add the **Messenger** product.
4. Messenger settings → connect the Page → generate the **Page access token**.
5. App settings → Basic → **App Secret** (show → copy).
6. Server `.env` (append with `>>` or `nano`; also keep a copy in the password manager):
   `META_APP_SECRET`, `META_PAGE_TOKEN`, `META_PAGE_ID`, `META_GRAPH_VERSION`, `META_VERIFY_TOKEN`
   (`openssl rand -hex 32`), then `MESSENGER_ENABLED=true` → `dc up -d --force-recreate api`
   → `dc logs --tail 20 api` ("Application startup complete").
7. Webhook: callback `https://app.geoexpert.mn/messenger/webhook` (= `DOMAIN` in the server `.env`; never the
   old sslip.io address — Meta would get a redirect), Verify Token = the same value → Verify and save.
   Subscribe the Page to `messages`, `messaging_postbacks`, `messaging_referrals`.
8. **Rotate the verify token** (P5): new `openssl rand -hex 32` in `.env` **and** in the dashboard field
   (verify again), `dc up -d --force-recreate api`.
9. Check the **Get Started** button (a new thread delivers the ref only through it):
   `dc exec api python -m backend.tools.messenger_get_started` sets it only if missing (task 9.15a-3 section below).
10. App roles → add testers; each accepts on developers.facebook.com. Until App Review only role users can
    use the bot (dev mode).
11. OTN: check in the Page / app settings whether One-Time Notification can still be requested; tell the PM.
    Only then `MESSENGER_OTN_ENABLED=true` (its format is UNVERIFIED, test with a tester first).

### Task 9.15a-3 deploy: m.me link in the km-check SMS, «Шалгах» list, Get Started

- **Migration 012** (`odometer_readings.reviewed_at`, nullable; no data changed). Run it before `up`.
- **New `.env` value** `MESSENGER_PAGE_USERNAME=WolfCenterMongolia` (the Page username, not a secret).
  Empty = the km-check SMS has no link. The link is added only while `MESSENGER_ENABLED=true`.
- Texts change: reminder = TXT-1 B (2 SMS), km check ends «Wolf Oil: {phone}», bot's unknown-plate reply.

```bash
cd ~/oil-change-predictor
git pull
grep -q '^MESSENGER_PAGE_USERNAME=' .env || echo 'MESSENGER_PAGE_USERNAME=WolfCenterMongolia' >> .env
dc build
dc run --rm api python -m backend.database.migrate        # applies 012 — BEFORE `up`
dc up -d
dc logs --tail 20 api                            # "Application startup complete"
```

Get Started check (needs `META_PAGE_TOKEN` and `META_GRAPH_VERSION` in `.env`; Meta allows 10 calls per
10 minutes). It reads the Page's current button + greeting and prints them (never the token). The bot
answers every postback, so a button that is already there (e.g. set earlier by n8n) is **left as it is**;
only a missing one is set (payload `GET_STARTED`, plus our greeting if the Page has none):

```bash
dc exec api python -m backend.tools.messenger_get_started
#   current: get_started payload = '…'
#   current: greeting = '…'
#   OK: Get Started is set and the bot answers it (every postback) — nothing changed
```

`FAILED: HTTP 400, code 190 (OAuthException) …` = the Page token is wrong or expired (step 4 again).

### After every deploy or outage

Meta disables the webhook after about an hour of failed deliveries. After a long deploy or a server
outage: App dashboard → Messenger → Webhooks — if it shows disabled / unsubscribed, verify again and
re-subscribe the three fields (step 7). Messages sent meanwhile are still in the Page inbox.

Logs show only the event type and result (`messenger event: asked`, `saved`, `not_km`, …), never a PSID,
message text, token or secret.

## 15. One-time switch to the new folder structure

The clean-structure change moved `src/`, `scripts/` and `configs/` into `backend/`, `frontend/`, `ml/` and
`deploy/`. The systemd units on the server hold the OLD paths, so **after pulling, backups and the Messenger
cleanup fail until step 3 is done**. Do all steps in one go, not near 03:00-04:00 (backup time).
No database change: same volume, no new migration. `data/`, `models/` and `.env` stay where they are.

```bash
cd /root/oil-change-predictor
# 1) A fresh backup with the old script, BEFORE pulling. Note the commit for a rollback.
scripts/backup.sh && git rev-parse --short HEAD
# 2) New code + images
git pull
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d
# 3) Refresh ONLY the units that are already installed (installs nothing new)
for f in deploy/systemd/*.service; do
  t="/etc/systemd/system/$(basename "$f")"; [ -e "$t" ] && cp "$f" "$t"
done
systemctl daemon-reload
# 4) Check
docker compose -f docker-compose.prod.yml ps
systemctl start ocp-backup.service && systemctl status ocp-backup.service --no-pager
grep -rlE 'predictor/scripts/|src\.' /etc/systemd/system/ocp-* || echo "no old paths left"
```

If a unit was edited by hand on the server, compare it first: `diff <repo unit> <installed unit>`.

Rollback: `git checkout <commit from step 1>`, then repeat build, `up -d` and step 3.

## 16. Airtable tasks 1 + 2: deploy, cleanup, going back (migration 014)

**Done on 2026-12-27:** server on `0459abd`; cleanup changed 7 km, 2 prices and 19 plates; 64 services. Do not run the
cleanup again. The steps stay here for going back.

Do the steps in order, one at a time. If a result differs from "You should see", stop. Pick a quiet time, not
03:00-04:00 (backup time). The app may stop for about a minute in step 5. `<server login>` and `<old commit>` are
placeholders: never write the real login, an address, a password or a plate in this file.

**1. Look first** (only reads). Log in to the server, then:

```bash
cd ~/oil-change-predictor
alias dc='docker compose -f docker-compose.prod.yml'
git status -sb; git rev-parse --short HEAD; df -h /
dc exec -T db psql -U oil -d oil_change -c "SELECT count(*) FILTER (WHERE odometer_km IN (111111,1111111,11111111)) AS fake_km, count(*) FILTER (WHERE price_mnt BETWEEN 1 AND 9999) AS low_prices FROM service_records"
```

You should see: `## main`, a commit code, free disk space, then `7` and `2`. Write the commit code down: it is
`<old commit>`, the way back. Other counts mean new wrong records: update the cleanup file first.

**2. First backup, and check that it can be restored**

```bash
systemctl start ocp-backup.service; journalctl -u ocp-backup -n 5 --no-pager
[ -d deploy/scripts ] && T=deploy/scripts || T=scripts      # old or new folder structure (section 15)
$T/restore_test.sh
```

You should see: `backup: OK ...`, then `OK` on every table and `restore_test: OK, ... every row count matches the
dump`. The test uses a temporary database and only reads the live one.

**3. Merge the pull request on GitHub** and wait until CI on `main` is green. This changes nothing on the server.
Undo: a pull request that reverts the merge.

**4. Get the code and build**

```bash
git pull && dc build
dc run --rm api python -m backend.database.migrate --dry-run
```

You should see: only `would apply 014_odometer_flags.up.sql`. If another migration is listed, stop.
Undo: `git checkout <old commit> && dc build && dc up -d`.

**5. Update the database, start, refresh the systemd units.** The units are needed if the server still had the old
folders: without them the nightly backup fails (section 15). Copying them again does no harm, but a unit edited
by hand on the server is overwritten: compare it first with `diff`.

```bash
dc run --rm api python -m backend.database.migrate && dc up -d
for f in deploy/systemd/*.service; do
  t="/etc/systemd/system/$(basename "$f")"; [ -e "$t" ] && cp "$f" "$t"
done
systemctl daemon-reload
dc ps
grep -rlE 'predictor/scripts/|src\.' /etc/systemd/system/ocp-* || echo "no old paths left"
```

You should see: `applied 014_odometer_flags.up.sql`, every container `Up`, and `no old paths left`.
Undo: "Going back" below.

**6. Quick check on the phone.** Start a service in the live app, but do not press «Хадгалах»: it would save a real
record. Price `1224` shows 1 224 000₮; the tick «Спидометр ажиллахгүй» turns the km field off. Leave the form, then
open «Сануулга» and one truck card: both open without an error.

**7. Second backup, and check it** (this also proves that the backup works with the new folders)

```bash
systemctl start ocp-backup.service; journalctl -u ocp-backup -n 5 --no-pager
deploy/scripts/restore_test.sh
```

You should see: the same OK lines as in step 2.

**8. Cleanup.** The two files are not in git (the first one has real plates). Copy them from the Mac, project folder:

```bash
scp docs/plans/airtable_2_cleanup.sql local/airtable_2_cleanup_undo.sql <server login>:
```

Then on the server:

```bash
dc exec -T db psql -U oil -d oil_change -v ON_ERROR_STOP=1 < ~/airtable_2_cleanup.sql
```

You should see: `km 7`, `price 2`, a `plate` count, and `COMMIT` as the last line. Any other count of km or prices
gives an error and changes nothing. Undo (puts back the old km, prices and plate spelling):

```bash
dc exec -T db psql -U oil -d oil_change -v ON_ERROR_STOP=1 < ~/airtable_2_cleanup_undo.sql
```

**9. Final check**

```bash
dc exec -T db psql -U oil -d oil_change -c "SELECT count(*) FILTER (WHERE odometer_km IN (111111,1111111,11111111)) AS fake_km, count(*) FILTER (WHERE price_mnt BETWEEN 1 AND 9999) AS low_prices, count(*) FILTER (WHERE odometer_broken) AS broken FROM service_records"
rm ~/airtable_2_cleanup.sql
```

You should see: `0`, `0`, and `7` (more if the crew has already used the tick). On the phone, one of the 7 trucks
shows «Спидометр ажиллахгүй» in its history. At the next real service, check the price on the success screen.

### Going back after step 5, without losing a service

Do not restore the backup: it would delete everything saved after it. To undo the cleanup too, do that **first**
(step 8). Continue to `git checkout` only if the database command ended with `DELETE 1` and no error.

```bash
systemctl start ocp-backup.service                    # keep the newest state too
dc stop ui api                                        # nobody saves during the switch
(cat backend/database/migrations/014_odometer_flags.down.sql;
 echo "DELETE FROM schema_migrations WHERE version = '014';") \
  | dc exec -T db psql -U oil -d oil_change --single-transaction -v ON_ERROR_STOP=1
git checkout <old commit> && dc build && dc up -d
for f in deploy/systemd/*.service; do
  t="/etc/systemd/system/$(basename "$f")"; [ -e "$t" ] && cp "$f" "$t"
done
systemctl daemon-reload
```

What happens to the records:

| Service | After going back |
|---|---|
| normal, saved before or after the deploy | unchanged |
| «Спидометр ажиллахгүй» | kept, with oil, price and payment. The old app shows «0 мц», like a mine truck, and gives **no reminder**: call these trucks yourself |
| «Тоолуур солисон» | kept with its km; the old app reminds after 75 days |
| cleaned-up made-up km | stays without a km (as «Спидометр ажиллахгүй»); the old values are in `cleanup_airtable_2` |

List the broken trucks: `SELECT v.identifier, s.service_date, s.driver_phone FROM odometer_flags_undo u JOIN
service_records s ON s.id = u.service_id JOIN vehicles v ON v.id = s.vehicle_id WHERE u.odometer_broken;`

**Forward again:** `git checkout main`, then steps 4 and 5. Migration 014 puts every tick back and removes the «0 мц».

## 17. Airtable task 3: debt rules, contracts, wrong payer (migration 015)

**Done on 2026-12-27:** server on `b046cb3`, 64 services unchanged. Still open: step 7, no contract company was added yet.
The steps stay here for going back. Same rules as section 16: one step at a time, stop if a result differs, not 03:00-04:00.
`<...>` are placeholders: never write a real login, plate, phone or company in this file.

**1. Look first** (only reads)

```bash
cd ~/oil-change-predictor
alias dc='docker compose -f docker-compose.prod.yml'
git status -sb; git rev-parse --short HEAD; df -h /
dc exec -T db psql -U oil -d oil_change -c "SELECT count(*) AS services, count(*) FILTER (WHERE driver_phone IS NULL) AS no_phone FROM service_records"
```

You should see: `## main`, a commit code (this is `<old commit>`), free disk space, and two counts. Write them down.

**2. Backup, and check it**

```bash
systemctl start ocp-backup.service; journalctl -u ocp-backup -n 5 --no-pager
deploy/scripts/restore_test.sh
```

You should see: `backup: OK ...` and `restore_test: OK, ... every row count matches the dump`.

**3. Merge the pull request on GitHub** and wait until CI on `main` is green. The server does not change.

**4. Get the code and build**

```bash
git pull && dc build
dc run --rm api python -m backend.database.migrate --dry-run
```

You should see: only `would apply 015_debt_rules.up.sql`.
Undo: `git checkout <old commit> && dc build && dc up -d`.

**5. Test the migration on a copy of the live database** (the live one is not touched; the app keeps running)

```bash
N=$(ls -1t /root/backups/oil_change_*.sql.gz | head -n 1); M=backend/database/migrations/015_debt_rules
dc exec -T db createdb -U oil copy_015 < /dev/null
gunzip -c "$N" | dc exec -T db psql -q -U oil -d copy_015 -v ON_ERROR_STOP=1 > /dev/null
for step in start up down up; do
  [ $step = start ] || dc exec -T db psql -q -U oil -d copy_015 --single-transaction -v ON_ERROR_STOP=1 < $M.$step.sql || break
  echo "$step: $(dc exec -T db psql -At -U oil -d copy_015 -c "SELECT count(*), sum(price_mnt), count(paid_at), count(driver_phone) FROM service_records" < /dev/null)"
done
dc exec -T db dropdb -U oil copy_015 < /dev/null
```

You should see: four lines, `start`, `up`, `down`, `up`, with exactly the same numbers and no `ERROR`. The first number
is the number of services from step 1. Otherwise stop: nothing live has changed.

**6. Update the live database.** The app is off for about a minute: the old app must not save during the change.

```bash
dc stop ui api
dc run --rm api python -m backend.database.migrate && dc up -d
dc ps
```

You should see: `applied 015_debt_rules.up.sql` and every container `Up`. If the migration fails, nothing was changed:
`git checkout <old commit> && dc build && dc up -d`.

**7. Add the contract companies**, one command per company. Without this only «Жолооч» can be chosen.

```bash
dc exec api python -m backend.tools.company_contract on "<company>"                      # no end date
dc exec api python -m backend.tools.company_contract on "<company>" --until <YYYY-MM-DD> # last day, included
dc exec api python -m backend.tools.company_contract list
```

You should see: `on: <company>: ...`. `(new company added)` means that the name was not in the database: check the
spelling. To change the end date, run `on` again. Undo, or contract ended early: `off "<company>"`. After `off` or the
last day, old debts stay and can be marked paid; only new debt is refused.

**8. Check on the phone, without saving.** Start a service with a price: «Төлсөн» / «Төлөөгүй» appears and nothing is
chosen. «Төлөөгүй» shows the phone and «Төлөгч»; «Компани» shows the right companies. Leave the form. Open a truck with
an old unpaid service: it opens as before. Then make a backup again (step 2).

### Correct a wrong payer

The app cannot change the payer of a saved service. First find the service id (the number after `#`), then look at the
preview, and only then add `--yes`:

```bash
dc exec api python -m backend.tools.fix_payer show "<plate>"
dc exec api python -m backend.tools.fix_payer driver <service id>
dc exec api python -m backend.tools.fix_payer company <service id> --company "<company>" --name "<approver>" --position "<job>" --phone <approver phone>
```

You should see: a `before:` and an `after:` line, and `NOT saved: this was only a preview`. If both lines are right,
repeat the same command with `--yes` at the end: `saved`. It never changes the price, the payment or the date. The
contract must have been running on the day of the service. A service from before this update has no payer and is refused.
The old values are kept in the table `payer_changes`. Undo: run the command again with the old payer.

### Going back after step 6, without losing a service

Do not restore the backup: it would delete everything saved after it.

```bash
systemctl start ocp-backup.service                    # keep the newest state too
dc stop ui api
(cat backend/database/migrations/015_debt_rules.down.sql;
 echo "DELETE FROM schema_migrations WHERE version = '015';") \
  | dc exec -T db psql -U oil -d oil_change --single-transaction -v ON_ERROR_STOP=1
git checkout <old commit> && dc build && dc up -d
```

Continue to `git checkout` only if the output ended with `DELETE 1` and no error. Every service, price, payment and phone
stays. The old app shows a company's debt as the truck's debt; the payers, approvers and contracts wait in
`debt_rules_undo` and `company_contracts_undo`.

**Forward again:** `git checkout main`, then steps 4 to 6. Migration 015 puts the payers and contracts back.

## 18. Airtable task 5: filters, filter list from Airtable (migration 016)

**Done:** server on `2537ec7`, 66 services. The steps stay here for going back. Same rules as sections 16 and 17: one step at a time, stop if a result differs, not 03:00-04:00 and not
07:30. `<...>` are placeholders: never write a real token, base ID, plate or phone in this file.

**1. Create the token** (on the computer, in Airtable)

1. Open https://airtable.com/create/tokens → «Create new token». Name: `oil app read only`.
2. Scopes: add **only** `data.records:read`. Nothing with `write`.
3. Access: add **only** the base «ГЭ CRM V2», not "all workspaces".
4. Create it. It is shown once: keep the page open until step 2 is done. Not in a chat, a photo or a note.

The base ID is in the address bar when the base is open: the part that starts with `app`, up to the next `/`.
Undo, or somebody saw the token: delete it on the same page and create a new one.

**2. Put both into the server's `.env`**

```bash
cd ~/oil-change-predictor
alias dc='docker compose -f docker-compose.prod.yml'
nano .env        # add at the end:  AIRTABLE_READ_TOKEN=<token>   and   AIRTABLE_BASE_ID=<base id>
chmod 600 .env; grep -cE '^AIRTABLE_(READ_TOKEN|BASE_ID)=.' .env
```

You should see: `2` (only a count: the values are not printed). The running app does not change.

**3. Look first** (only reads)

```bash
git status -sb; git rev-parse --short HEAD; df -h /
dc exec -T db psql -U oil -d oil_change -c "SELECT count(*) AS services, sum(price_mnt) AS prices FROM service_records"
```

You should see: `## main`, a commit code (this is `<old commit>`), free disk space, and two numbers. Write them down.

**4. Backup, and check it**

```bash
systemctl start ocp-backup.service; journalctl -u ocp-backup -n 5 --no-pager
deploy/scripts/restore_test.sh
```

You should see: `backup: OK ...` and `restore_test: OK, ... every row count matches the dump`.

**5. Merge the pull request on GitHub** and wait until CI on `main` is green. The server does not change.

**6. Get the code, build, and read Airtable without saving**

```bash
git pull && dc build
dc run --rm api python -m backend.database.migrate --dry-run
dc --profile sync run --rm airtable-products python -m backend.airtable.products --check
```

You should see: only `would apply 016_service_filters.up.sql`, then `Airtable: 77 filters. Nothing was saved.` (about 77).
`ERROR: ...` says what is wrong: the token, its access, or the base ID. Do not go on before this works: with an empty list
nobody can choose «Манайхаас».
Undo: `git checkout <old commit> && dc build && dc up -d`.

**7. Test the migration on a copy of the live database** (the live one is not touched; the app keeps running)

```bash
N=$(ls -1t /root/backups/oil_change_*.sql.gz | head -n 1); M=backend/database/migrations/016_service_filters
dc exec -T db createdb -U oil copy_016 < /dev/null
gunzip -c "$N" | dc exec -T db psql -q -U oil -d copy_016 -v ON_ERROR_STOP=1 > /dev/null
for step in start up down up; do
  [ $step = start ] || dc exec -T db psql -q -U oil -d copy_016 --single-transaction -v ON_ERROR_STOP=1 < $M.$step.sql || break
  echo "$step: $(dc exec -T db psql -At -U oil -d copy_016 -c "SELECT count(*), sum(price_mnt), count(price_mnt), count(paid_at) FROM service_records" < /dev/null)"
done
dc exec -T db psql -At -U oil -d copy_016 -c "SELECT count(*) FROM service_records WHERE total_mnt IS DISTINCT FROM price_mnt" < /dev/null
dc exec -T db dropdb -U oil copy_016 < /dev/null
```

You should see: four lines, `start`, `up`, `down`, `up`, with exactly the same numbers and no `ERROR`, then `0` (no old
service got another total). The first two numbers are those of step 3. `NOTICE: relation "products" already
exists, skipping` at the last `up` is fine. Otherwise stop: nothing live has changed.

**8. Update the live database and copy the list.** The app is off for about a minute.

```bash
dc stop ui api
dc run --rm api python -m backend.database.migrate && dc --profile sync run --rm airtable-products
dc up -d; dc ps
```

You should see: `applied 016_service_filters.up.sql`, `airtable products: 77 filters, before 0` and every container `Up`. If
the migration fails, nothing was changed: `git checkout <old commit> && dc build && dc up -d`. If only the copy fails, the
app works, but «Манайхаас» shows «Фильтрийн жагсаалт хоосон байна.»: repeat the copy command.

**9. Copy the list every day at 07:30**

```bash
cp deploy/systemd/ocp-airtable-products.* /etc/systemd/system/ && systemctl daemon-reload
systemctl enable --now ocp-airtable-products.timer
systemctl start ocp-airtable-products.service; journalctl -u ocp-airtable-products -n 5 --no-pager
systemctl list-timers ocp-airtable-products.timer --no-pager
```

You should see: `airtable products: 77 filters, before 77` and the next run, 07:30 in Ulaanbaatar. Undo:
`systemctl disable --now ocp-airtable-products.timer`.

**10. Check on the phone, without saving.** Start a service: «Фильтр» is asked and nothing is chosen. «Манайхаас» shows the
real filters; search one by its code. Leave the form. Open a truck with an old service: same amount as before, no «Фильтр
засах». Then make a backup again (step 4).

### When the list is wrong or old

- A new filter in Airtable appears the next morning, or at once with `systemctl start ocp-airtable-products.service`.
- The form says «Жагсаалт <date>-нийх» when the copy is more than 3 days old: look at
  `journalctl -u ocp-airtable-products -n 20 --no-pager`. The old list keeps working.
- `ERROR ... far fewer`: Airtable sent less than 3/4 of the last number, so the old list stayed. If many filters were
  really removed: `dc --profile sync run --rm airtable-products python -m backend.airtable.products --force`.
- A new token: change it in `.env`. Nothing has to be restarted.

### Going back after step 8, without losing a service

Do not restore the backup: it would delete everything saved after it.

```bash
systemctl start ocp-backup.service                    # keep the newest state too
systemctl disable --now ocp-airtable-products.timer
dc stop ui api
(cat backend/database/migrations/016_service_filters.down.sql;
 echo "DELETE FROM schema_migrations WHERE version = '016';") \
  | dc exec -T db psql -U oil -d oil_change --single-transaction -v ON_ERROR_STOP=1
git checkout <old commit> && dc build && dc up -d
```

Continue to `git checkout` only if the output ended with `DELETE 1` and no error. Every service stays. The old app knows one
price, so it shows the total (service + filters) as the price: the debts stay right. The filters wait in `service_items`
and `service_filters_undo`.

**Forward again:** `git checkout main`, then steps 6 to 9. Migration 016 takes the filters out of the price again, once. If
the price was changed in the old app meanwhile, that amount stays the total.

## 19. Airtable task 4: app → Airtable, one way (migration 017)

Not deployed yet. Same rules as sections 16 to 18: one step at a time, stop if a result differs, not 03:00-04:00 and not
07:30. `<...>` are placeholders: never write a real token, base ID, plate, phone or money total in this file.
The app keeps running, and nothing is sent before step 10.

**1. Create the write token** (on the computer, in Airtable)

1. Open https://airtable.com/create/tokens → «Create new token». Name: `oil app sync write`.
2. Scopes: `data.records:read`, `data.records:write`, `schema.bases:read`. Nothing else.
3. Access: **only** the base «ГЭ CRM V2», not "all workspaces".
4. Create it. It is shown once: keep the page open until step 2 is done. Not in a chat, a photo or a note.

Airtable has no "write but not delete" scope: this token could delete records, although our code has no such request. Keep it
like a password. Undo, or somebody saw it: delete it on the same page. The read-only token of section 18 stays.

**2. Put it into the server's `.env`**

```bash
cd ~/oil-change-predictor
alias dc='docker compose -f docker-compose.prod.yml'
nano .env        # add at the end:  AIRTABLE_WRITE_TOKEN=<token>
chmod 600 .env; grep -cE '^AIRTABLE_(READ_TOKEN|WRITE_TOKEN|BASE_ID)=.' .env
```

You should see: `3` (only a count). The running app does not change.

**3. Look first** (only reads)

```bash
git status -sb; git rev-parse --short HEAD; df -h /
dc exec -T db psql -U oil -d oil_change -c "SELECT count(*) AS services, sum(total_mnt) AS total FROM service_records"
```

You should see: `## main`, a commit code (this is `<old commit>`), free disk space, two numbers. Write them down. `N` = the
number of services that are **not** in Airtable yet = services here − 64 (with 66 services, N is 2).

**4. Backup, and check it**

```bash
systemctl start ocp-backup.service; journalctl -u ocp-backup -n 5 --no-pager
deploy/scripts/restore_test.sh
```

You should see: `backup: OK ...` and `restore_test: OK, ... every row count matches the dump`.

**5. Merge the pull request on GitHub** and wait until CI on `main` is green. Then get the code and build:

```bash
git pull && dc build
dc run --rm api python -m backend.database.migrate --dry-run
```

You should see: only `would apply 017_airtable_sync.up.sql`. Undo: `git checkout <old commit> && dc build`.

**6. Test the migration on a copy of the live database**

```bash
F=$(ls -1t /root/backups/oil_change_*.sql.gz | head -n 1); M=backend/database/migrations/017_airtable_sync
dc exec -T db createdb -U oil copy_017 < /dev/null
gunzip -c "$F" | dc exec -T db psql -q -U oil -d copy_017 -v ON_ERROR_STOP=1 > /dev/null
for step in start up down up; do
  [ $step = start ] || dc exec -T db psql -q -U oil -d copy_017 --single-transaction -v ON_ERROR_STOP=1 < $M.$step.sql || break
  echo "$step: $(dc exec -T db psql -At -U oil -d copy_017 -c "SELECT count(*), sum(total_mnt), count(paid_at) FROM service_records" < /dev/null)"
done
dc exec -T db dropdb -U oil copy_017 < /dev/null
```

You should see: four lines, `start`, `up`, `down`, `up`, with exactly the same numbers and no `ERROR`.

**7. Update the live database, start the new app, copy the products**

```bash
dc run --rm api python -m backend.database.migrate && dc up -d && dc ps
dc --profile sync run --rm airtable-products
```

You should see: `applied 017_airtable_sync.up.sql`, every container `Up`, and `airtable products: 77 filters, before 77, 3 oils`
(about 77). `ERROR: no oil ...`: this «Дотоод код» or its «Ангилал» is missing in «Бүтээгдэхүүн»; correct it there and
repeat. On the phone the filter list must show no oil.

**8. Check the fields, then take a snapshot**

```bash
dc --profile sync run --rm airtable-sync python -m backend.airtable.sync --check
```

You should see: `airtable sync: 6 tables, 46 fields, 0 problems`. Otherwise it names the field; nothing was written.
Now in Airtable: open the base → base history (clock, top right) → «Snapshots» → «Take a snapshot». It must be in the list.
(Restoring a snapshot makes a **new** base. It is the last resort; the normal way back is `--undo`.)

**9. Dry run: read everything, write nothing.** Only on your own screen; do not copy it into a chat, it shows customers.

```bash
dc --profile sync run --rm airtable-sync python -m backend.airtable.sync --dry-run
```

| Look at | It must be |
|---|---|
| Line `Airtable now` | The services, total, paid, debt and litres you know from Airtable |
| Line `app: already in Airtable` | `64`. Its amounts differ from the line above only by what was changed in the app since the import |
| Line `app: new` | `N` services |
| `Үйлчилгээ: N to create`, `Борлуулалт: N to create` | The same `N` twice |
| `Харилцагч`, `Машин`: to create | Only customers and trucks of the new services, or ones you know are missing |
| Each `CHANGE` with old → new | Right, one by one. Above all «Үнэ» and «Төлсөн дүн» |
| `To look at` | Read each line. `NOT SENT` must be solved in Airtable first |

Stop if one old service is to be **created**, or a price change is not explained. Nothing has happened yet.

**10. The first sync** (`N` from step 9)

```bash
dc --profile sync run --rm airtable-sync python -m backend.airtable.sync --first --new <N>
dc --profile sync run --rm airtable-sync
```

You should see: `airtable sync: 66 services sent, 0 failed, ... (run 1: ...)`, then `0 services sent, 0 failed, 0 to look at`.
With another number of new services it stops before writing. If Airtable breaks off in the middle
(`ERROR`), repeat the second command: it continues and makes no second copies.

Undo: `dc --profile sync run --rm airtable-sync python -m backend.airtable.sync --undo 1`. It puts the old values back, where
nobody changed them after us, and lists the created records for you to delete by hand.

**11. Look in Airtable:** 64 + `N` services, no key twice, the old sales still «Өмнөх бүртгэл», and the new services with
customer, truck, sale and oil row. Totals as in step 9.

**12. Turn on the timer**

```bash
cp deploy/systemd/ocp-airtable-sync.* /etc/systemd/system/ && systemctl daemon-reload
systemd-analyze calendar '*-*-* 08..21:00/10:00 Asia/Ulaanbaatar'
systemctl enable --now ocp-airtable-sync.timer
systemctl start ocp-airtable-sync.service; journalctl -u ocp-airtable-sync -n 5 --no-pager
systemctl list-timers ocp-airtable-sync.timer --no-pager
```

You should see: `0 services sent, 0 failed, 0 to look at` and the next run within 10 minutes (between 08:00 and 22:00). Undo:
`systemctl disable --now ocp-airtable-sync.timer`. After the next real service, check that it is in Airtable within 10 minutes.

### Every day

- Log: `journalctl -u ocp-airtable-sync -n 20 --no-pager`. It holds counts only.
- `failed` is not 0, or `to look at` is not 0: run `--dry-run` (step 9); the list at the end says which service and why.
  A refused service is tried again every hour, and at once when it is changed in the app.
- `ERROR Airtable cannot be reached`: nothing to do, the next run continues. `ERROR ... 401`: new token (steps 1 and 2).
- **Do not delete** records the app made, and do not change the key fields («Утасны түлхүүр», «Улсын дугаар», «Үйлчилгээ»,
  «Түлхүүр», «Мөр»). A deleted record is not made again: its service is held back and listed. Restore it from the trash.
- A service deleted in the app stays in Airtable and is listed in `--dry-run`. Delete it there by hand, with its sale and goods.
- «Буцаах» in the app: «Төлсөн дүн» becomes 0 and «Төлсөн огноо» empty, if the app sent them. A payment that was typed or
  imported in Airtable stays and is listed.

### Going back, without losing a service

Turning off the timer is enough: the old app ignores the two tables. Only if the code must go back too:

```bash
systemctl disable --now ocp-airtable-sync.timer
systemctl start ocp-backup.service
(cat backend/database/migrations/017_airtable_sync.down.sql;
 echo "DELETE FROM schema_migrations WHERE version = '017';") \
  | dc exec -T db psql -U oil -d oil_change --single-transaction -v ON_ERROR_STOP=1
git checkout <old commit> && dc build && dc up -d
```

Continue to `git checkout` only if the output ended with `DELETE 1` and no error. The record IDs wait in `airtable_sync_undo`.
**Forward again:** `git checkout main`, build, step 7 and the timer. The next run sends what changed meanwhile.
