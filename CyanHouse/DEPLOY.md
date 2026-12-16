# Ubuntu server setup

Checklist for standing up CyanHouse on a fresh Ubuntu machine (e.g. `cyanserver`).

## 1. Install python3 / pip

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip
```

## 2. Install tmux

```bash
sudo apt install -y tmux
```

## 2b. Install ffmpeg (Movies panel)

The Movies panel transcodes on demand — without these two binaries on `PATH`
the panel's tab still appears but every stream 503s.

```bash
sudo apt install -y ffmpeg
ffmpeg -hide_banner -encoders | grep nvenc    # GPU encoder available?
```

`h264_nvenc` is used automatically when the GPU actually accepts it (probed
once at startup with a one-frame clip — an ffmpeg build listing the encoder
proves nothing if the driver or the card is too old), otherwise it falls back
to `libx264` on the CPU. Force one with `MOVIES_ENCODER` in `config.json`.
Note HEVC *decoding* is separate: a pre-Maxwell-gen2 card (e.g. the Quadro
M2000M) decodes x265 rips on the CPU no matter what, which is the real cost
on a 1080p HEVC file.

## 3. Install a .venv

Shared across the `sharedCode` monorepo, one level above `CyanHouse` (matches
`source ../.venv/bin/activate`):

```bash
cd ~/Documents/sharedCode
python3 -m venv .venv
source .venv/bin/activate
```

## 4. Install requirements.txt

From inside `CyanHouse`, venv still active:

```bash
cd ~/Documents/sharedCode/CyanHouse
pip install -r requirements.txt
```

## 5. Install npm

Ubuntu's `apt` version tends to be old — NodeSource gives a current one. Skip
straight to `sudo apt install -y nodejs npm` instead if you don't care about
the version.

```bash
curl -fsSL https://deb.nodesource.com/setup_lts.x | sudo -E bash -
sudo apt install -y nodejs
cd ~/Documents/sharedCode/CyanHouse/react_ui
npm install
npm run build
```

## 6. Add user to docker's group

```bash
sudo usermod -aG docker $USER
```

Then **log out and back in** — a new terminal in the same session isn't
enough, group membership only refreshes on a fresh login.

## 7. Make sure ports 80 and 443 are open on the server

Router admin panel → port-forwarding rules for external `80` and `443`, both
targeting this machine's LAN IP (`hostname -I` to confirm it). Verify
externally with `canyouseeme.org` (or similar) — testing from inside the same
network can give a false positive via NAT hairpinning.

## 8. Check the `config.json`, `secrets.json` and `users.json` files (top level)

All three are gitignored — they don't come with `git pull` — and each is
created from its `.example`:

- `config.json`: ports, hosts, folders, the Media panel's staging areas.
- `secrets.json`: the API keys and tokens.
- `users.json`: the first users, only for the very first start: the API
  takes them into `users.db` (`<DATA_DIR>/api/data/`) and renames the file
  `users.json.migrated`. From then on users, tokens and permissions are
  managed from Settings → Users (admins only). It may live outside the
  project: set `USERS_FILE` in `config.json` to its path; blank means the
  top-level `users.json`. Leave out `visibility` for yourself: a user with
  every tab becomes an admin.

```bash
cd ~/Documents/sharedCode/CyanHouse
cp config.json.example config.json
cp secrets.json.example secrets.json
cp users.json.example users.json
nano config.json
```

Fill in `config.json` for *this* machine specifically: `PUBLIC_HOST` (the
name from outside), `LAN_HOST` (the dynv6 name set to this machine's LAN
address), `CONTROLS_FN_HOST`/`CONTROLS_FN_PORT`,
`DATA_DIR` (blank unless you want data elsewhere), `LLM_FOOD_MODEL`,
`MOVIES_DIR` (the film library — defaults to `/mnt/earth/Video/Movies`,
see step 11). In `secrets.json`: `SERPER_API_KEY`, `OPENROUTER_KEY`,
`TMDB_API_KEY`, `PLEX_TOKEN`, `DYNV6_TOKEN` (an HTTP token of dynv6, for both names).

Optional movie knobs, all with working defaults: `MOVIES_ENCODER`
(`auto`), `MOVIES_MAX_STREAMS` (`2` concurrent transcodes),
`MOVIES_IDLE_TIMEOUT` (`1800` s before an unread stream is killed — this is
also how long a paused film survives), `MOVIES_SCAN_TTL` (`600` s between
library rescans).

And real user credentials in `users.json` — without them nobody can sign
in (there is no fallback user):

```bash
python3 -c "import secrets; print(secrets.token_hex(16))"   # generate a token
```

```json
{
  "claudio": { "token": "the-token-you-just-generated", "permissions": {} }
}
```

Each user's `permissions` dict optionally takes a `visibility` list (panel
ids: `controls`, `environment`, `personal`, `food`, `calendar`) restricting
which panels/APIs that user can reach — omit it entirely for "sees everything"
(the default). The Media panel is not in that list: with a `visibility` list,
it shows exactly when the `media` list gives at least one of its folders.

## 9. Backend as a service

```bash
sudo nano /etc/systemd/system/cyanhouse-api.service
```

```ini
[Unit]
Description=CyanHouse API (FastAPI backend) in tmux
After=network.target

