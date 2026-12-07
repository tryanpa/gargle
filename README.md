# Gargle

A search engine for a sandboxed network: crawler + SQLite index + PageRank + web UI.
This search relies on Python stdlib only.

## Install (Debian/Ubuntu VM or Proxmox LXC)

Needs only `python3` (3.9+). No Docker, no pip packages, no internet.

```bash
apt install -y python3
# copy this folder to the VM/container (scp, or a Proxmox shared folder), then:
cd gargle
nano deploy/gargle.conf          # optional: or edit /etc/gargle/gargle.conf after install
sudo ./install.sh
```

The script creates a `gargle` system user, installs to `/opt/gargle`, puts config in
`/etc/gargle/gargle.conf`, stores the index in `/var/lib/gargle/gargle.db`, and enables a hardened
systemd service listening on port 80. Re-running `install.sh` upgrades the code and keeps your config and index.

Then add a DNS A record in your lab DNS (e.g. `search.beach` -> the VM's IP). Students browse to `http://search.beach/`.
An unprivileged LXC container works fine (no nesting or special features required).

### Configuration: `/etc/gargle/gargle.conf`
| Setting | Meaning |
|---|---|
| `GARGLE_ALLOW` | **Crawl scope**: `.suffix`, hostnames, CIDRs. Nothing outside is ever fetched |
| `GARGLE_SEEDS` | Starting URLs |
| `GARGLE_DISCOVER` | CIDRs scanned every 6h for web servers (max /16 each) |
| `GARGLE_PORT` / `GARGLE_HOST` | Listen port (default 80) / address |
| `GARGLE_WORKERS`, `GARGLE_DELAY`, `GARGLE_RECRAWL_HOURS` | Crawler pacing |
| `GARGLE_INSECURE_TLS` | `1` to crawl self-signed HTTPS sites |

After editing: `systemctl restart gargle`.

### Day-to-day
```bash
systemctl status gargle
journalctl -u gargle -f                                   # crawl log
sudo -u gargle python3 -m gargle --db /var/lib/gargle/gargle.db stats   # run from /opt/gargle
systemctl stop gargle && rm /var/lib/gargle/gargle.db*    # wipe the index, then start again
```
Back up with a Proxmox snapshot/backup of the VM, or copy `/var/lib/gargle/gargle.db` while stopped.

### HTTPS (optional)
Gargle serves plain HTTP. For HTTPS, install nginx or Caddy on the same VM, proxy to Gargle, set
`GARGLE_HOST=127.0.0.1`, `GARGLE_PORT=8080`, `GARGLE_TRUST_PROXY=1`, and restart. Students' machines must
trust your lab CA.

## Web UI
- `/` search, `/search?q=` results (phrases in quotes, prefix match on last word)
- `/status` crawler progress and per-site page counts
- `/submit` students suggest a URL (rate-limited 10/hour/IP; ignored unless inside `GARGLE_ALLOW`)
- `/api/search?q=&page=&host=`, `/api/stats`, `/healthz`

## Running by hand
```bash
python3 -m gargle run --allow .beach --seed http://intranet.beach/ --discover 10.20.0.0/24 --port 8080
```
Other commands: `crawl`, `discover`, `serve`, `query`, `rank`, `stats`.

## Safety notes
- Crawler scope is enforced on every fetch and every redirect. It honors robots.txt and `noindex`/`nofollow`.
- Runs as an unprivileged user under a hardened systemd unit (read-only system, 768 MB cap). Output is HTML-escaped with a strict CSP.
- Gargle runs without authentication: anyone who can reach it can search, see status and submit URLs. This is not intended for a production environment where exposure to the internet is expected.
