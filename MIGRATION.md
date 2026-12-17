# ZDL Full System Migration Guide

This guide explains how to migrate an entire ZDL installation (**database, queue history, settings, cookies, custom yt-dlp plugins, rclone remotes, schedules, and External Storage media**) from an existing Ubuntu/Debian host (**Source**) to a new Ubuntu/Debian host (**Target**) without losing any data.

---

## What Needs to Move

ZDL cleanly separates state, configuration, application code, and media:

| Component | Path on Host | Purpose |
| --- | --- | --- |
| Media & Partial Staging | `/srv/zedair-ssd/Zedair/` | Downloaded media, thumbnails, `.incomplete/`, `Torrents/` |
| State & Secrets | `/var/lib/zedair/` | `desk.sqlite3` (admin, jobs, settings, usage, activity), `cookies-*.txt`, `rclone.conf`, `yt-dlp-plugins/`, `transmission/`, `backup-password` |
| Service Config | `/etc/zedair/` | `config.json` (port, bind host, `ssd_uuid`), `local-address-enabled` |
| Application Code | `/opt/zedair/` | Installed fresh on the Target via `setup.sh` (do **not** copy `/opt/zedair/venv`) |

---

## Method A: Migrate via ZDL Rclone Backup + Drive Transfer (Recommended)

Use this method when moving your External Storage USB drive physically from the Source host to the Target host (or backing up both System + External Storage to cloud).

### Step 1: Create a Final Backup on the Source Host

1. Pause queue activity (**Queue → Pause Queue**) and wait for active downloads/torrents to settle.
2. Open **Settings → Rclone → Backups**:
   - **Backup Type:** `One-Time Backup Now`
   - **Scope:** Choose **`System & Settings`** if moving the physical External Storage drive directly, or **`System + External Storage`** if cloning storage over cloud too.
   - **Archive Format:** Choose **`7z` (AES-256 encrypted)** (recommended — protects credentials, cookies, and admin hashes with a passphrase), or **`TAR.GZ`** if targeting an rclone `crypt` remote.
3. Click **Run One-Time Backup Now** and wait until status reports **Completed**. Note the remote archive filename (e.g. `zedair-<appid>/20261217T...-jobid.7z`).

### Step 2: Safely Detach External Storage from Source Host

On the Source host:

```bash
sudo systemctl stop zedair zedair-transmission
sudo umount /srv/zedair-ssd
```

Wait until `umount` finishes cleanly, then unplug the External Storage drive from the Source host.

### Step 3: Install Fresh ZDL Base on Target Host

1. Connect your External Storage drive to the Target host (keep it **unmounted**; if desktop auto-mounts it, `sudo umount /media/...` first).
2. Run the one-step installer on the Target host:

```bash
curl -fsSL https://raw.githubusercontent.com/kvaswin382/somedl/v3/setup.sh | sudo bash
```

3. Select your External Storage drive when prompted. The installer mounts `/srv/zedair-ssd` without formatting and leaves all existing files in `/srv/zedair-ssd/Zedair` untouched.
4. Do **not** run web setup yet — stop services cleanly before restoring your database and secrets:

```bash
sudo systemctl stop zedair zedair-transmission
```

### Step 4: Restore System State & Config on Target Host

Fetch your backup archive onto the Target host (or extract directly):

```bash
mkdir -p /tmp/zdl-restore
cd /tmp/zdl-restore
# Example for 7z archive:
sudo apt-get update && sudo apt-get install -y p7zip-full
7z x /path/to/backup.7z
# (Or for TAR.GZ: tar -xzf /path/to/backup.tar.gz)
```

Back up the fresh Target UUID from `/etc/zedair/config.json` in case you changed drives, then restore `/var/lib/zedair` cleanly:

```bash
# Inspect Target drive UUID first
jq -r .ssd_uuid /etc/zedair/config.json || cat /etc/zedair/config.json

# Keep a copy of Target config.json before replacing state
sudo cp /etc/zedair/config.json /etc/zedair/config.json.target

# Replace fresh state directory with restored state
sudo rm -rf /var/lib/zedair/*
sudo cp -a /tmp/zdl-restore/system/state/. /var/lib/zedair/
sudo chown -R zedair:zedair /var/lib/zedair
sudo chmod 700 /var/lib/zedair
sudo chmod -R go-rwx /var/lib/zedair
```

