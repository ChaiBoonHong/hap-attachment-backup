"""Unit tests for the parts that do not need Docker or HAP: python3 -m unittest discover -s tests"""

import http.server
import json
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import hap_attachment_backup as hb  # noqa: E402

CFG = {"TITLE_MAX_CHARS": 100, "NAME_MAX_CHARS": 150, "DELIMITER": "_"}


class Naming(unittest.TestCase):
    def test_file_name(self):
        ref = {"fid": "f1", "title": "INV-001", "name": "abc.pdf", "oname": "Invoice March.pdf"}
        self.assertEqual(hb.file_name(ref, CFG), "INV-001_Invoice March.pdf")

    def test_bad_characters_and_empty_title(self):
        ref = {"fid": "f1", "rowId": "row-9", "title": "", "name": "x.png", "oname": 'a/b:c*?"<>|.png'}
        self.assertEqual(hb.file_name(ref, CFG), "row-9_a-b-c------.png")

    def test_unique(self):
        used = set()
        self.assertEqual(hb.unique("A_b.pdf", used), "A_b.pdf")
        self.assertEqual(hb.unique("a_B.pdf", used), "a_B (2).pdf")

    def test_long_name_fits_bytes(self):
        ref = {"fid": "f1", "title": "中" * 100, "name": "x.docx", "oname": "文" * 150}
        self.assertLessEqual(len(hb.file_name(ref, CFG).encode("utf-8")), 240)

    def test_bucket_of(self):
        self.assertEqual(hb.bucket_of("https://hap.example.com/file/mdpic/"), "mdpic")

    def test_storage_location(self):
        want = ("mdpic", "org/app/ws/20261208/a.jpg")
        for server, path in (("https://hap.example.com/file/mdpic/", "org/app/ws/20261208/"),
                             ("https://hap.example.com/file/", "mdpic/org/app/ws/20261208/"),
                             ("https://hap.example.com/file", "/mdpic/org/app/ws/20261208/"),
                             ("https://files.example.com/", "mdpic/org/app/ws/20261208/"),
                             ("mdpic/", "org/app/ws/20261208/")):
            self.assertEqual(hb.storage_location({"server": server, "path": path, "name": "a.jpg"}), want)
        # a folder called like a bucket does not replace the bucket named in 'server'
        self.assertEqual(hb.storage_location({"server": "https://h/file/mdoc/", "path": "mdpic/x/", "name": "a.pdf"}),
                         ("mdoc", "mdpic/x/a.pdf"))
        self.assertEqual(hb.storage_location({}), ("", ""))


class SetsAndRetention(unittest.TestCase):
    def make(self, base, name, copied, failed):
        os.makedirs(os.path.join(base, name))
        with open(os.path.join(base, name, "summary.txt"), "w") as f:
            f.write(f"files_copied={copied}\ncopy_failures={failed}\n")

    def test_order_and_prune_keeps_good_fulls(self):
        with tempfile.TemporaryDirectory() as base:
            for d in ("2026-10-01", "2026-10-08", "2026-10-15"):
                self.make(base, f"full-{d}_0200", 20, 0)
            self.make(base, "full-2026-10-22_0200", 0, 20)          # failed night
            self.make(base, "incr-2026-10-15_0200", 1, 0)
            sets = hb.list_sets(base)
            self.assertLess(sets.index("full-2026-10-15_0200"), sets.index("incr-2026-10-15_0200"))
            self.assertEqual(sets[-1], "full-2026-10-22_0200")
            hb.prune({"BACKUP_DIR": base, "KEEP_FULL": 2, "KEEP_INCR_DAYS": 100000})
            self.assertEqual([d for d in hb.list_sets(base) if d.startswith("full")],
                             ["full-2026-10-08_0200", "full-2026-10-15_0200", "full-2026-10-22_0200"])


