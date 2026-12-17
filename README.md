# Zedair Download Desk

**v2.4.16** · A private download desk for Ubuntu/Debian, built for small hardware.

Download webpages, images, videos, HLS streams and torrents. Browse your files, use rclone remotes, and manage everything from your phone or laptop. Site restrictions and login challenges can still prevent downloads.

## Install on a new machine

Requires **x86_64 Ubuntu 24.04+ or Debian 12+**, Python 3.11+, and an existing **exFAT external drive**. Keep at least 4 GiB free on the system drive for dependencies and Chromium. The installer never formats a drive.

```bash
sudo apt-get update
sudo apt-get install -y curl
curl -fL https://raw.githubusercontent.com/kvaswin382/somedl/main/setup.sh -o setup.sh
sudo bash setup.sh
```

Choose your drive when prompted. The script installs the app, download engines, Chromium and local-address support. Open the printed LAN address and create your account using the setup key. Recover the key with:

```bash
sudo cat /etc/zedair/setup-key
```

Storage stays under `/srv/zedair-ssd/Zedair`. Existing installations must use the update steps below.

## Update

Run from your Git checkout, **not `/opt/zedair`**:

```bash
git pull --ff-only
sudo bash upgrade.sh
```

Refresh the browser and check the version. Account, settings and queue are preserved. Engine updates remain manual: Settings → Download engines shows the commands.

## Usage

- **Downloads:** paste links; jobs go to General, Instagram or Threads automatically.
- **Queues:** General uses your concurrency setting. Instagram and Threads each run one job at a time.
- **Bulk actions:** select multiple entries. Removing entries keeps downloaded files.
- **Settings:** save automatically. On mobile, tap **Adjust** to unlock a slider.
- [Cookies, profiles and file management](docs/usage.md)

## Useful commands

```bash
sudo systemctl status zedair zedair-transmission --no-pager
sudo journalctl -u zedair -n 100 --no-pager
sudo systemctl restart zedair
```

Use `http://LAPTOP-IP:8787/` if `http://zed.local` does not resolve. Never expose the download desk directly to the public internet.

## Changelog

- **2.4.16:** Separate one-time/scheduled backups, stream TAR/GZIP or create encrypted 7z archives, show upload progress/history, and improve interactive encrypted-remote setup.
- **2.4.15:** Fix YouTube VP9 HLS merge failures caused by forced MPEG-TS, repair affected retry intermediates, and align diagnostic-log links.
- **2.4.14:** Retain bounded download diagnostics, including FFmpeg merge errors; download logs from Details and Activity. Activity now includes underlying failure details.
- **2.4.13:** YouTube uses yt-dlp exclusively, including source refresh; retain extractor/postprocessing errors without entering browser fallback.
- **2.4.12:** searchable compact activity view, masked saved API keys, and final API fallback for browser/session setup failures.
- **2.4.11:** fix platform settings saves; distinguish login failures from verification challenges; clear stale browser sessions and review holds when cookies are replaced.
- **2.4.10:** timezone-aware custom usage dates, Yesterday and rolling 7/30-day presets; version-aware UI test; append new jobs in queue order; 10,000-item history; selected-file backups; configurable Instagram RapidAPI final fallback with protected keys; compact settings and activity log; configured-zone usage labels; validate published files before reporting success.
- **2.4.9:** remove download batches; migrate existing entries into three independent queues; preserve paused items, history and files; keep separate random Instagram/Threads gaps; Instagram cooldown adjustable from 1–360 minutes (default 15), replacing old multi-hour waits.
- **2.4.8:** starting or retrying a batch item clears its batch hold without starting paused siblings; recover previously stranded queued items; show storage blockers in the queue.

- **2.4.7:** removed routine pacing banners and repetitive interface prose; shortened settings, dialogs, queue messages and help text; unified Instagram DASH video selection through yt-dlp with resolution-first ranking and per-job quality limits.

- **2.4.6:** fix low-rendition fallback selection and enforce resolution-first video ranking; reveal newly added downloads across queue filters; schedule Instagram rate-limit retries and protect worker cleanup; remove the finished-batch panel.

- **2.4.5:** combined queue/history view; verified finished batches move out of the active manager without deleting history or files; removed completed-batch Pause controls; improved Instagram image and mixed-carousel browser fallback.

- **2.4.4:** separate General, Instagram and Threads queues for new jobs; independent single-job social pacing; 500-link submissions; trusted Python yt-dlp plugin controls with domain rules; configurable Threads cooldown and browser identity matching installed Chromium. Existing queue entries stay in General.

- **2.4.3:** recover Instagram reel videos from late browser metadata; preserve complete media across sparse page updates; authenticated exact-post video extractor fallback, with shared concurrency and no thumbnail substitution.
- **2.4.2:** fixed mobile torrent layout and exact folder navigation; background recursive folder-size sorting; Cleaner with duplicate/large-file tabs, previews and protected deletion; fair batch slot sharing and serial Threads pacing with shared cooldowns.
- **2.4.1:** optional batches with date-based names and full details; restored mobile overview and Add button; smaller queue actions/checkboxes; clearer RAM figures, reordered system settings, thin scrollbars and Telegram chat-access diagnostics.

- **2.4.0:** reorderable batches, optional parallel batches, separate Retrying/Paused tabs, fresh-only Waiting actions, two-step download form, destination suggestions, Instagram pacing and shared cooldown, mobile slider protection, background-tab reconnect handling, torrent activity indicator/folder shortcut, Threads collection discovery improvements, unified Ubuntu/Debian setup.
- **2.3.12:** offline file operations with torrent ownership protection; activity-aware idle watchdog.
- **2.3.11:** removed splash screen; clarified RAM readings; improved selection and torrent details.
- **2.3.10:** selected-item queue actions.

## Detailed guides

- [Installation, firewall and local access](docs/setup.md)
- [Storage, remounting drives and rclone](docs/storage-cloud.md)
- [Daily usage](docs/usage.md)
- [Backups, rollback and maintenance](docs/maintenance.md)
- [Development and tests](docs/development.md)

### Backup formats

In Settings → Rclone → Backups, choose a one-time or scheduled backup. TAR and TAR.GZ stream to the remote; use an encrypted remote to protect them. 7z supports password-protected contents and filenames, temporarily uses external storage, and removes its archive after upload or cancellation. Keep the password separately. Only this app’s recorded backups are expired by retention.

Download a backup with rclone or your storage provider. Extract TAR.GZ with `tar -xzf backup.tar.gz`, TAR with `tar -xf backup.tar`, or open 7z in 7-Zip (it prompts for the password). Selected/downloaded files are under `ssd/`; application state is under `system/`. Stop Zedair before restoring its database or private configuration.
