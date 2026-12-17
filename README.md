# ZDL

**v3.0.1** · Self-hosted LAN media downloader, BitTorrent frontend, and External Storage workspace for Ubuntu & Debian.

---

## Features

- **Media & Social Queue** — Separate **Standard**, **Instagram**, and **Threads** execution lanes with concurrency controls, domain cookies, custom yt-dlp extractor plugins, and sandboxed Chromium fallback (carousel + DASH muxing + live progress telemetry).
- **BitTorrent via Transmission** — Magnet links and multi-file `.torrent` batches with duplicate-copy protection, file selection, tracker management, and memory/peer ceilings.
- **External Storage Explorer & Cleaner** — Chunked binary uploads, grid/list browser with video/image previews, byte-verified duplicate finder (`DD Mon YY` creation dates + thumbnails), large file scanner, and safe cache/incomplete stage cleanup.
- **Rclone Cloud & Backups** — Interactive remote wizard, cloud-direct streaming downloads, one-time & scheduled `TAR` / `TAR.GZ` / AES-256 `7z` backups, and LAN HTTP/WebDAV/FTP streaming.
- **Host Telemetry & Alerts** — Live CPU/RAM/thermal/disk rings, process drawer, Ookla Speedtest benchmark history & CSV export, structured activity log, and severity-routed Telegram alerts.

---

## Requirements

- **OS / Arch:** `x86_64` Ubuntu 24.04+ or Debian 12+ (Python 3.11+)
- **External Storage:** Existing `exFAT` external drive (the installer **never** formats or partitions a drive)
- **System Disk:** Keep at least `4 GiB` free on `/` for Python dependencies, Deno, and Chromium

---

## One-Step Fresh Installation

On a clean host (no prior `/etc/zedair/config.json`):

```bash
curl -fsSL https://raw.githubusercontent.com/kvaswin382/somedl/v3/setup.sh | sudo bash
```

<details>
<summary>Optional installer flags & manual steps</summary>

Download first to pass options or inspect:

```bash
curl -fsSLO https://raw.githubusercontent.com/kvaswin382/somedl/v3/setup.sh
sudo bash setup.sh --with-speedtest --branch v3
# Flags:
#   --disk /dev/sdX1       Select External Storage without interactive prompt
#   --yes / -y             Skip confirmation prompt
#   --no-browser           Skip Playwright + Chromium extractor installation
#   --no-local             Skip Avahi mDNS + port 80 http://zed.local proxy
#   --with-speedtest       Install checksum-verified Ookla Speedtest CLI
#   --branch <name>        Clone a specific Git branch (default: v3)
```

Recover your first-run administrator setup key anytime before account creation:

```bash
sudo cat /etc/zedair/setup-key
```

</details>

Open **`http://zed.local`** (or **`http://<HOST-IP>:8787`**) on your LAN and create your administrator account with the setup key.

---

## Upgrading Existing Installations

Run from your Git checkout directory (**never** inside `/opt/zedair`). Existing External Storage data, mount config, queue database, sessions, and settings are preserved, and an automatic rollback backup is saved under `/var/backups/zedair/`:

```bash
git pull --ff-only
sudo bash upgrade.sh
```

Refresh your browser (`Ctrl+F5`) and verify `Settings → About` displays **`v3.0.1`**.

Rollback if needed:

```bash
sudo ls /var/backups/zedair
sudo bash upgrade.sh --rollback /var/backups/zedair/<TIMESTAMP>
```

---

## Migrating to Another System

Full zero-data-loss migration instructions (both **Rclone Encrypted Backup** and **Direct SSH/rsync** workflows, preserving External Storage UUID mappings, SQLite state, cookies, plugins, and Transmission torrents) are documented in [**`MIGRATION.md`**](MIGRATION.md).

---

## Operations & Optional Modules

| Task | Command |
| --- | --- |
| Check service status | `sudo systemctl status zedair zedair-transmission --no-pager` |
| Tail live service logs | `sudo journalctl -u zedair -n 100 --no-pager` |
| Restart web server | `sudo systemctl restart zedair` |
| Enable `http://zed.local` | `sudo bash /opt/zedair/setup-local.sh` |
| Install/repair Chromium | `sudo bash /opt/zedair/install-browser.sh` |
| Install Ookla Speedtest | `sudo bash /opt/zedair/install-speedtest.sh` |
| Verify External Storage mount | `findmnt /srv/zedair-ssd` |

If `ufw` firewall is enabled, allow LAN access to port `8787` (and port `80` if using `zed.local`) strictly on your private subnet — **never expose ZDL directly to the public internet**.

---

## Documentation Index

- [**Full Host-to-Host Migration Plan**](MIGRATION.md)
- [**AI Agent & Developer Architecture Reference**](AGENT.md)
- [Network Setup & `zed.local` Guide](docs/setup.md)
- [External Storage, Rclone & Backups](docs/storage-cloud.md)
- [Daily Usage & Platform Notes](docs/usage.md)
- [Engine Updates, Unmounting & Troubleshooting](docs/maintenance.md)
- [Engine Internals & Test Suite](docs/development.md)

## Security Note

Never expose ZDL or rclone streaming ports outside your trusted LAN without an authenticated TLS reverse proxy. Engine package upgrades remain manual via CLI commands generated in **Settings → Engines**.

## v3.0.1

- Restore the blue and neutral theme from `improve/rapidapi-review` across v3, including new controls, dialogs, mobile views and dark mode.
- Preserve v3 page structure and functionality. Theme changes are on `v3-gpt`.