class LogRotationCheck(unittest.TestCase):
    def run_check(self, rotate_file_exists, tool, schedule="logrotate.timer"):
        lines = []
        rep = hb.Report(lines.append)
        saved = hb.os.path.exists, hb.logrotate_path, hb.logrotate_schedule, hb.file_log
        old_exists = saved[0]
        try:
            hb.os.path.exists = lambda p: rotate_file_exists if p == hb.ROTATE_FILE else old_exists(p)
            hb.logrotate_path = lambda: tool
            hb.logrotate_schedule = lambda: schedule
            hb.file_log = lambda *a, **k: None
            with tempfile.TemporaryDirectory() as d:
                hb.check_logging({"LOG_FILE": os.path.join(d, "t.log"), "LOG_LEVEL": "INFO"}, rep)
        finally:
            hb.os.path.exists, hb.logrotate_path, hb.logrotate_schedule, hb.file_log = saved
        return rep, "\n".join(lines)

    def test_ok_when_installed_and_scheduled(self):
        rep, out = self.run_check(True, "/usr/sbin/logrotate")
        self.assertEqual((rep.fails, rep.warns), (0, 0))
        self.assertIn("[ OK ] log rotation", out)

    def test_fails_when_logrotate_missing(self):
        rep, out = self.run_check(True, None)
        self.assertEqual((rep.fails, rep.warns), (1, 0))
        self.assertIn("[FAIL] logrotate is not installed (required)", out)
        self.assertIn("run install.sh again (it installs logrotate)", out)

    def test_warns_when_not_set_up(self):
        rep, out = self.run_check(False, "/usr/sbin/logrotate")
        self.assertEqual((rep.fails, rep.warns), (0, 1))
        self.assertIn("log rotation is not set up", out)

    def test_warns_when_not_scheduled(self):
        rep, out = self.run_check(True, "/usr/sbin/logrotate", schedule=None)
        self.assertEqual((rep.fails, rep.warns), (0, 1))
        self.assertIn("systemctl enable --now logrotate.timer", out)


class Config(unittest.TestCase):
    def test_load_conf(self):
        with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
            f.write("BACKUP_DIR=/backups\nKEEP_FULLS=3\nLOG_LEVEL=warn\nINCLUDE_APPS=a, b\n")
        try:
            cfg, warns = hb.load_conf(f.name)
        finally:
            os.remove(f.name)
        self.assertEqual(cfg["BACKUP_DIR"], "/backups")
        self.assertEqual(cfg["LOG_LEVEL"], "WARNING")
        self.assertEqual(cfg["INCLUDE_APPS"], ["a", "b"])
        self.assertEqual(cfg["MONGO_CONTAINER"], "auto")
        self.assertTrue(any("KEEP_FULLS" in w for w in warns))

    def test_bad_number(self):
        with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
            f.write("KEEP_FULL=four\n")
        try:
            with self.assertRaises(hb.ConfigError):
                hb.load_conf(f.name)
        finally:
            os.remove(f.name)

    def test_mask(self):
        self.assertEqual(hb.mask("mongodb://admin:s3cret@db:27017/admin"), "mongodb://admin:***@db:27017/admin")


if __name__ == "__main__":
    unittest.main()