[Service]
Type=forking
User=claudio
WorkingDirectory=/home/claudio/Documents/sharedCode/CyanHouse
ExecStart=/usr/bin/tmux new -s cyanhouse-api -d '/home/claudio/Documents/sharedCode/.venv/bin/python -m api'
ExecStop=/usr/bin/tmux kill-session -t cyanhouse-api
# The API runs Plex, qBittorrent and pyLoad while the media drive is there
# (api/services/drive_watch.py); when it stops, or dies, they stop with it.
ExecStopPost=-/usr/bin/docker stop cyanhouse-qbittorrent cyanhouse-pyload cyanhouse-earth-dav
ExecStopPost=-/usr/bin/systemctl --no-ask-password stop plexmediaserver.service
Restart=always

[Install]
WantedBy=multi-user.target
```

The two `ExecStopPost` lines, and the API starting Plex and the drive's
mount, need the polkit rule in [EARTH.md](EARTH.md).

```bash
sudo systemctl daemon-reload
sudo systemctl enable cyanhouse-api.service
sudo systemctl start cyanhouse-api.service
```

Check it: `sudo systemctl status cyanhouse-api.service`, or attach to the live
process with `tmux attach -t cyanhouse-api` (detach again with `Ctrl+b d`
without killing it).

## 10. nginx + HTTPS (Docker)

Same reverse-proxy setup as the Windows `nginx/` folder (`/ui`, `/api`),
containerized instead of installing an nginx binary on the box.
Runs with `network_mode: host`, so it reaches the FastAPI backend
(`python -m api`, port `API_PORT` from config.json) on this same machine at
`127.0.0.1:<API_PORT>` — the backend binds loopback only, so nginx is the only
way in and every client reaches it over TLS on 443
unchanged, and binds 80/443 directly on the host.

Prerequisites: Docker + Docker Compose installed, DNS (your `PUBLIC_HOST`
from `config.json`, step 8) pointing at this machine's public IP, and ports
80/443 forwarded to it (step 7, above).

### Render the nginx config

`docker/nginx.conf` and `docker/nginx-bootstrap.conf` are generated,
gitignored files — the tracked source is `docker/nginx.conf.template` /
`docker/nginx-bootstrap.conf.template`, with `${PUBLIC_HOST}`, `${API_PORT}`,
`${CONTROLS_FN_HOST}` and `${CONTROLS_FN_PORT}` placeholders filled in from
`config.json` so the domain/ports live in exactly one place. Render (or
re-render, after editing `config.json` or either `.template`) with:

```bash
python3 scripts/render_nginx_conf.py
```

### First-time cert issuance (one-time, chicken-and-egg problem)

`docker/nginx.conf`'s port-443 server block references a certificate that
doesn't exist yet — nginx refuses to even start with a `ssl_certificate`
pointing at a missing file, which would also take down the port-80 block
needed to serve the ACME challenge. So the very first certificate has to be
obtained with a throwaway HTTP-only nginx first:

```bash
# 1. Bootstrap nginx: HTTP only, just enough to answer the ACME challenge.
docker run --rm -d --name nginx-bootstrap --network host \
  -v "$(pwd)/docker/nginx-bootstrap.conf:/etc/nginx/nginx.conf:ro" \
  -v "$(pwd)/docker/certbot/www:/var/www/certbot:ro" \
  nginx:stable-alpine

