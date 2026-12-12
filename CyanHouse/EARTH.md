# Earth HDD — layout, mount, share

Earth is an 8 TB Seagate IronWolf in a USB3-SATA dock (ASMedia bridge
`174c:55aa`, UAS): one GPT partition over the whole disk, ext4, label `EARTH`,
UUID `9447da67-ef76-42b3-ad52-c6ee2eed88bb`. It replaced Pangea (4 TB, UUID
`E408CE9E08CE6F5C`) in September 2026. Until December 2026 it was NTFS (UUID
`BEB01463B0142505`); it was moved to ext4 in place by copying through a
temporary second partition (see "From NTFS to ext4" below). It is mounted at
`/mnt/earth`, everything in one tree at its top (until 2026-12-12 it was
split in `CYAN/`, the server's, and `EARTH/`, the PC's share):

| Folder | What |
|---|---|
| `Documents/` | The Media panel's **Documents** (`DOCUMENTS_DIR`): each user their own `Documents/<user>`, in the panel and as a WebDAV drive (below) |
| `Images/`, `Music/`, `Video/` | The Media panel's Images (one folder per user), Music, and the film and series libraries |
| `downloads/`, `temp/`, `audio-*`, `downloads-library/` | qBittorrent's and pyLoad's work, and the staging folders |
| `Archive_readonly/`, `Last_formatting/` | Kept files, reached only over SMB |

Who reads it:

| Consumer | How it sees the drive |
|---|---|
| Plex (`plexmediaserver.service`) | `/mnt/earth/Video/*`, `/mnt/earth/Music` |
| CyanHouse API (Movies/Music/Images panels) | `MOVIES_DIR=/mnt/earth/Video/Movies`, etc. in `config.json` |
| qBittorrent container | bind `/mnt/earth` → `/mnt/earth` (`rslave`) |
| pyLoad container | bind `/mnt/earth` → `/mnt/earth` (`rslave`) |
| earth-dav container (WebDAV, Documents only) | bind `/mnt/earth` → `/mnt/earth` (`rslave`), serves `/mnt/earth/Documents/<user>` to each user |

The PC never touches the disk itself: it talks to Samba, and only the
server reads and writes the disk.

## Mount

One line in `/etc/fstab` mounts it at boot (Pangea's udev mount rule and
automount unit were removed). After a replug the API mounts it again (next
section), since systemd doesn't remount an fstab entry on hot-plug:
```
UUID=9447da67-ef76-42b3-ad52-c6ee2eed88bb /mnt/earth ext4 defaults,nofail,x-systemd.device-timeout=180s 0 2
```
`nofail`: the boot doesn't hang if the dock is off. `device-timeout=180s`:
the dock can be slow to present the partition. `0 2`: fsck checks it before
mounting (also when the API mounts it after a replug); after a drop the ext4
journal is replayed, so there is no "dirty volume" to fix by hand any more.
`MEDIA_DRIVE_UUID` in `api/config.py` must be the same UUID: the API treats a
mount of any other device at `/mnt/earth` as dead and unmounts it.

## The API runs what needs the drive

The CyanHouse API is the lead: it always runs, and a loop in it
(`api/services/drive_watch.py`, every 10 s, status at `GET /api/drive`)
decides for the rest. The condition is `/mnt/earth/Video` being there
(`MEDIA_DRIVE_READY_DIR`).

| Event | What happens |
|---|---|
| Partition appears (boot, replug), not mounted | API runs `systemctl start mnt-earth.mount` |
| `/mnt/earth/Video` becomes readable | API starts qBittorrent, pyLoad and earth-dav, then Plex |
| `/mnt/earth/Video` gone | API stops them, and keeps them stopped |
| Mounted device isn't the plugged-in one (pulled while busy, came back as a new `sdX`) | API stops them, unmounts the dead mount, mounts the drive again next round |
| API stops, restarts or dies | `ExecStopPost` of `cyanhouse-api.service` stops them (DEPLOY.md §9); a restarted API starts them again if the drive is there |

Once started they are left alone: stopping Plex by hand while the drive is
there is not undone. The services and containers are settings
(`MEDIA_DRIVE_*` in `api/config.py`).

One-time system setup:

1. Polkit, so the API (user `claudio`) may start and stop the mount and Plex
   without a password — `/etc/polkit-1/rules.d/50-cyanhouse-drive.rules`:
   ```js
   // CyanHouse API: runs Plex and mounts Earth while the drive is there (EARTH.md)
   polkit.addRule(function (action, subject) {
       if (action.id == "org.freedesktop.systemd1.manage-units" && subject.user == "claudio") {
           var unit = action.lookup("unit"), verb = action.lookup("verb");
           if ((unit == "plexmediaserver.service" || unit == "mnt-earth.mount") &&
               (verb == "start" || verb == "stop" || verb == "restart"))
               return polkit.Result.YES;
       }
   });
   ```