class RecordFolders(unittest.TestCase):
    CFG = dict(CFG, RECORD_FOLDERS=True)

    def test_off_by_default(self):
        f = hb.Folders()
        ref = {"appId": "a1", "app": "AP", "wsId": "w1", "ws": "DO Log", "rowId": "r1", "title": "DO-1"}
        self.assertEqual(f.dest(ref, CFG), os.path.join("AP", "DO Log"))

    def test_title_folder_and_duplicate_titles(self):
        f = hb.Folders()
        a = {"appId": "a1", "app": "AP", "wsId": "w1", "ws": "DO Log", "rowId": "row-aaaaaa", "title": "DO/1"}
        b = dict(a, rowId="row-bbbbbb")
        self.assertEqual(f.dest(a, self.CFG), os.path.join("AP", "DO Log", "DO-1"))
        self.assertEqual(f.dest(a, self.CFG), os.path.join("AP", "DO Log", "DO-1"))
        self.assertEqual(f.dest(b, self.CFG), os.path.join("AP", "DO Log", "DO-1 (bbbbbb)"))
        self.assertEqual(f.dest(dict(a, rowId="r9", title=""), self.CFG), os.path.join("AP", "DO Log", "r9"))

    def test_setting_values(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "backup.conf")
            for val, want in (("yes", True), ("no", False), ("", False)):
                with open(p, "w") as fh:
                    fh.write(f"RECORD_FOLDERS={val}\n")
                self.assertIs(hb.load_conf(p)[0]["RECORD_FOLDERS"], want)
            with open(p, "w") as fh:
                fh.write("RECORD_FOLDERS=maybe\n")
            with self.assertRaises(hb.ConfigError):
                hb.load_conf(p)


class FindRemoved(unittest.TestCase):
    def row(self, rid, fid, name="a.pdf", size="10", title="T1"):
        return {"record_id": rid, "field_id": "f1", "file_id": fid, "original_name": name, "size": size,
                "title": title}

    def test_removed_rows(self):
        backed = [self.row("r1", "x1"), self.row("r1", "x2", "b.pdf"), self.row("r2", "x3", "c.pdf", "7")]
        refs = [{"rowId": "r1", "fieldId": "f1", "fid": "x1"},                              # still there
                {"rowId": "r2", "fieldId": "f1", "fid": "new", "oname": "C.pdf", "size": 7}]  # uploaded again
        self.assertEqual([r["file_id"] for r in hb.removed_rows(backed, refs)], ["x2"])

    def test_status(self):
        r = self.row("r1", "x1")
        self.assertEqual(hb.removed_status(r, True, 1, "_"), "removed from record")
        self.assertIn("recycle bin", hb.removed_status(r, True, 9, "_"))
        for code in (999, None):                                                # deleted for good, cleaned up
            self.assertIn("deleted for good", hb.removed_status(r, True, code, "_"))
            self.assertNotIn("recycle bin", hb.removed_status(r, True, code, "_"))
        self.assertIn("status 5", hb.removed_status(r, True, 5, "_"))
        for code in (9, 999, None, 5):
            self.assertFalse(hb.removed_status(r, True, code, "_").startswith(hb.STAGED))
        self.assertIn("field deleted", hb.removed_status(r, False, 1, "_"))
        self.assertIn("attach by hand", hb.removed_status(self.row("r1", "x1", title="A_B"), True, 1, "_"))
        self.assertIn("attach by hand (title is empty)", hb.removed_status(self.row("r1", "x1", title=""), True, 1, "_"))
        self.assertEqual(hb.removed_status(r, True, 1, "_", lost=True), hb.LOST)
        self.assertTrue(hb.removed_status(r, True, 1, "_", lost=True).startswith(hb.STAGED))

    def test_summary_counts_files_per_worksheet_and_status(self):
        def gone(ws, code, title="T1"):
            r = dict(self.row("r1", "x1", title=title), app="App", worksheet=ws)
            return dict(r, status=hb.removed_status(r, True, code, "_"))
        rows = [gone("B", 9), gone("B", 999), gone("B", None), gone("A", 1), gone("A", 1, title="A_B")]
        self.assertEqual(hb.removed_summary(rows), ["App / A: 2 files - removed from record",
                                                    "App / B: 2 files - record deleted for good",
                                                    "App / B: 1 file - record in recycle bin"])

    def test_file_without_details_in_hap_is_not_present(self):
        backed = [self.row("r1", "x1")]
        lost = {"rowId": "r1", "fieldId": "f1", "fid": "x1"}                    # the record lists it, HAP has no details
        kept = dict(lost, server="https://h/file/mdoc/", name="x.pdf", oname="a.pdf", size=10)
        self.assertEqual([hb.has_file(r) for r in (lost, kept, dict(kept, isDel=True))], [False, True, False])
        self.assertEqual(hb.removed_rows(backed, [r for r in [kept] if hb.has_file(r)]), [])
        self.assertEqual(hb.removed_rows(backed, [r for r in [lost] if hb.has_file(r)]), backed)

    def test_reimported_file_counts_as_present(self):
        # Import Attachments keeps the uploaded name: '<title>_<original name>', new file ID
        backed = [self.row("r1", "x1", "Plan", "10", title="DO-1")]
        refs = [{"rowId": "r1", "fieldId": "f1", "fid": "new", "oname": "DO-1_Plan", "size": 10, "title": "DO-1"}]
        self.assertEqual(hb.removed_rows(backed, refs, "_"), [])


