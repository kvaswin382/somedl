# AGENT.md — Architecture & Development Guide for AI Agents

Welcome to **ZDL** (`v3.4.1`). This document captures the complete codebase architecture, runtime invariants, security rules, test structure, and development conventions so any AI agent can work safely and effectively on this repository.

---

## 1. System Architecture

ZDL is a zero-build, single-host Python + vanilla JS web server built on Python's stdlib (`ThreadingHTTPServer` + `SQLite`) designed for constrained Linux systems (e.g., 2 GiB RAM hosts/SBCs) with an external `exFAT` drive.

### Key Processes & Isolation Model

- **`server.py` (Web & Orchestrator Daemon, runs as unprivileged user `zedair`)**
  - Holds `Desk` singleton: SQLite database (`/var/lib/zedair/desk.sqlite3`), Transmission RPC bridge (`127.0.0.1:9092`), worker pool (`media_loop` / `torrent_loop` / `notification_loop` / `health_loop` / background `Tasks` thread / `schedules.loop`), and `Handler(BaseHTTPRequestHandler)`.
  - **Queue Lanes:** `base` (respects `simultaneous_downloads`, default 1, up to 50), `instagram` (strictly 1 serial worker at a time + randomized pacing + challenge holds), and `threads` (strictly 1 serial worker + independent pacing).
- **Subprocess Worker Isolation**
  - Individual URL downloads launch `download_engine.py` (yt-dlp -> gallery-dl -> page HTML extractor -> sandboxed Playwright `browser_capture.py` -> bounded `download_http.py` / FFmpeg DASH muxing).
  - Never import uploaded `ytdlp_plugins` inside `server.py`; `ytdlp_plugins.py` copies enabled `.py` extractors only into job-scoped `.incomplete/<jid>/.yt-plugins/` directories passed via `--plugin-dirs` to `yt-dlp` subprocesses.
  - Background long tasks (`cleaner` scans/deletions, `backups` tar/gzip/7z streaming, `thumbnails`, `remote-copy`, `folder-sizes`) run cooperatively via `activities.Tasks` with cancellation `threading.Event` and `file_lock`.

---

## 2. Critical Compatibility & Security Invariants

**DO NOT break these boundaries** unless explicitly tasked with a breaking migration:

1. **Internal Linux System Identifiers (Preserved across v2 → v3 upgrades):**
   - Directories: `/opt/zedair`, `/var/lib/zedair`, `/etc/zedair`, `/srv/zedair-ssd`, media root `self.mount / 'Zedair'` (`/srv/zedair-ssd/Zedair`)
   - Systemd units & Polkit rules: `zedair.service`, `zedair-transmission.service`, `zedair-local.socket`, `zedair-local.service`, `zedair-memory.service`, `zedair-reboot.service`, `zedair-vpn.service`, `zedair-vpn-boot.service`, `zedair-openvpn.service`, `49-zedair-system.rules`
   - Wire Headers & Cookie: `X-Zedair-CSRF`, `X-Zedair-Upload`, `X-Zedair-Offset`, `zedair_session`
   - File Ownership / Reservation Prefixes: `ZEDAIR-RESERVED:`, `ZEDAIR-FILEOP:`, `.zedair-upload-`, `zedair-<appid>` backup folder prefix
   - API JSON Field Keys: keep `data.ssd` (`systemstats`), `scope='ssd'` (`backups`/`schedules`), `ssd_uuid` (`config.json`) intact; only **user-facing UI copy & error strings** say `ZDL` and `External Storage`.
2. **Storage & exFAT Safety:**
   - All media paths pass through `Desk.destination()` & `safe_relative()`, blocking symlinks (`is_symlink()`), nested mounts (`ismount()`), and directory traversal.
   - Staging occurs under `.incomplete/<jid>/` (`layout=2`); files move to destination using exclusive creation markers (`xb`) + fsync + `os.replace` (`publishing.py`, `fileops.py`).
   - Filenames are UTF-8 byte-truncated to safe limits reserving carousel suffixes (`publishing.py`).
   - Never touch files still tracked by active Transmission torrents (`torrent_ownership.py`) or incomplete `published` rows (`complete=0`).
3. **Content Security Policy & Auth:**
   - CSP forbids inline `<script>` / `onclick="..."`: all UI handlers bind via JS event delegation (`addEventListener` / `.onclick`) in `static/*.js`.
   - Escape untrusted strings with `E(...)` before template interpolation.
   - All `POST` routes require both valid `zedair_session` cookie AND constant-time matched `X-Zedair-CSRF` header (except `/api/login`, `/api/setup`).
