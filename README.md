# Zedair Download Desk

**v2.4.6** · A private download desk for Ubuntu/Debian, built for small hardware.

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

## Daily use

- **Add downloads:** paste links, then choose destination and optional batch settings. Create a batch is optional and off by default. Blank batch names use the platform and local date/time.
- **Batches:** reorder with ↑/↓. Individual downloads use the ordinary queue. Normally one new batch runs at a time; enable Parallel for batches you want to share download slots. Existing unbatched jobs stay unchanged.
- **Queue:** Waiting contains fresh jobs. Retrying contains scheduled retries and previously attempted jobs. Paused, Active, Attention and Finished have their own tabs. Select two or more items for bulk actions.
- **Instagram:** add cookies in Settings → Platforms. Only one Instagram job runs at a time. Stories get the next available slot; other media use deliberate delays. Rate limits pause all Instagram work; challenges require account review. No setting can guarantee an account will never be flagged.
- **Files:** browse, rename, move, upload or delete. Removing a queue entry keeps downloaded files; deleting files requires confirmation.
- **Settings:** sliders save automatically. On touch screens, tap Adjust before changing a slider, then Done. Timezone is at the bottom of General.

## Useful commands

```bash
sudo systemctl status zedair zedair-transmission --no-pager
sudo journalctl -u zedair -n 100 --no-pager
sudo systemctl restart zedair
```

Use `http://LAPTOP-IP:8787/` if `http://zed.local` does not resolve. Never expose the download desk directly to the public internet.

## Changelog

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