> [!IMPORTANT]
> If restoring from **`System + External Storage`** onto a **brand-new empty drive**, copy `/tmp/zdl-restore/ssd/.` into `/srv/zedair-ssd/Zedair/` and keep the Target host's new `/etc/zedair/config.json` (`ssd_uuid` stays matched to the Target physical drive!).

If migrating `config.json` settings (such as custom `port`, `host`, or TLS paths), merge them while ensuring `ssd_uuid` matches the Target physical drive (`lsblk -f` / `/dev/disk/by-uuid`):

```bash
sudo python3 - <<'PY'
import json
from pathlib import Path

old_cfg = json.loads(Path('/tmp/zdl-restore/system/config.json').read_text())
cur_cfg = json.loads(Path('/etc/zedair/config.json.target').read_text())
cur_cfg.update({
    'port': old_cfg.get('port', 8787),
    'host': old_cfg.get('host', '0.0.0.0'),
    'setup_key_hash': old_cfg.get('setup_key_hash', cur_cfg.get('setup_key_hash', '')),
})
Path('/etc/zedair/config.json').write_text(json.dumps(cur_cfg, indent=2) + '\n')
PY
sudo chown root:zedair /etc/zedair/config.json
sudo chmod 640 /etc/zedair/config.json
```

If you copied `transmission/settings.json` inside `system/state/transmission/`, update its `rpc-password` OR ensure `config.json`'s `rpc_password` matches `old_cfg['rpc_password']` (if you kept Target `config.json`, copy `old_cfg['rpc_password']` from restored `old_cfg` so Transmission RPC authenticates immediately!):

```bash
sudo python3 - <<'PY'
import json
from pathlib import Path
old_cfg = json.loads(Path('/tmp/zdl-restore/system/config.json').read_text())
cur_path = Path('/etc/zedair/config.json')
cur_cfg = json.loads(cur_path.read_text())
if 'rpc_password' in old_cfg:
    cur_cfg['rpc_password'] = old_cfg['rpc_password']
    cur_path.write_text(json.dumps(cur_cfg, indent=2) + '\n')
PY
```

Clean temporary restore directory cleanly (it holds cookies and database):

```bash
rm -rf /tmp/zdl-restore
```

---

## Method B: Direct Host-to-Host Transfer via SSH / `rsync`

If both Source and Target hosts are online on your LAN:

1. Stop ZDL services on both hosts:
   ```bash
   sudo systemctl stop zedair zedair-transmission
   ```
2. On Target, run `setup.sh` first so system user `zedair`, `/opt/zedair/venv`, Transmission, FFmpeg, Deno, Chromium, and `/etc/fstab` are properly installed, then stop services on Target (`sudo systemctl stop zedair zedair-transmission`).
3. Transfer `/var/lib/zedair` preserving ownership/permissions from Source to Target:
   ```bash
   sudo rsync -aHAX --delete /var/lib/zedair/ TARGET_ADMIN@TARGET_IP:/tmp/zedair-state/
   ```
4. On Target:
   ```bash
   sudo rsync -aHAX --delete /tmp/zedair-state/ /var/lib/zedair/
   sudo rm -rf /tmp/zedair-state
   sudo chown -R zedair:zedair /var/lib/zedair
   sudo chmod 700 /var/lib/zedair
   ```
5. Ensure `/etc/zedair/config.json`'s `rpc_password` matches `/var/lib/zedair/transmission/settings.json` (`rpc-password`), while `ssd_uuid` matches Target's attached drive UUID.

---

## Step 5: Start Services & Verify Migration

On the Target host:

```bash
sudo systemctl daemon-reload
sudo systemctl start zedair-transmission zedair
sudo systemctl status zedair zedair-transmission --no-pager
```

Then open **`http://zed.local`** (or **`http://<TARGET-IP>:8787`**) and sign in with your existing username & password:

1. **External Storage:** Confirm header chip shows free space without mount errors.
2. **Queue & Torrents:** Verify queued items and torrents are intact; verify any paused/resumable downloads before clicking **Resume Queue**.
3. **Settings → Platforms & Cookies:** Confirm saved session badges remain `Active Session`.
4. **Settings → Rclone:** Confirm configured remotes load in the **Remotes** list.
5. **Settings → General → Telegram:** Click **Send Test Alert** to verify bot notifications from the new host.
6. **Optional Tools:** If using Ookla Speedtest, install the CLI binary on the Target host (`sudo bash /opt/zedair/install-speedtest.sh`).