2. A lazy unmount, so a drive pulled while files are open doesn't leave a
   dead mount behind (systemd's unmount otherwise fails with "target is
   busy") — `/etc/systemd/system/mnt-earth.mount.d/lazy.conf`:
   ```ini
   [Mount]
   LazyUnmount=yes
   ```
3. Plex is started by the API, not by the boot:
   `sudo systemctl disable plexmediaserver`. (A Plex update may enable it
   again; harmless — without the drive the API stops it within 10 s.)
4. The `ExecStopPost` lines in `cyanhouse-api.service` (DEPLOY.md §9).

qBittorrent and pyLoad keep compose's `restart: unless-stopped`: a
`docker stop` from the API counts as a manual stop, so Docker doesn't start
them on its own at boot, but still restarts one that crashes.

In Plex, keep *Settings → Library → Empty trash automatically after every
scan* **off** anyway: it is what would drop the whole library, watch history
included, if a scan ever ran against a missing folder.

## Permissions

Everything is owned by `claudio:claudio`, folders 775, files 664 (carried
over from the NTFS mount options in the move to ext4). About 12 000 files,
almost all under the archives, are 555: they had the Windows Read-only flag
and stay read-only, as they were on NTFS. A folder that isn't writable (from a
copy made on the server side) is fixed with:
```bash
find /mnt/earth -path /mnt/earth/lost+found -prune -o -type d ! -perm -u+w -exec chmod u+w {} +
```
Explorer only reads a folder's `desktop.ini` (custom icon) when the folder is
Read-only or System. Samba keeps its own copy of the DOS flags in an extended
attribute, so the folders get the System flag instead, set from the PC:
```powershell
Get-ChildItem E:\ -Recurse -Force -Filter desktop.ini -ErrorAction SilentlyContinue | ForEach-Object { attrib +s "$($_.DirectoryName)"; attrib +h +s "$($_.FullName)" }
```
Only needed for folders copied onto the drive from the server side; a custom
icon set from the PC through E: gets its flag from Windows.

## SMB share

Samba (`smbd`), share defined at the end of `/etc/samba/smb.conf`:
```ini
[EARTH]
   path = /mnt/earth
   browseable = yes
   read only = no
   valid users = claudio
   force user = claudio
   force group = claudio
```
The Samba password is separate from the Linux one: `sudo smbpasswd -a claudio`.
On the PC: *Map network drive* → `E:` → `\\cyanserver\EARTH` (or
`\\192.168.178.192\EARTH`), *Connect using different credentials*, user
`claudio`, *Remember my credentials*.

## Documents and WebDAV: each user's own folder

`/mnt/earth/Documents` is the Media panel's Documents
(`"DOCUMENTS_DIR": "/mnt/earth/Documents"` in config.json), and every
user has a folder of their own there, `Documents/<user>`, made the first time
they open Documents or sign in to the drive. It is private, full stop: no
sharing, no rules (`folder_access.PRIVATE`); nobody sees anyone else's
folder, and the folder itself can't be renamed, moved or deleted, only
what is in it. The same folder is reached three ways:

* the Documents tab of the Media panel (browser and app);
* a WebDAV drive, from home or outside, over the site's HTTPS (below);
* the PC, as `E:\Shared\<user>` — the PC sees the whole share, everyone's
  folders included, as it always did. Files loose in `Shared` itself are
  nobody's: the panel and the drives don't show them.

| | |
|---|---|
| Address | `https://cyanhouselan.v6.navy/earth/` at home, `https://cyanhouse.v6.navy/earth/` from outside (either works anywhere the name resolves) |
| Login | a CyanHouse user and its **password** (the one set from the account menu), or its token |
| Who | everyone who may see Documents (`"Documents"` or `"*"` in `permissions.media`, users.json) |

How it is wired:

* `earth-dav` in docker-compose.yml: rclone `serve webdav` on
  `127.0.0.1:8095` only, with an auth proxy
  (`docker/earth-dav/auth_proxy.sh`) that turns a user into their root,
  `Documents/<user>`, and makes it if missing. The API's own files in a
  folder (`.cyanhouse.json`, a vault's `.cyanhouse-vault.json`) are left out
  of the drive, so it cannot break an encrypted folder. It starts only if the drive is
  mounted, and the API starts and stops it with the drive
  (`MEDIA_DRIVE_CONTAINERS`).
* nginx (`location /earth/` in docker/nginx.conf.template) asks the API
  before every request (`auth_request` → `GET /api/earth/auth`, internal;
  a 404 from outside), and sends rclone the API's `<user>:<secret>` instead
  of the client's login. The secret, `docker/earth-dav/secret` (made by the
  API, not in git), is what the proxy checks: a request to port 8095 that
  didn't come through nginx gets nowhere. No upload size limit, no buffering.
* `api/services/earth_dav.py` checks the login. A matching password is
  remembered in memory for 10 minutes, so a syncing client doesn't pay
  ~0.3 s of PBKDF2 on every request; changing the password ends that at
  once. Wrong passwords count towards the usual lockout (5 in 15 min),
  during which the drive answers 403 to that user's password; the token
  still works.

Both sides work on the same files through Linux (Samba and rclone), so the
filesystem is safe; only the same file saved from two devices at once clashes,
and the last save wins. rclone reads a folder from disk on every listing
(`--dir-cache-time 0s`), so what the PC or the bin changes shows up at once.