# 2. Issue the certificate (writes to /etc/letsencrypt on the host).
PUBLIC_HOST=$(python3 -c "import json; print(json.load(open('config.json'))['PUBLIC_HOST'])")
docker run --rm \
  -v /etc/letsencrypt:/etc/letsencrypt \
  -v "$(pwd)/docker/certbot/www:/var/www/certbot" \
  certbot/certbot certonly --webroot -w /var/www/certbot \
  -d "$PUBLIC_HOST" --email YOUR_EMAIL --agree-tos --no-eff-email --non-interactive

# 3. Tear down the bootstrap container — the real stack takes over from here.
docker stop nginx-bootstrap
```

### Normal operation

```bash
docker compose up -d
```

Starts the real `nginx` (full config, HTTPS + `/ui`/`/api`) and
`certbot` (renews automatically every ~12h, no-ops until the cert is close to
expiry). After editing `config.json` or either `.template` file, re-render
(above) and redeploy with a full recreate rather than a restart, so any
changed bind mounts or volumes actually take effect:

```bash
docker compose down
docker compose up -d
```

Containers use `restart: unless-stopped`, so they also come back
automatically after a reboot as long as the Docker daemon itself is running
(it normally is, via its own systemd service) — no extra systemd unit needed
for those.

### The access log

nginx writes who came to `docker/logs/nginx/access.log` (gitignored), in
nginx's "combined" format with the name asked for, the time taken and the
user the API signed in after (`$upstream_http_x_cyan_user`). What signed-in
users' apps and pages ask by themselves over and over (stats, sync checks,
timed refreshes, Earth folder listings: `$cyan_poll` in the template) is not
logged at all. The server monitor at the site's root reads it as it grows
(`api/services/access_log.py`, the last 60 days in `access.db`).

Every day at 00:05 UTC `scripts/archive_nginx_log.sh` moves the log aside,
has nginx open a new one, and files its lines by day in
`docker/logs/nginx/archive/access-YYYY-MM-DD.log`; days older than 60 are
gzipped, older than two years deleted. It runs from a systemd timer, as
claudio (docker group, for `docker exec … nginx -s reopen`):

```bash
sudo cp systemd/cyanhouse-nginx-logs.service systemd/cyanhouse-nginx-logs.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now cyanhouse-nginx-logs.timer
```

`goaccess docker/logs/nginx/archive/access-*.log --log-format=COMBINED`
still reads them (the fields after the user agent are ignored).


## 11. Mount the Earth drive (NTFS, USB dock)

> **Before you start:** migrate `/var/lib/plexmediaserver/Library/Application Support/Plex Media Server` from the old server — Plex metadata lives there and won't carry over automatically.

Install ffmpeg if needed:
```bash
sudo apt update && sudo apt install -y ffmpeg
```

The fstab entry, folder layout (EARTH shared to the PC, CYAN for this
server), Samba share and Plex notes are all in [EARTH.md](EARTH.md).

### Troubleshooting: the drive randomly disconnects, needs a physical replug

Pangea, Earth's predecessor, was a HDD in a powered Ugreen USB3-to-SATA dock, not an internal SATA
drive. `journalctl -k` shows its USB bridge chip (`idVendor=1f75`, an
Innostor bridge) issuing a `reset SuperSpeed USB device` on an almost exact
10-minute cadence whenever the drive has been idle -- with no correlation to
any actual read/write activity, cron job, or systemd timer on this box.
That points at the dock's own firmware: a built-in idle-link-reset timer
that renegotiates its internal USB<->SATA link to save power. Usually that
renegotiation is harmless, but it occasionally fails outright and drops the
whole USB device, which is what looks like a random disconnect and needs a
physical unplug/replug to recover (that power-cycles the bridge chip).

Workaround: `scripts/keep_earth_awake.py`, run every 5 minutes via crontab
(`crontab -l` to check it's there), writes and `fsync`s a tiny file on
the drive so it never idles long enough for the dock's timer to fire.
It's a mitigation for the dock's firmware behavior, not a real fix -- if a
full disconnect still happens occasionally, a replug is still the recovery.

## 12. Automated database backups (OneDrive via rclone)

Backs up all of `data/` (the three SQLite DBs + food images + anything else
under it, except `data/forecast/`'s regenerable API cache) to OneDrive, once
per server restart rather than on a fixed clock schedule. See
`scripts/backup_dbs.py`'s own module docstring for exactly how retention
works (geometric/logarithmic bucketing, same-day dedup, a rolling `current/`
snapshot) — this section is just the one-time machine setup.

### Install rclone (no root needed — a static binary, not an apt package)

```bash
mkdir -p ~/.local/bin
curl -sL https://downloads.rclone.org/rclone-current-linux-amd64.zip -o /tmp/rclone.zip
cd /tmp && unzip -q rclone.zip && cd rclone-*-linux-amd64
cp rclone ~/.local/bin/rclone && chmod +x ~/.local/bin/rclone
~/.local/bin/rclone version   # confirm it runs
```

### Configure the OneDrive remote (one-time, interactive, needs a browser)

cyanserver is headless, so the OAuth login has to happen on a *different*
machine that has both a browser and rclone installed:

```bash
~/.local/bin/rclone config
```

Walk the wizard: `n` (new remote) → name it exactly `onedrive` → pick
**Microsoft OneDrive** from the storage list (the type string must come out
as `onedrive` — don't confuse it with "OpenDrive", an unrelated service with
a near-identical name in the same list) → leave client_id/client_secret
blank (Enter) → region `1` (global) → tenant blank → "Edit advanced config?"
→ `n` → "Use web browser to automatically authenticate?" → `n` (no browser
here) → it prints a command like:

```
Please run rclone authorize "onedrive" on your machine with web browser access
```

Run *that* on the other machine, sign in, approve access, and it prints a
JSON token blob — paste that back into cyanserver's prompt exactly as
printed (nothing before/after it). Finish by picking the actual
**OneDrive (personal)** drive from the list it shows (not the other
cryptic-GUID / "Bundles_..." entries, which are other apps' hidden storage on
the same account). Verify:

```bash
~/.local/bin/rclone lsd onedrive:
```

Should list your real OneDrive folders. This only needs doing once — the
stored refresh token renews itself silently on every subsequent backup run,
so it won't ask for credentials again as long as the cron job below keeps
running at least occasionally.

### Wire up the backup

```bash
crontab -e
```

Add:

```
@reboot /usr/bin/python3 /home/claudio/Documents/sharedCode/CyanHouse/scripts/backup_dbs.py >> /home/claudio/Documents/sharedCode/CyanHouse/scripts/backup.log 2>&1
```

This is in *your own* crontab (not root's) — the script only reads project
files and writes to `~/backups/cyanhouse/` + OneDrive, nothing that needs
root. Verify after the next restart:

```bash
cat scripts/backup.log                                 # should show "backed up N files to ..."
~/.local/bin/rclone lsf onedrive:CyanHouseBackups/ --dirs-only   # timestamped snapshots + current/
```

To back up on demand without waiting for a restart: `python3 scripts/backup_dbs.py`.

## 13. Daily automatic restart

Root's crontab (not yours — rebooting needs root):

```bash
sudo crontab -e
```

Add:

```
0 3 * * * /usr/sbin/reboot
```

This reboots the *whole machine* at 3am daily, not just the API process —
nginx and any other containers/services on cyanserver go down and back up
with it, not just CyanHouse. Everything that needs to survive a reboot
already does, and needs no further setup:

- `cyanhouse-api.service` is `enabled` (see step 9) and starts on boot.
- The two Docker containers (`cyanhouse-nginx`, `cyanhouse-certbot`) use
  `restart: unless-stopped` (see step 10) and come back once Docker's own
  systemd service starts.
- The reboot itself also fires the `@reboot` backup job from step 12, so the
  daily restart doubles as a daily backup trigger for free.

### Troubleshooting: `cyanhouse-api.service` shows `inactive` but the site half-works

If it was ever manually recovered by starting the tmux session directly
(`tmux new -s cyanhouse-api -d '.../python -m api'`) instead of through
`systemctl`, systemd loses track of it — `systemctl status` will say
`inactive` even though the backend is actually running. Left alone, the
*next* reboot's `systemctl start` will then fail outright, because
`ExecStart`'s `tmux new -s cyanhouse-api` errors out when a session by that
name already exists. Reconcile it:

```bash
tmux kill-session -t cyanhouse-api
sudo systemctl start cyanhouse-api.service
```

Brief downtime during the handoff, then it's back under proper supervision.


## 14. SSH from outside (port 22417, FIDO key only)

The server takes SSH logins only with the FIDO USB key (a Thetis Security
Key, FIDO 2.1; its credential is resident, so it lives on the key itself):
no passwords, no root. `/etc/ssh/sshd_config.d/10-keys-only.conf`:

```
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
```

From the internet it listens on 22417 as well, and only for `claudio`
(`/etc/ssh/sshd_config.d/20-remote.conf`):

```
Port 22
Port 22417
AllowUsers claudio
```

SSH is socket-activated on Ubuntu 26.04: the ports come from this config
only once systemd reads it again.

```bash
sudo sshd -t && sudo systemctl daemon-reload && sudo systemctl restart ssh.socket
ss -tln | grep -E ':(22|22417) '
```

Restarting the socket leaves open sessions alone.

Two more things make 22417 reachable:

* **Router:** a port forwarding for TCP, external `22417` → this machine's
  `22417`. The public name has an IPv4 address only, so no IPv6 rule.
* **NordVPN:** the server sends everything through NordVPN, which would
  send the replies to an outside connection into the tunnel too. The port is
  allowlisted, as 80/443 (nginx), 21115–21120 (RustDesk) and 32400 (Plex)
  are: `nordvpn allowlist add port 22417 protocol TCP`. That is why it is
  22417 on both ends and not 22417 → 22: allowlisting 22 would also send the
  server's own outgoing SSH (`git push` to GitHub) around the VPN.

Connecting, with the key plugged in (touch it when it blinks):

```bash
ssh -p 22417 claudio@cyanhouse.v6.navy     # from anywhere
ssh claudio@192.168.178.192                # at home
```

**A new computer** needs the key's reference file (useless without the key
itself). On Linux or macOS `ssh-keygen -K` reads it off the key (PIN, then a
touch) as `id_ed25519_sk_rk`; move it to `~/.ssh/id_ed25519_sk`. Windows'
OpenSSH (9.x or newer for FIDO keys) fails there with "invalid format": copy
`~/.ssh/id_ed25519_sk` from a computer that has it instead, and restrict it
(`icacls $env:USERPROFILE\.ssh\id_ed25519_sk /inheritance:r /grant:r "$($env:USERNAME):F"`).

On the first connection, check the server's host key against
`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the server:

```
SHA256:Sk7pwiSqF5XiSxXI15rph1i1juQJhDc/lMCAbLg5u6g (ED25519)
```

A different one, or a later "REMOTE HOST IDENTIFICATION HAS CHANGED", means
it is not this server: don't go on.

Not set up, by choice: fail2ban (not running; with the key only, guessing
can't succeed) and a second, backup FIDO key (losing this one locks SSH out
everywhere until someone is at the machine).