class ReimportedName(unittest.TestCase):
    def test_title_not_doubled(self):
        ref = {"fid": "f1", "title": "DO-1", "name": "x.pdf", "oname": "DO-1_Invoice"}
        self.assertEqual(hb.file_name(ref, CFG), "DO-1_Invoice.pdf")
        ref = {"fid": "f1", "title": "DO-1", "name": "x.pdf", "oname": "DO-1_"}
        self.assertEqual(hb.file_name(ref, CFG), "DO-1_DO-1_.pdf")


class AppBackups(unittest.TestCase):
    H = 3.6e6                                                     # one hour in milliseconds
    NOW = hb.dt.datetime(2026, 11, 25, 10, 0).timestamp() * 1000  # local time
    DAILY = {"cycle": 1, "value": None, "on": True, "data": False, "since": 0}

    def app(self, task=None, latest=None, done="same", status=1):
        b = latest and {"time": self.NOW - latest[0] * self.H, "status": latest[1]}
        if done == "same":
            done = b if b and b["status"] == 0 else None
        elif done is not None:
            done = {"time": self.NOW - done * self.H, "status": 0}
        return {"appStatus": status, "task": task, "latest": b, "lastDone": done}

    def state(self, *a, **k):
        return hb.app_backup_state(self.app(*a, **k), self.NOW)

    def test_schedule_text(self):
        self.assertEqual(hb.schedule_text(self.DAILY), "daily")
        self.assertEqual(hb.schedule_text(dict(self.DAILY, cycle=2, value=1)), "weekly Mon")
        self.assertEqual(hb.schedule_text(dict(self.DAILY, cycle=2, value=0)), "weekly Sun")
        self.assertEqual(hb.schedule_text(dict(self.DAILY, cycle=3, value=5, data=True)), "monthly day 5 +data")
        self.assertEqual(hb.schedule_text(dict(self.DAILY, on=False)), "off")
        self.assertEqual(hb.schedule_text(None), "off")

    def test_daily_ok_and_overdue(self):
        self.assertEqual(self.state(self.DAILY, (9, 0)), ("ok", "OK"))
        self.assertEqual(self.state(self.DAILY, (26, 0)), ("ok", "OK"))           # within the grace period
        self.assertEqual(self.state(self.DAILY, (57, 0)), ("problem", "OVERDUE - last backup 2 days ago"))

    def test_weekly_is_not_overdue_after_three_days(self):
        self.assertEqual(self.state(dict(self.DAILY, cycle=2, value=1), (80, 0)), ("ok", "OK"))

    def test_failed_and_stuck(self):
        self.assertEqual(self.state(self.DAILY, (9, 10), done=33),
                         ("problem", "FAILED - last good backup 33h ago"))
        self.assertEqual(self.state(self.DAILY, (9, 10), done=None),
                         ("problem", "FAILED - no good backup kept"))
        self.assertEqual(self.state(self.DAILY, (1, 1), done=20), ("info", "queued"))
        self.assertEqual(self.state(self.DAILY, (8, 2), done=30), ("problem", "STUCK - backing up for 8h"))

    def test_no_schedule_and_new_schedule(self):
        self.assertEqual(self.state(None, (100, 0)), ("info", "no schedule"))
        self.assertEqual(self.state(dict(self.DAILY, on=False)), ("info", "no schedule, no backup"))
        new = dict(self.DAILY, since=self.NOW - 2 * self.H)
        self.assertEqual(self.state(new), ("info", "waiting for the first scheduled backup"))
        self.assertEqual(self.state(new, (200, 0)), ("ok", "OK"))                # schedule changed 2h ago
        self.assertEqual(self.state(self.DAILY), ("problem", "NO BACKUP - scheduled, but none was made"))

    def test_inactive_app(self):
        self.assertEqual(self.state(self.DAILY, status=3)[0], "info")

    def test_day_strip(self):
        t = lambda d, h: hb.dt.datetime(2026, 11, d, h, 40).timestamp() * 1000
        recent = [{"time": t(25, 0), "status": 0}, {"time": t(23, 0), "status": 10},
                  {"time": t(22, 0), "status": 10}, {"time": t(22, 9), "status": 0}, {"time": t(21, 0), "status": 1}]
        self.assertEqual(hb.day_strip(recent, 7, hb.dt.date(2026, 11, 25)), "..~+x.+")

    def test_fit_wide_characters(self):
        self.assertEqual(hb.fit("应付账款", 10), "应付账款  ")
        self.assertEqual(hb.disp_width(hb.fit("定时备份_应付账款部门", 10)), 10)
        self.assertEqual(hb.fit("Account Payable Dept", 10), "Account ..")


