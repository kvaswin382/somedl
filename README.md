# ZDL

**v3.4.1** · Self-hosted LAN media downloader, BitTorrent frontend, standalone Reels gallery, multi-drive External Storage, and built-in WireGuard/OpenVPN client for Ubuntu & Debian.

---

## Features

- **Media & Social Queue** — Separate **General**, **Instagram**, and **Threads** execution lanes with concurrency controls, domain cookies, predefined multi-domain folder presets (`Settings → Platforms`, queuing matching URLs directly from Step 1), dedicated **yt-dlp Extractor Plugins** workspace (`Settings → Engines → yt-dlp Plugins`), and sandboxed Chromium fallback (carousel + DASH muxing + live progress telemetry).
- **BitTorrent via Transmission** — Magnet links and multi-file `.torrent` batches with duplicate-copy protection, per-drive selection, file selection, tracker management, and memory/peer ceilings.
- **Multi-Drive External Storage & Overflow Failover** — Mount `/srv/zedair-ssd` plus additional secondary drives (`/srv/zedair-drives/<id>`), choose a default write drive in Settings, and automatically spill over to the next ready drive when space runs low (single-drive setups work out of the box with zero extra configuration).
- **WireGuard & OpenVPN Client (`Settings → VPN`)** — Toggle VPN routing for all downloaders, torrents, extractors, and cloud tools while preserving local LAN & Web UI access; shows live exit IP, location, ISP/ASN, RX/TX throughput, and inline VPN Speedtest comparisons.
- **File Explorer & Cross-Drive Cleaner** — Chunked binary uploads, grid/list browser with video/image previews, cross-drive Move/Copy, byte-verified duplicate finder (`DD Mon YY` creation dates + thumbnails), large file scanner, and safe cache/incomplete stage cleanup.
- **Standalone Reels Player (`/reels`)** — Vertical swipe/scroll media feed across selected folders & subfolders with lookahead preloading, toggleable info overlay, and `/reels/settings`.
- **Rclone Cloud & Backups** — Interactive remote wizard, cloud-direct streaming downloads, one-time & scheduled `TAR` / `TAR.GZ` / AES-256 `7z` backups (`All Drives + System` supported), and LAN HTTP/WebDAV/FTP streaming.
- **Host Telemetry & Alerts** — Live CPU/RAM/thermal/per-drive rings, process monitor, Ookla Speedtest benchmark history & CSV export, structured activity log, and severity-routed Telegram alerts.

---

## Requirements

- **OS / Arch:** `x86_64` Ubuntu 24.04+ or Debian 12+ (Python 3.11+)
- **External Storage:** Existing `exFAT` external drive for Primary Storage (`ext4` also supported for secondary drives; the installer **never** formats or partitions a drive)
- **System Disk:** Keep at least `4 GiB` free on `/` for Python dependencies, Deno, and Chromium

---

## One-Step Fresh Installation

On a clean host (no prior `/etc/zedair/config.json`):

```bash
curl -fsSL https://raw.githubusercontent.com/kvaswin382/somedl/main/setup.sh | sudo bash
```

<details>
<summary>Optional installer flags & manual steps</summary>

Download first to pass options or inspect:

```bash
curl -fsSLO https://raw.githubusercontent.com/kvaswin382/somedl/main/setup.sh
sudo bash setup.sh --with-speedtest --branch main
# Flags:
#   --disk /dev/sdX1       Select External Storage without interactive prompt
#   --yes / -y             Skip confirmation prompt
#   --no-browser           Skip Playwright + Chromium extractor installation
#   --no-local             Skip Avahi mDNS + port 80 http://zed.local proxy
#   --with-speedtest       Install checksum-verified Ookla Speedtest CLI
#   --branch <name>        Clone a specific Git branch (default: main)
```

Recover your first-run administrator setup key anytime before account creation:

```bash
sudo cat /etc/zedair/setup-key
```

</details>

Open **`http://zed.local`** (or **`http://<HOST-IP>:8787`**) on your LAN and create your administrator account with the setup key.

---

## Upgrading Existing Installations

Existing External Storage data, mount config, queue database, sessions, and settings are preserved, and an automatic rollback backup is saved under `/var/backups/zedair/`.

**One-step upgrade (recommended):**

```bash
curl -fsSL https://raw.githubusercontent.com/kvaswin382/somedl/main/upgrade.sh | sudo bash
```

Or run directly from the installed host or a local Git checkout:

```bash
# Directly on an installed host (fetches & verifies main automatically):
sudo bash /opt/zedair/upgrade.sh

# Or from a local Git checkout directory:
git pull --ff-only
sudo bash upgrade.sh
```

Refresh your browser (`Ctrl+F5`) and verify `Settings → About` displays **`v3.4.1`**.

Rollback if needed:

```bash
sudo ls /var/backups/zedair
sudo bash /opt/zedair/upgrade.sh --rollback /var/backups/zedair/<TIMESTAMP>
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
| Open standalone Reels player | `http://zed.local/reels` (or `/reels`) |
| List / add secondary drives | `sudo bash /opt/zedair/manage-drives.sh list` |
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
