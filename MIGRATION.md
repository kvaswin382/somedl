# Migrating ZDL to a New Host

Move your entire ZDL setup (accounts, queue history, settings, cookies, custom yt-dlp plugins, rclone remotes, Transmission torrents, and media across one or multiple drives) from an old Ubuntu/Debian host (**Source**) to a new host (**Target**).

> **Keep it simple:** Never copy `/opt/zedair` or Python virtual environments. Install ZDL fresh on the Target host first, then copy `/var/lib/zedair/` (your state/database/cookies) and your media folders. Keep the **Target** host's `/etc/zedair/config.json` and `/var/lib/zedair/transmission/settings.json` so disk UUIDs and Transmission RPC credentials work automatically without editing JSON files.

---

## 1. Prepare Source Host

1. Open ZDL in your browser and click **Pause Queue**.
2. Stop the services on the Source host:
   ```bash
   sudo systemctl stop zedair zedair-transmission
   ```
3. **If moving USB/external drives physically to the new machine**, unmount them cleanly first:
   ```bash
   sudo umount /srv/zedair-ssd
   # Also unmount any secondary drives if configured:
   sudo umount /srv/zedair-drives/* 2>/dev/null || true
   ```

---

## 2. Install Fresh ZDL on Target Host

1. Attach your primary external drive (plus any extra drives) to the Target host. If the desktop auto-mounted any drive under `/media/...`, unmount it first.
2. Run the fresh installer:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/kvaswin382/somedl/v3.2/setup.sh | sudo bash
   ```
   Choose your **Primary Drive** when prompted (the installer never formats or deletes existing `Zedair/` files).
3. **If you have secondary drives (`v3.2+`)**, register each extra drive by UUID (`lsblk -f` shows UUIDs):
   ```bash
   sudo bash /opt/zedair/manage-drives.sh add --uuid YOUR-DRIVE-UUID --label "Media 2TB"
   ```
   Use `--fstype ext4` if an extra drive is formatted as `ext4` instead of `exfat`.
4. Stop services on the Target host before restoring your data (do **not** complete web account setup on the fresh install):
   ```bash
   sudo systemctl stop zedair zedair-transmission
   ```

---

## 3. Transfer Data (Choose Option A or Option B)

### Option A — Direct LAN Transfer via `rsync` (Fastest)

Run from the **Source** host (replace `USER@TARGET_IP` with your Target SSH login):

1. **Copy ZDL state, database, cookies, plugins, rclone config, and torrent resume data:**
   ```bash
   sudo rsync -aHAX --exclude 'transmission/settings.json' /var/lib/zedair/ USER@TARGET_IP:/tmp/zdl-state/
   ```
2. **Copy media files (skip this step if you physically moved the external drive(s)):**
   ```bash
   sudo rsync -aHAX /srv/zedair-ssd/Zedair/ USER@TARGET_IP:/srv/zedair-ssd/Zedair/
   # Repeat for any secondary drives, matching mount names if moving drive-to-drive:
   # sudo rsync -aHAX /srv/zedair-drives/drive-2/Zedair/ USER@TARGET_IP:/srv/zedair-drives/drive-2/Zedair/
   ```
3. **Apply state on the Target host:**
   ```bash
   sudo rsync -aHAX --delete --exclude 'transmission/settings.json' /tmp/zdl-state/ /var/lib/zedair/
   sudo rm -rf /tmp/zdl-state
   sudo chown -R zedair:zedair /var/lib/zedair
   sudo chmod 700 /var/lib/zedair
   ```

---

### Option B — Transfer via ZDL Rclone Backup Archive

Use this when hosts cannot reach each other over LAN (or you already use cloud backups).

1. **Before stopping Source**, run a one-time backup in **Settings → Rclone → Backups**:
   - **Scope:** Select **`System & Settings`** (if physically moving drives) or **`All Drives + System`** (if cloning media through cloud too).
   - **Archive Format:** **`7z`** (AES-256 password protected, recommended) or **`TAR.GZ`** (if backing up to an rclone `crypt` remote).
2. Download the backup file onto the Target host and extract it:
   ```bash
   mkdir -p /tmp/zdl-restore && cd /tmp/zdl-restore
   sudo apt-get update && sudo apt-get install -y p7zip-full
   7z x /path/to/backup.7z
   # (Or for TAR.GZ: tar -xzf /path/to/backup.tar.gz)
   ```
3. Restore state on Target (keeping Target's `transmission/settings.json`):
   ```bash
   sudo rsync -a --delete --exclude 'transmission/settings.json' /tmp/zdl-restore/system/state/ /var/lib/zedair/
   sudo chown -R zedair:zedair /var/lib/zedair
   sudo chmod 700 /var/lib/zedair
   ```
4. **If restoring media from backup too**, copy extracted folders onto Target drives:
   ```bash
   sudo cp -a /tmp/zdl-restore/ssd/. /srv/zedair-ssd/Zedair/
   # If the backup contains extra drives under drives/<id>/:
   # sudo cp -a /tmp/zdl-restore/drives/drive-2/. /srv/zedair-drives/drive-2/Zedair/
   ```
5. Remove the temporary directory (it holds your cookies and database):
   ```bash
   rm -rf /tmp/zdl-restore
   ```

---

## 4. Start Services & Quick Check

On the **Target** host:

```bash
sudo systemctl daemon-reload
sudo systemctl start zedair-transmission zedair
sudo systemctl status zedair zedair-transmission --no-pager
```

Open **`http://zed.local`** (or **`http://<TARGET-IP>:8787`**) and sign in with your **existing Source username & password**:

- **Settings → Storage:** Confirm all drives appear healthy (`Ready`); if you changed drive IDs, re-pick your **Default Write Drive**.
- **Files / Reels:** Confirm folders load across drives (run a quick **Reindex** in `/reels/settings` if needed).
- **Torrents & Queue:** Confirm active/paused jobs and torrent lists appear, then click **Resume Queue**.
- **Settings → Platforms & General:** Confirm cookies remain `Active Session` and click **Send Test Alert** if Telegram alerts are enabled.
- **Custom Port/Host (optional):** If the old host used a custom HTTP port or `speedtest`, edit `/etc/zedair/config.json` and run `sudo bash /opt/zedair/install-speedtest.sh`.