Clients: Android — Solid Explorer, CX File Explorer, Material Files, or
FolderSync / Autosync for WebDAV to back up the camera roll. Windows —
*Map network drive* → `https://cyanhouse.v6.navy/earth/` (or RaiDrive).
macOS — Finder, *Go → Connect to Server*. Linux — Dolphin/Nautilus,
`davs://cyanhouse.v6.navy/earth/`.

Check from anywhere:
```bash
curl -s -o /dev/null -w '%{http_code}\n' -u cian_cl -X PROPFIND -H 'Depth: 1' https://cyanhouse.v6.navy/earth/
```
`207` is right; `401` a wrong login, `403` a user without Documents, `502`
the container down (the drive is missing, or `docker logs cyanhouse-earth-dav`);
`401` with the right login means rclone refused the secret (the proxy says
why in `docker logs cyanhouse-earth-dav`).

### The bin

Nothing deleted from a user's folder goes away at once: it moves to
`Documents/<user>/.bin/` (`api/services/doc_bin.py`), whether it was deleted in
the Documents tab, on the WebDAV drive, or by the phone's sync (which
deletes through the drive). Only deletes from the PC over SMB are still
for good.

* The drive: nginx sends every `DELETE` under `/earth/` to the API
  (`location = /_earth_delete` → `DELETE /api/earth/delete`, internal),
  which moves the item to the bin and answers `204`; rclone never sees it.
* Batches: `.bin/<YYYY-MM-DD_HH-MM-SS>/` holds what was deleted at its own
  path (`.bin/<batch>/Work/report.pdf` was `Work/report.pdf`), with
  `.cyanbin.json` listing what was deleted. Deletes less than a minute apart
  go to the same batch. A folder with no files in it is simply deleted.
* Hidden from the drive (`--exclude '/.bin/**'` in earth-dav), from the
  Documents tab's listings (`movie_prep.SERVER_FILES`) and so from the
  phone. The tab's Bin button (`BinDialog.tsx`) restores (under
  "(restored)" if the name is taken) or deletes for good.
* Batches older than 90 days (`KEEP_DAYS`) are deleted by the API every six
  hours.

The phone's sync stops only when the synced folder itself is gone
(`phone_missing`), never for what was deleted in it: rclone runs with
`--force`, and its one stop with no switch, a side with no file at all, never
happens because the app keeps a hidden `.cyansync` in the folder (and so on
the server; the Documents tab hides it, and deleting it skips the bin).

## Plex registration safety net (from Pangea, still installed)

When Plex starts it registers with plex.tv in two calls about 15 s apart;
if the second (`POST servers.plex.tv/servers.xml → 201`) fails, Plex never
retries and every app shows empty libraries. `plex-publish-check.timer`
runs 5 min after boot and then every 30 min, and restarts Plex if its log's
latest mapping state is `No server`.

`/etc/systemd/system/plex-publish-check.service`:
```ini
[Unit]
Description=Restart Plex if it failed to register with plex.tv
After=plexmediaserver.service

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'grep "mapping state set to" "/var/lib/plexmediaserver/Library/Application Support/Plex Media Server/Logs/Plex Media Server.log" | tail -1 | grep -q "No server" && systemctl restart plexmediaserver.service || true'
```

`/etc/systemd/system/plex-publish-check.timer`:
```ini
[Unit]
Description=Check Plex's plex.tv registration after boot and every 30 min

[Timer]
OnBootSec=5min
OnUnitActiveSec=30min

[Install]
WantedBy=timers.target
```

## Health check

```bash
findmnt /mnt/earth
```
```bash
docker exec cyanhouse-pyload ls /mnt/earth
```
It should list the drive's folders, not nothing.
```bash
grep -E 'servers.xml|No server' "/var/lib/plexmediaserver/Library/Application Support/Plex Media Server/Logs/Plex Media Server.log" | head
```
You want a `201 response from POST https://servers.plex.tv/servers.xml` and no `No server`.

## From NTFS to ext4 (December 2026)

The NTFS kept getting flagged dirty by the dock's USB drops (see the logs of
Sep 12 and Nov 11, 2026), so it could only be mounted with `force` and
gathered errors. With ~3 TB used and no second disk, it was moved in place:

1. `chkdsk E: /f` on Windows; NTFS shrunk to 4 TB (Windows, then checked
   with `ntfsresize --info`).
2. A temporary ext4 partition in the freed space; NTFS mounted read-only and
   copied there with `rsync -aH` (without `$RECYCLE.BIN`); file lists and
   sizes compared, a sample checksummed.
3. The NTFS partition formatted ext4, everything copied back, compared again
   (paths, sizes, modes, owners, mtimes).
4. The temporary partition and the 16 MB Microsoft reserved partition
   deleted, the data partition grown to the whole disk with `resize2fs` and
   renumbered to `sda1` (`sfdisk -r`).

The data never moved left on the disk: every step was a copy into a
partition, and the only resize was growing to the right.