class Webhook(http.server.BaseHTTPRequestHandler):
    """Stands in for HAP: keeps what it receives and gives the answer the test sets."""

    def do_POST(self):
        self.server.got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.reply()

    def do_GET(self):
        self.server.got.append("GET")
        self.reply()

    def reply(self):
        code, headers, body = self.server.answer
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class SendRow(unittest.TestCase):
    ROW = {"key": "last-run", "name": "\u5e94\u4ed8\u8d26\u6b3e", "files": 3}

    def setUp(self):
        self.hap = http.server.HTTPServer(("127.0.0.1", 0), Webhook)
        self.hap.got = []                                              # below: HAP's standard answer
        self.hap.answer = (200, {}, '{"status":1,"data":{"sourceId":"a","instanceId":"b"},'
                                    '"msg":"\u6210\u529f"}'.encode())
        self.url = f"http://127.0.0.1:{self.hap.server_port}/api/workflow/hooks/secret-id"
        threading.Thread(target=self.hap.serve_forever, daemon=True).start()

    def tearDown(self):
        self.hap.shutdown()
        self.hap.server_close()

    def error(self, code, body=b"", **headers):
        self.hap.answer = (code, headers, body)
        with self.assertRaises(hb.ReportError) as e:
            hb.send_row(self.url, self.ROW)
        self.assertNotIn("secret-id", str(e.exception))
        return str(e.exception)

    def test_accepted(self):
        hb.send_row(self.url, self.ROW)
        self.assertEqual(self.hap.got, [self.ROW])

    def test_http_200_is_not_enough(self):
        # what HAP answers for an address it does not know
        self.assertIn("did not accept", self.error(200, '{"status":2,"msg":"\u672a\u627e\u5230\u6d41\u7a0b"}'.encode()))
        for body in (b'{"msg":"Missing required parameter"}', b"<html>sign in</html>", b"[]", b""):
            self.assertIn("did not accept", self.error(200, body))

    def test_workflow_not_published(self):
        # HAP's answer when the workflow is not published or is switched off: accepted, but no run
        for body in ('{"status":1,"data":{"sourceId":"a"},"msg":"\u6210\u529f"}'.encode(), b'{"status":1}'):
            self.assertIn("publish the workflow", self.error(200, body))

    def test_http_error(self):
        self.assertEqual(self.error(502), "HTTP 502")

    def test_redirect_is_reported_not_followed(self):
        self.assertIn("redirected to https://hap.example.com/***",
                      self.error(301, Location="https://hap.example.com/api/workflow/hooks/secret-id"))
        self.error(302, Location=self.url)
        self.assertEqual(self.hap.got, [self.ROW, self.ROW])                     # never repeated as a GET

    def test_no_connection(self):
        self.tearDown()
        try:
            self.assertIn("cannot connect", self.error(200))
        finally:
            self.setUp()


