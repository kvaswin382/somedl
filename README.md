# Zedair Download Desk

**v2.3.10** · Ubuntu 24.04 · Python 3.12 · Built for a 2 GB headless laptop + USB SSD

Queue webpage links from your phone or computer. Zedair finds and downloads the media on the laptop, even after you close the browser.

[Install](#first-installation) · [Upgrade](#upgrade-an-existing-installation) · [Use](#everyday-use) · [Telegram](#telegram) · [Troubleshoot](#troubleshooting) · [Detailed guides](#guides)

## What changed in v2.3.10

Select queue entries individually or by page. Selecting two or more shows Pause, Start, Retry, Move to front and Delete controls. Delete keeps files and asks for confirmation; actions skip ineligible or stopping entries. Selection survives refreshes and pagination, and clears on tab/search changes. Includes the latest main fixes and regenerated integrity checksums.

## Previous changes in v2.3.9

- Waiting now has a green **Start All** button to resume paused downloads across all pages and searches. Existing partial files and attempt counts are preserved. Hold queue, concurrency and memory checks still apply; workers still stopping are reported and skipped.

## Previous changes (v2.3.8)

- Pause All and Clear All now use the same button shape, spacing, typography and non-shrinking layout as Retry all failed, keeping their orange and red colours.

## Previous changes (v2.3.7)

- Queue actions follow the selected tab: orange **Pause All** in Active, **Retry all failed** in Attention, and red **Clear All** in Waiting. Clearing requires confirmation and preserves downloaded/partial files. Actions cover the entire category across pages and searches.

- New downloads wait for host/service memory headroom, including the service’s soft limit and swapped worker memory. Short-lived launch reservations prevent a burst of 50 engines before memory readings catch up. Settings exposes the reserve and startup budget; active jobs are allowed to finish. The queue explains when it is waiting.

- Startup displays a loading/recovery screen even if JavaScript fails to load. Read requests time out after 15 seconds, and failed startup retries with a bounded delay. Mutating requests are never automatically replayed. This prevents an indefinitely blank startup screen; it cannot repair an unreachable Ethernet/Wi-Fi connection.

## Previous changes (v2.3.6)

- **Torrents → Remove completed** removes fully downloaded, stopped torrent entries while keeping files. Active, queued, checking, incomplete, errored and automatically held torrents are skipped. The server checks current Transmission state before removal.

- Completed web requests now close their HTTP connection, freeing the bounded worker slots instead of keeping them reserved for idle browser connections. Idle request headers expire after 5 seconds; upload/body timeouts remain 30 seconds. Capacity exhaustion returns HTTP 503 with a retry hint and a rate-limited journal notice. Normal client disconnects no longer produce misleading tracebacks.
- If the web page is unreachable while SSH works, check the laptop's **current** LAN IP (`hostname -I`) and test `curl --max-time 10 -I http://127.0.0.1:8787/`. A changed DHCP address makes an old IP bookmark fail. Reserve the laptop's address in the router for a stable IP. `zed.local` uses Avahi/mDNS; the optional port-80 forwarder is `zedair-local.socket` / `zedair-local.service`. A separate nginx listener cannot also bind port 80. These network issues are distinct from application capacity; this update does not change network settings or reboot the machine.

- **Settings → Rclone → Streaming** now offers HTTP, WebDAV, FTP, or all protocols. Existing HTTP + WebDAV configurations remain available. FTP is read-only, password-protected and passive-mode only, sharing the existing two-transfer RAM budget. Default FTP control port: **2121**; passive data ports: **8110–8129**, both configurable. Allow these ports from your LAN subnet if a firewall is enabled. Copy an `ftp://` file URL into VLC or an FTP client; browsers generally do not open FTP links. No additional package or SSD cache is required.

- Instagram can fall back to **Playwright** when gallery-dl fails or returns no files. The existing browser-fallback checkbox controls this for queued downloads; Tools jobs enable it by default. Saved cookies are reused. Only one browser fallback extracts/downloads at a time, regardless of general concurrency.
- The fallback matches the requested post, carousel, story, highlight or profile. It selects the highest exposed rendition (or your selected lower video quality), keeps images as images, and copies separate video/audio tracks into MP4 without re-encoding. It refuses unrelated media, video posters and collections whose completeness cannot be verified.
- Rate-limit and explicit account-verification responses keep their cooldown/error instead of immediately opening another browser. Browser login walls report that verification is needed. No package is installed automatically.
- Browser fallback is for the SSD download queue and Instagram Tools; direct-to-rclone uses its separate streaming pipeline. Large/private/expired collections or changed Instagram page structures may still be unavailable. A browser cannot guarantee access or reveal a higher original quality than Instagram exposes.

- Retrying failed items starts extraction from the beginning, clears only that job’s partial workspace/checkpoints, and keeps the attempt count increasing. Finished files are preserved. Paused downloads still resume.
- Rclone streaming offers **All LAN interfaces** and displays LAN URLs, ports, username, shared folder and VLC instructions.

- **Retry all failed** is beside the download filters, including Attention. One click queues failed downloads across every page/search and reports the count. Hold queue and concurrency settings remain in effect.

- **GUI package installation is removed.** Download engines only checks versions and shows terminal commands. Missing engines get install commands. The upgrade removes the old updater permission and masks its service; it does not reinstall missing Playwright automatically.
- **Settings → Rclone** has separate Remotes, Browse & copy, URL downloads, Streaming and Backups tabs. Upgrade imports new remotes from the account running `sudo bash upgrade.sh`; existing app remotes are preserved. You can also import `rclone.conf` in the UI, including password-encrypted configs.
- Streaming serves a selected remote folder over **read-only HTTP and WebDAV**, with a separate username/password. Select the laptop’s LAN address and start hosting. Open the HTTP file URL in VLC’s **Open Network Stream**; enter credentials when prompted. Two simultaneous requests share an adjustable **8–512 MiB** read-ahead budget (default 64 MiB). No SSD cache; hosting stops when the app restarts. Keep these HTTP ports on your trusted LAN.
- Global timezone is under **General & transfers** (default Asia/Kolkata). Schedules, usage charts and UI dates follow it. Saved instants remain UTC; old usage buckets are approximate at timezone boundaries.
- Gallery transfers count received payload; torrent usage tracks only new network bytes for Zedair torrents, excluding existing files and verification. Missing/incorrect old measurements cannot be reconstructed.
- Files now have folder rename, breadcrumbs, back/forward and search. Active work/torrents protect their folders. Thumbnail task history is collapsible. Facebook filenames use the available creator/caption metadata.

## If zed.local stops resolving but the IP works

Check `sudo systemctl status avahi-daemon --no-pager -l`. A name such as **zed-2.local**, with “Host name conflict” in the journal, means Avahi changed its advertised name. An active service alone does not prove it still owns `zed.local`.

For a laptop using both Ethernet and Wi-Fi on the same LAN, select the reserved Ethernet interface for mDNS advertising. From the updated repository checkout:

```bash
ip -br address
sudo bash setup-local.sh --repair-mdns --interface YOUR_ETHERNET_INTERFACE
```

Replace the placeholder with the actual interface name. This backs up Avahi configuration, selects one advertising interface, restarts **only Avahi**, and checks the advertised hostname. Downloads, SSH, Wi-Fi, routes, IPv6 and the HTTP forwarder remain unchanged. Ethernet must stay connected for this name to be advertised. A genuine competing device/responder may still cause a conflict; the helper reports that instead of claiming success. Inspect `sudo journalctl -u avahi-daemon -n 30 --no-pager` if so. This does not install packages or require a full application upgrade.

To undo this repair:

```bash
sudo cp /etc/avahi/avahi-daemon.conf.zedair-before-mdns-repair /etc/avahi/avahi-daemon.conf
sudo systemctl restart avahi-daemon
```

## Upgrade an existing installation

Run on the **Ubuntu laptop**, from the folder containing `upgrade.sh`. Replace the first path if your checkout is elsewhere. Run each command only after the previous one succeeds.

```bash
cd ~/Zedair-Download-Desk
git status --short
git fetch origin
git switch main
git pull --ff-only
sudo bash upgrade.sh
```

- If Git reports local edits or a diverged branch, preserve and review them first. Do not force-reset the checkout.
- The upgrader backs up app/state under `/var/backups/zedair`, installs into `/opt/zedair`, and checks startup. It restores the backup if its health check fails.
- SSD downloads, saved cookies, accounts and queue history are preserved. Engine packages are updated separately.
- Refresh with **Ctrl+F5**; the footer should show **v2.3.6**. Pulling source alone does not update the running app.

## First installation

Already installed? Use **Upgrade** above; do not rerun the initial installer.

```bash
sudo apt update
sudo apt install -y git
cd ~
git clone https://github.com/kvaswin382/somedl.git Zedair-Download-Desk
cd Zedair-Download-Desk
lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINTS
sudo bash install.sh
```

1. Connect the SSD. Check its size/filesystem, select it, then confirm with `INSTALL`.
2. Open the printed `http://LAPTOP_IP:8787` URL from your home network.
3. Enter the printed setup key and create an administrator password of at least 12 characters.

The installer **does not format the SSD**. It mounts it by UUID at `/srv/zedair-ssd` and saves downloads inside `Zedair`. Keep at least 2 GiB free on the internal disk. If an existing mount conflicts, review it before continuing.

Recover the first-run key with `sudo cat /etc/zedair/setup-key`. It only works before an administrator exists.

### Optional components — install once

| Feature | Command on Ubuntu |
| --- | --- |
| Browser playback detection / Facebook collection | `sudo bash /opt/zedair/install-browser.sh` |
| Official Ookla speed test | `sudo bash /opt/zedair/install-speedtest.sh` |
| Local address `http://zed.local` | `sudo bash /opt/zedair/setup-local.sh` |

After installing a browser or speed-test engine, run `sudo systemctl restart zedair`. These installations survive application upgrades. Keep Chromium’s sandbox enabled. Speed testing requires accepting Ookla’s terms in the UI and can use hundreds of MB of data.

## Everyday use

| Task | Where / behavior |
| --- | --- |
| Download media | **Downloads → Add downloads**; one URL per line, up to 100. Submit the original webpage when possible. |
| Quality and format | Defaults to **Highest quality + MP4**. Format applies to video; photos retain their actual image type. |
| Choose a folder | **Browse** selects an exact destination. Leave empty for a platform/domain folder. Existing filenames receive numbered suffixes. |
| Stories / highlights | **Tools → Instagram stories & highlights**; username, profile, story or highlight URL. Requires a usable Instagram session. Default: `Instagram/<username>`. |
| Whole profiles / profile pictures | **Tools → Instagram / Facebook**. Facebook collection is experimental. Retry the same job to retain collection progress. |
| Retry / refresh | **Retry all failed**, or job **Details → Refresh source & resume**. Validated resumable files continue; changed sources restart safely. |
| Manage SSD files | **SSD files**: sort, list/grid, preview, move, copy, rename or delete. Deletion is permanent. |
| Torrents | **Torrents → Add torrent**; v1/hybrid magnets or `.torrent` files. Removing a torrent keeps its data. |
| Settings | Sliders and switches autosave. Concurrency is **1–20**, default **1**; browser-based downloads always run one at a time. |
| System / data usage | **Settings → System usage / Data usage**. Data usage is a partial payload estimate, not your ISP’s total. |

**Hold queue** pauses media work and torrents. Pause retains partial downloads; clearing history does not delete completed files. M3U8/HLS uses FFmpeg and is remuxed to MP4 when the stream ends; GIF animation is encoded to MP4. Other video conversion copies compatible codecs without reducing resolution. If codecs cannot fit MP4, choose **Keep source container**.

### Website sessions

Save private sessions under **Settings → Platforms & cookies**. For Instagram, copy `sessionid` from your browser’s cookie storage; optional `csrftoken` and `ds_user_id` fields are available. X uses `auth_token` + `ct0`; Facebook uses `c_user` + `xs`. Other platforms accept **Netscape cookies.txt** imports.

Cookies are credentials: never commit or share them. A stored session is not proof the website accepts it. Resolve login challenges in your own browser, renew cookies when necessary, then retry. See the [step-by-step cookie guide](https://github.com/kvaswin382/somedl/blob/main/docs/usage.md#settings-and-website-login-cookies).

No engine supports every website. DRM, unavailable content, login challenges, site changes and rate limits can prevent downloads. Threads and Facebook profile extraction remain experimental. A direct CDN URL provides only that file’s quality and may expire; the original webpage allows discovery and refresh.

## Telegram

1. Add your bot to the private group and allow it to send messages/photos.
2. In **Settings → General & transfers → Telegram connection & diagnostics**, enter the bot token and numeric group ID (usually `-100…`).
3. Click **Save & test group delivery**. It saves the visible connection values before testing, without enabling routine notifications.
4. Enable download errors/screenshots as needed. Screenshots may contain private page content.
5. For critical alerts, enter the admin’s numeric user ID and have that user start the bot privately. Configure thresholds under **System alerts**; allow group pinning if wanted.

Ordinary diagnostics go **only to the group**. CPU/RAM/disk/temperature/low-SSD alerts go to the group and admin. Delivery failures now show Telegram’s explanation without exposing the token. Confirmed group migrations are followed automatically; a rejected screenshot can fall back to text. A pin failure does not mean the alert failed to send.

## Maintenance commands

| Task | Command |
| --- | --- |
| Update download engines | Use the terminal commands in Settings → Download engines; [manual steps](docs/maintenance.md#update-download-engines-separately) |
| Service status | `systemctl status zedair zedair-transmission --no-pager` |
| App logs | `sudo journalctl -u zedair -n 80 --no-pager` |
| Check SSD / internal space | `findmnt /srv/zedair-ssd` and `df -h / /srv/zedair-ssd` |
| Restart app | `sudo systemctl restart zedair` |
| Roll back app/state | `sudo bash upgrade.sh --rollback /var/backups/zedair/REPLACE_WITH_TIMESTAMP` |

Rollback restores the selected queue/settings/cookies too; it does not restore SSD payloads or engine packages. Keep backups private. See [maintenance and recovery](https://github.com/kvaswin382/somedl/blob/main/docs/maintenance.md) for safe SSD removal, backup cleanup and password reset commands.

## Troubleshooting

| Problem | Next step |
| --- | --- |
| Old UI after pull | Run `sudo bash upgrade.sh`, then Ctrl+F5. |
| Telegram HTTP 400 | Save & test again; read the detailed reason. Check the ID, bot membership/permissions, or topic status as indicated. |
| Browser unavailable | Rerun `install-browser.sh`; inspect its sandbox check. Do not disable the sandbox. |
| Website download fails | Open job **Details**. Update engines; address the reported authentication, rate-limit, network or source error. |
| SSD offline / torrent stopped | Check USB power/cable and mount UUID. Mount the SSD, then start `zedair-transmission`. Never disable mount checks. |
| MP4 conversion fails | Select **Keep source container** if the original codecs cannot be copied into MP4. |
| Webpage unreachable | Check laptop IP, port 8787, service status and LAN isolation/firewall. |

Use a trusted LAN. Do not forward ports 80, 8787 or torrent RPC 9092 to the internet. HTTP does not encrypt credentials; [HTTPS and LAN firewall setup](https://github.com/kvaswin382/somedl/blob/main/docs/setup.md#network-access-and-https) is available in the setup guide.

## Guides

| Guide | Contents |
| --- | --- |
| [Setup](https://github.com/kvaswin382/somedl/blob/main/docs/setup.md) | ZIP installation, SSD mounting, `zed.local`, lid-close behavior, HTTPS and firewall commands |
| [Usage](https://github.com/kvaswin382/somedl/blob/main/docs/usage.md) | Quality, naming, queue recovery, profiles, cookies, file operations, torrents and speed tests |
| [Maintenance](https://github.com/kvaswin382/somedl/blob/main/docs/maintenance.md) | Rollback, SSD removal/reconnection, logs, DNS checks, cleanup, password recovery and startup |
| [Development](https://github.com/kvaswin382/somedl/blob/main/docs/development.md) | Engine architecture, source map, test commands and upstream references |
| [Test report](TEST-REPORT.md) | Verification performed and remaining live-service limitations |

**MIT license.** Third-party engines retain their own licenses. No Docker, Redis or Node server is required.