4. **Progress Telemetry Protocol (`stdout` / `stderr` over pipes):**
   - `gallery_meter.py` emits `ZEDBYTES <int>` and `ZEDPROG {"downloaded_bytes": ..., ...}`.
   - `download_engine.py` emits `ZEDENGINE <name>`, `ZEDITEM <url>`, and `ZEDPROG`.
   - `server.py` (`Desk.consume()`) parses `ZEDPROG`, `ZEDBYTES` (falling back to indeterminate `progress_unknown=True` + derived byte rate when total bytes are unknown), and standard yt-dlp `[download] XX%` fallback lines for third-party extractor plugins.

---

## 3. Repository Code Map

### Backend Modules
- `server.py` — HTTP router (`Handler`), DB schema/migrations/PRAGMAs & covering indexes (`jobs_active_list`, `jobs_queue_sched`, `jobs_position`, `jobs_lane_status`, `usage_hourly_hour`), `Desk` state/queues/notifications/snapshot (`version: '3.4.1'`, SQL-level omission of `last_error`), transparent gzip JSON compression for `Accept-Encoding: gzip`, batch `add_jobs` / queue operations (`_batch_queue_op`), and lock-isolated `media_tick()` / `torrent_loop()`.
- `vpn.py`, `vpn_control.py` — WireGuard/OpenVPN config parsing & directive sanitization, root-only `zedair-vpn.service` lifecycle with LAN reply-route preservation (`table 51821`), exit geo/IP lookup, RX/TX stats, and VPN-tagged Speedtest execution.
- `storage_drives.py`, `drive_control.py`, `manage-drives.sh` — Multi-drive registry, UUID validation, default drive + overflow failover selection, SQLite schema migration, and root mount management helper.
- `folder_rules.py` — Multi-domain-to-folder routing presets (`domain_folder_rules`), `/api/folder-rules` CRUD + specificity matching, and Step-1 direct queuing when presets cover all entered URLs.
- `reels.py` — Standalone Reels slideshow backend (`reels_media` SQLite catalog, recursive subfolder matching & roll-up tree, incremental index hooks, random/recent batching).
- `download_engine.py` — Single-URL resolution pipeline, share redirect unwrapping, DASH audio/video muxing via FFmpeg, fallback to `browser_capture.py`.
- `media.py` — URL validation/normalization, yt-dlp/gallery-dl CLI assembly, DASH MPD XML parser, exact-post `threads_media_items()` & `threads_media()`.
- `browser_capture.py` — Sandboxed Playwright headless Chromium inspector; intercepts GraphQL/JSON responses (stripping `for (;;);`) and ranked media streams/variants.
- `facebook_profile.py` — Facebook photo/carousel extractor (`photo_source`, `facebook_photos`) and profile feed collector.
- `instagram_policy.py`, `instagram_profile.py`, `instagram_story.py`, `instagram_browser.py`, `instagram_fallback.py`, `instagram_rapidapi.py`, `reddit_media.py`, `page_media.py` — Platform extractors, cooldown/challenge holds, RapidAPI optional fallback.
- `download_http.py`, `publishing.py`, `url_input.py`, `platforms.py`, `web_session.py` — Streaming HTTP transfer with strong-ETag resume, filename sanitization, cookie jars, error classification.
- `gallery_meter.py` — Byte meter & injected `iter_content`/`YoutubeDL` progress hooks for `gallery-dl` and custom plugins.
- `cleaner.py`, `storage_tools.py`, `fileops.py`, `torrent_add.py`, `torrent_ownership.py`, `worker_activity.py` — Storage Explorer, chunked binary upload, byte-verified duplicate finder (`64 KiB` head+tail precheck + SHA-256), large files (`DD Mon YY` dates), thumbnails, stall detection.
- `maintenance.py`, `ytdlp_plugins.py`, `speedcheck.py`, `systemstats.py`, `system_control.py` — Read-only engine inventory/PyPI release check, `inspect_cache()` / `preview_cache_file()` / `clear_cache()`, trusted plugin CRUD + `inspect` + `match` tester, Ookla CLI runner, `/proc` stats.
- `notifications.py`, `health_alerts.py`, `activities.py`, `job_logs.py`, `app_time.py` — Severity-routed Telegram HTML/emoji formatters + pinning for criticals, threshold monitor, categorized activity journal (`downloads`, `storage`, `backups`, `system`, `errors`), bounded redacting job logs, IANA timezone conversions.
- `remotes.py`, `backups.py`, `schedules.py`, `remote_download.py`, `remote_serve.py`, `remote_ftp.py` — Rclone CLI wrapper, streamed TAR/TAR.GZ & staged 7z backups with Telegram alerts, cron evaluator, direct cloud downloads, LAN HTTP/WebDAV/FTP streaming server.

