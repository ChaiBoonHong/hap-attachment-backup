# Changelog

## 1.5.1 - 2026-12-24

- Fixed: `--find-removed` said `record in recycle bin` for every record that is not active, also for records that were deleted for good (status 999 in HAP's database). HAP cannot restore those, so they now have their own status. Their files are still in the backup sets.
- `--find-removed` first shows how many files each worksheet has per status, then the list. A dry run no longer refers to a `removed.csv` that it does not write.

## 1.5.0 - 2026-12-22

- `--report`: sends the results of `--status` and `--app-backups` to a HAP worksheet through a webhook workflow, so the backup status can be checked in HAP instead of on the server. One row per backup set and per app, updated in place. The last run and every app say whether they need attention, so the workflow can send a notification. Off until `REPORT_URL` is set in `backup.conf`; `--report --dry-run` prints the rows. Setup: "Backup status in HAP" in the README.
- The installer adds a daily `--report` at 09:30 to the schedule. It does nothing while `REPORT_URL` is empty.
- `--report` reads HAP's answer, not only the HTTP code: HAP also answers 200 for a webhook address it does not know. A wrong address, a workflow that is not published, a redirect or a certificate problem is logged as an error.
- `REPORT_URL` is hidden in the log and the support bundle.

## 1.4.1 - 2026-12-22

- Fixed: some files were not copied, with `could not read from storage: ... Bucket 'file' does not exist`. HAP can store the bucket name at the start of a file's `path` instead of at the end of its `server` address (seen with HAP 7.6.1). Both forms are now read. The next nightly run copies the files that failed; nothing else is copied again.
- Fixed: `--check` could report `buckets used by HAP files are missing: file` for the same reason.
- `--find-removed` also finds files that HAP has lost while the record still lists them (`no file details in HAP` in `missing.csv`), when an earlier backup set holds them. Before, it counted them as still on their records. Files of records without a title go to `attach-by-hand/`.
- A run that finds references without a file in HAP logs how to look for them in earlier sets.

## 1.4.0 - 2026-11-25

- `--app-backups [DAYS]`: HAP's own app backups (`.mdy`) of every app on one screen, instead of opening Backup & Restore app by app. One line per app: Regular Backup schedule, newest backup, backup files kept, a mark per day for the last 7 days (or DAYS, up to 60), and a status: `OK`, `OVERDUE`, `FAILED`, `STUCK`, `NO BACKUP` or `no schedule`. `--app NAME` for one app; `--quiet` prints only apps that need attention. Read from MongoDB only.
- Exit code `5` when an app backup failed, is overdue or is stuck; problems are also written to the log as warnings.
- `--support-bundle` includes the app backup report for the last 14 days.

## 1.3.0 - 2026-11-20

- `--find-removed [SET]`: finds attachments that were removed from records since they were backed up, and copies just those files into `BACKUP_DIR/restore-<date>/<App>/<Worksheet>/<Field>/` with a `removed.csv` list and `HOW-TO-IMPORT.txt`, ready for HAP Import Attachments (write mode Append). Filters: `--app`, `--worksheet`, `--field`, `--record`. Records in the recycle bin or deleted are listed, not staged.
- `RECORD_FOLDERS=yes` saves each record's files in a folder named after the record title: `<App>/<Worksheet>/<title>/<title>_<file name>`. Default `no` (unchanged layout).
- `--restore-storage` now explains when nothing was restored because every file is still in storage (removing an attachment from a record leaves the file in storage).
- `--status` lists restore folders that are still on disk.
- Files put back by Import Attachments (HAP names them `<title>_<original name>`) are recognised: `--find-removed` does not report them again, and backups no longer name them `<title>_<title>_...`.

## 1.2.0 - 2026-11-13

- `logrotate` is now required. `install.sh` installs it with the system package manager (apt-get, dnf, yum, zypper or apk) when it is missing and turns on `logrotate.timer`; if it cannot be installed, the install stops before changing anything.
- `--check` reports a missing `logrotate` as FAIL, and warns when logrotate does not run daily.

## 1.1.1 - 2026-11-13

- `--check` warns when `logrotate` is not installed (for example on minimal Debian 13 images), instead of reporting log rotation as OK while the log is never rotated. The installer prints the same warning.

## 1.1.0 - 2026-11-13

- One-line install from GitHub (`get.sh`); installs to `/opt/hap-attachment-backup` with a `hap-attachment-backup` command.
- `--check`: tests settings, Docker, MongoDB, storage (with a sample file read), disk, log, schedule and the last run, with a fix for each problem.
- `--status`, `--log [N]` and `--support-bundle [DIR]`.
- Logging: run IDs on every line, `LOG_LEVEL` and `--debug` (every command and file), `--quiet`, `run.log` in each set, `last_run.json`, start-up failures recorded by the wrapper.
- Containers and the MongoDB shell are found automatically (`auto`), for international and China images.
- A run stops when the first 10 files cannot be read; files missing from storage are reported, not counted as failures.
- Failed full sets no longer count toward `KEEP_FULL`; nightly runs with nothing new write no set.
- Locking moved into the Python script (`flock` no longer needed); `install.sh --uninstall`.

## 1.0.0 - 2026-11-13

- First version: full and incremental backups named for Import Attachments, verify, restore to storage, retention, cron schedule.