class ReportRows(unittest.TestCase):
    NOW = hb.dt.datetime.fromisoformat("2026-12-19T09:30:00+08:00")
    LAST = {"finished": "2026-12-19T02:00:21+08:00", "exit_code": 0, "result": "OK", "message": "48 files",
            "set": "incr-2026-12-19_0200"}

    def test_last_run_state(self):
        self.assertEqual(hb.last_run_state(self.LAST, self.NOW), (False, "OK - 48 files"))
        failed = dict(self.LAST, exit_code=2, result="COPY_FAILED", message="7 copy failures")
        self.assertEqual(hb.last_run_state(failed, self.NOW), (True, "COPY_FAILED - 7 copy failures"))
        old = dict(self.LAST, finished="2026-12-16T02:00:21+08:00")
        self.assertEqual(hb.last_run_state(old, self.NOW), (True, "OVERDUE - last run 3 days ago"))
        self.assertTrue(hb.last_run_state({}, self.NOW)[0])

    def test_attachment_rows(self):
        with tempfile.TemporaryDirectory() as base:
            for name, failed in (("full-2026-12-13_0200", 6), ("incr-2026-12-19_0200", 0)):
                os.makedirs(os.path.join(base, name))
                with open(os.path.join(base, name, "summary.txt"), "w") as f:
                    f.write(f"files_copied=48\nbytes_copied=2048\nmissing=9\ncopy_failures={failed}\n"
                            f"finished={name[5:15]}T02:00:20+08:00\n")
            hb.save_json(os.path.join(base, "last_run.json"), self.LAST)
            rows = hb.attachment_rows({"BACKUP_DIR": base}, self.NOW)
            self.assertEqual([r["key"] for r in rows], ["last-run", "incr-2026-12-19_0200", "full-2026-12-13_0200"])
            self.assertEqual([r["status"] for r in rows], ["OK - 48 files", "OK", "6 FAILED"])
            self.assertEqual([r["needs_attention"] for r in rows], ["No", "No", "No"])
            self.assertEqual(rows[2], {
                "key": "full-2026-12-13_0200", "type": "Attachment backup", "name": "full-2026-12-13_0200",
                "status": "6 FAILED", "needs_attention": "No", "last_backup": "2026-12-13 02:00", "files": 48,
                "missing": 9, "failed": 6, "size": "2.0 KB"})
        with tempfile.TemporaryDirectory() as base:                               # nothing backed up yet
            rows = hb.attachment_rows({"BACKUP_DIR": base}, self.NOW)
            self.assertEqual([(r["key"], r["needs_attention"], r["last_backup"]) for r in rows],
                             [("last-run", "Yes", "")])

    def test_address_is_hidden(self):
        url = "https://admin:pw@hap.example.com:8880/api/workflow/hooks/secret-id"
        self.assertEqual(hb.mask_url(url), "https://hap.example.com:8880/***")
        self.assertEqual(hb.mask_url("not a url"), "***")
        self.assertEqual(hb.cfg_for_log(dict(hb.DEFAULTS, REPORT_URL=url))["REPORT_URL"],
                         "https://hap.example.com:8880/***")
        self.assertEqual(hb.cfg_for_log(hb.DEFAULTS)["REPORT_URL"], "")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "backup.conf")
            for line, shown in ((f"REPORT_URL={url}\n", "REPORT_URL=***\n"), ("REPORT_URL=\n", "REPORT_URL=\n")):
                with open(path, "w") as f:
                    f.write(line)
                self.assertEqual(hb.masked_conf_text(path), shown)