### Frontend (`static/`, Vanilla JS + CSS, NO build step)
- `static/index.html` — Semantic shell (must maintain balanced HTML5 tags checked by `tests/test_queue_policy.py`!).
- `static/style.css` — Tokenized light/dark theme (`--blue: #425eac` etc. checked by `tests/integration_webui.py`), charcoal `#17181c` sidebar, light main surface, single `<=760px` mobile responsive layer.
- `static/app.js` — Auth, Toast popover, non-blocking initial-state error recovery (`#connectionBanner` + unlocking `#shell.inert` on startup failures), shared `withBusy`/`action` click-spinner & faded disabled helper (`syncBusyState`), `refresh({ force: true })` + `refreshLater()`, Custom UI Folder Autocomplete (`attachFolderCombo`), Queue keyed reconciliation & indeterminate bars, Torrents & Detail modals, File Explorer & Preview theater (`#previewDialog`), minimal telemetry Speed Test & history, Tools collectors, Settings (`General`, `Platforms`, `Storage`, `Account`, `About`).
- `static/queue_ux.js` — Smart 2-step Download wizard (`1. Links` preset routing & Step-1 direct queueing unless opting into `2. Folder & Options`), Queue policy banners & lane bulk actions, Touch range slider `Adjust` guard.
- `static/extras.js` — Rclone suite (One-Time/Scheduled backups, Remotes wizard + provider filter, Cloud browse/downloads, Streaming server), Process Monitor drawer, Usage SVG bar chart, Categorized Activity journal, Domain Folder Presets (`Settings → Platforms`), and dedicated `Settings → Engines → yt-dlp Plugins` manager (`Inspect Code`, `Domain Rule Tester`, search/status filters).
- `static/cleaner.js` — Unified Cleaner (`Duplicates`, `Large Files`, `Cache & Incomplete`), thumbnail/date (`DD Mon YY`)/size cards, auto-select older/newer duplicate helpers, cache & incomplete stage inspector + preview modal.
- `static/vpn.js` — `Settings → VPN` toggle switch, WireGuard/OpenVPN importer & profile manager, live location/IP/ISP/throughput cards, and inline VPN Speedtest panel.
- `static/reels.html`, `static/reels.css`, `static/reels.js` — Standalone Instagram Reels–style vertical media player (`/reels`) and standalone Reels Settings (`/reels/settings`) with active lookahead Blob/video caching.

---

## 4. Development & Verification Workflow

### Important Repository Constraints
- **Exact Manifest Checksum (`MANIFEST.sha256`):**
  - Both CI (`.github/workflows/verify.yml`) and `setup.sh` verify **`sha256sum -c MANIFEST.sha256`** against every shipped file (and CI asserts all `.py` / `.sh` / `static/*` / `.md` tracked files match or are covered).
  - **ALWAYS regenerate `MANIFEST.sha256` using LF line endings** as the final step before pushing!
- **Installers & Deploy Lists (`install.py`, `upgrade.py`):**
  - Whenever adding a new root `.py`, `.sh`, or shipped `.md` runtime file, include it in `install.py` (`BASE/name -> APP/name`), `upgrade.py` (`FILES`), and `MANIFEST.sha256`.

### Running Tests (Linux / CI)
```bash
sha256sum -c MANIFEST.sha256
python3 -m unittest discover -s tests -v
python3 tests/integration_media.py
python3 tests/integration_webui.py
```
And validate frontend JS/HTML quickly anywhere Node is installed:
```bash
node --check static/app.js && node --check static/extras.js && node --check static/queue_ux.js && node --check static/cleaner.js && node --check static/vpn.js && node --check static/reels.js
```
Regression suite includes `tests/test_performance_locks.py` verifying SQLite PRAGMAs/indexes, 8,000-row `Desk.snapshot()` latency & projection, mtime-based cookie caching, `media_tick`/`torrent_loop` lock isolation, `activities` pruning, and non-overlapping frontend polling.
