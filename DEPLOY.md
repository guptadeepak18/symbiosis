# Deploying Symbiosis on a single AWS EC2 instance

Everything runs on one Ubuntu server: nginx (web/HTTPS) → uvicorn (the app) → SQLite file. No other AWS service is needed.

## 1. Launch the instance (AWS Console → EC2 → Launch instance)

| Setting | Value |
|---|---|
| Name | `symbiosis` |
| AMI | **Ubuntu Server 24.04 LTS** (64-bit x86) |
| Instance type | `t3.small` (2 GB RAM) minimum; `t3.medium` for a full class sitting a test together |
| Key pair | Create new (RSA, `.pem`) and download it. You cannot download it again |
| Network | Default VPC, **Auto-assign public IP: Enable** |
| Security group | Create new, with inbound rules: **SSH (22) – My IP**, **HTTP (80) – Anywhere**, **HTTPS (443) – Anywhere** |
| Storage | 20 GiB gp3 |

Then **Elastic IPs → Allocate → Associate** with the instance, so the public address doesn't change when the instance restarts. (An Elastic IP is part of EC2 and is free while attached to a running instance.)

## 2. Point a domain at it (strongly recommended)

Create an **A record** (`symbiosis.yourcollege.edu` → the Elastic IP) at your DNS provider. A domain is what lets you have HTTPS, which you want because students and faculty type passwords into this site. Without one, skip step 5 and see the note there.

## 3. Connect

```bash
chmod 400 symbiosis-key.pem
ssh -i symbiosis-key.pem ubuntu@<ELASTIC-IP>
```
(On Windows 10/11, the same command works in PowerShell. Keep the key file somewhere only you can read.)

## 4. Install

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/guptadeepak18/symbiosis.git /tmp/symbiosis-bootstrap
sudo REPO_URL=https://github.com/guptadeepak18/symbiosis.git bash /tmp/symbiosis-bootstrap/deploy/setup.sh symbiosis.yourcollege.edu
```
Use your domain as the argument, or the Elastic IP if you have no domain. The script installs the packages, creates a `symbiosis` service user, clones the code into `/opt/symbiosis`, builds the Python environment, writes a `.env` with a random `SECRET_KEY` and **prints the initial admin password once**, installs the systemd service and nginx site, enables the firewall (SSH + web only) and schedules a nightly database backup.

(If the repo is private, use a [deploy key or a personal access token](https://docs.github.com/en/authentication) for the clone, or make the repo public.)

Then edit the configuration:

```bash
sudo nano /opt/symbiosis/.env
```
- `ADMIN_EMAIL` – your real email (this becomes the admin login; it is only read when the first admin is created, so set it **before** the first start).
- `ADMIN_PASSWORD` – keep the generated one or choose your own; change it after first login if you like.
- `ANTHROPIC_API_KEY` – from console.anthropic.com. The server uses `AI_PROVIDER=anthropic`.
- Do not use `AI_PROVIDER=cli` on a server: it relies on a personal Claude login on the machine and is meant for local development.

Start it:

```bash
sudo systemctl restart symbiosis
curl http://127.0.0.1:8000/api/health        # → {"ok":true}
sudo journalctl -u symbiosis -f              # live logs (Ctrl+C to leave)
```
Visit `http://<your-domain-or-IP>` and sign in as the admin.

## 5. HTTPS (needs the domain from step 2)

```bash
sudo apt-get install -y certbot python3-certbot-nginx
sudo certbot --nginx -d symbiosis.yourcollege.edu --redirect -m you@yourcollege.edu --agree-tos -n
```
Then switch the login cookie to secure-only and restart:

```bash
sudo sed -i 's/^COOKIE_SECURE=.*/COOKIE_SECURE=true/' /opt/symbiosis/.env
sudo systemctl restart symbiosis
```
Certificates renew automatically (`systemctl list-timers | grep certbot`).

**No domain?** Leave `COOKIE_SECURE=false` and use `http://<IP>`. It works, but passwords travel unencrypted, so treat it as a demo or pilot only. Never `COOKIE_SECURE=true` over plain HTTP: the browser then drops the login cookie and sign-in appears to do nothing.

## 6. First-run checklist
1. Sign in as admin → **AI provider**: confirm it shows the Anthropic provider and no model-policy warnings.
2. **Subjects & syllabus**: create a subject and upload its syllabus (PDF/Word).
3. **Users**: create faculty accounts. Students can register themselves from the landing page.

## Operations

| Task | Command |
|---|---|
| Deploy a new version | `sudo bash /opt/symbiosis/deploy/update.sh` (backs up, pulls, migrates, restarts) |
| Status / restart | `systemctl status symbiosis` · `sudo systemctl restart symbiosis` |
| App logs | `sudo journalctl -u symbiosis -n 200 --no-pager` |
| Where the data is | `/var/lib/symbiosis/symbiosis.db` |
| Backups | nightly 02:15 to `/var/lib/symbiosis/backups/` (14 days kept). Run one now: `sudo -u symbiosis symbiosis-backup` |
| Restore | `sudo systemctl stop symbiosis && sudo -u symbiosis cp /var/lib/symbiosis/backups/symbiosis-YYYY-MM-DD.db /var/lib/symbiosis/symbiosis.db && sudo systemctl start symbiosis` |
| OS updates | `sudo apt-get update && sudo apt-get upgrade -y` (reboot occasionally) |

## Things to know
- **Backups live on the same disk.** If the instance or volume is lost, so are they. Periodically copy them off the server (e.g. `scp -i key.pem ubuntu@IP:/var/lib/symbiosis/backups/*.db .`), and consider an EBS snapshot of the volume from the EC2 console (still EC2, no other service).
- **Run one worker only.** Grading jobs and the test scheduler run inside the app process; the service file is set to `--workers 1`. SQLite plus one process comfortably serves a college cohort. Scaling beyond one server would mean moving to Postgres and a job queue, which is a larger change.
- **Restarts interrupt in-flight AI jobs.** The app marks them failed on startup and the user can retry, so deploy outside exam windows.
- **Cost:** a `t3.small` is roughly US$15–20/month plus storage, plus your Anthropic API usage (the per-day generation cap is `DAILY_GENERATION_CAP` in `.env`).
- **Security:** keep SSH restricted to your IP in the security group, never commit `.env`, and keep `SECRET_KEY` private (changing it signs everyone out).

## Using OpenRouter free models
Instead of the Anthropic lines in `.env`:
```
AI_PROVIDER=openai
OPENAI_BASE_URL=https://openrouter.ai/api/v1
OPENAI_API_KEY=sk-or-v1-...
ALLOW_LOW_TIER_MODELS=true
GRADING_CONCURRENCY=1
OPENAI_REASONING_EFFORT=low
MODEL_GENERATE=nvidia/nemotron-3-ultra-550b-a55b:free,nvidia/nemotron-3.5-super-vl:free,openrouter/free   # max 3 per list
MODEL_GRADE=<same list>
MODEL_FAST=<same list>
```
Free model lists change often; check https://openrouter.ai/models?max_price=0. Free models are rate-limited: **50 requests a day** on an OpenRouter account that has never bought credits, 1000 a day once it has bought at least $10. Each verified test uses many AI calls, so set `ENABLE_VERIFICATION=false` and `ENABLE_DUAL_GRADING=false` to stretch a small quota. Free models are weaker than Claude Sonnet at marking and may log prompts. Use them for a pilot, not for marks that count. Run **Quality → Grader validation** against faculty-marked answers before trusting AI marks.
