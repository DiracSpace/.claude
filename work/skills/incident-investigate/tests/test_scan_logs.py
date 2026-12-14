"""scan_logs.py: every log format, time zones, and what it does with rows it cannot read."""
import datetime
import json
import unittest

from support import TempDirCase, run

KIBANA_HEADER = "_id,@timestamp,service.name,log.level,message,trace.id\n"


def kibana_row(identity: str, stamp: str, message: str, level: str = "Error", trace: str = "t1") -> str:
    return f'{identity},"{stamp}",Forms.Api,{level},"{message}",{trace}\n'


def rows(result) -> list[list[str]]:
    return [line.split("\t") for line in result.stdout.splitlines()[1:]]


class FormatTests(TempDirCase):
    def test_kibana_csv_needs_an_offset_and_applies_it(self):
        path = self.write("a.csv", KIBANA_HEADER + kibana_row("1", "Oct 28, 2026 @ 14:41:40.123", "boom"))
        refused = run("scan_logs.py", "find", path)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("--utc-offset", refused.stderr + refused.stdout)
        result = run("scan_logs.py", "find", path, "--utc-offset", "-6")
        self.assertEqual(rows(result)[0][0], "2026-10-28 20:41:40.123")

    def test_offset_is_detected_from_kafka_timestamps(self):
        produced = datetime.datetime(2026, 10, 28, 20, 41, 40, tzinfo=datetime.timezone.utc)
        ms = int(produced.timestamp() * 1000)
        body = "".join(kibana_row(str(i), "Oct 28, 2026 @ 14:41:40.000", f"Consuming message unix timestamp: {ms}") for i in range(3))
        path = self.write("kafka.csv", KIBANA_HEADER + body)
        self.assertIn("offset: -6 hours", run("scan_logs.py", "offset", path).stdout)
        self.assertEqual(rows(run("scan_logs.py", "find", path))[0][0], "2026-10-28 20:41:40.000")

    def test_zoned_json_needs_no_offset(self):
        hits = {"hits": {"hits": [{"_id": "a", "_source": {"@timestamp": "2026-10-30T16:15:02.500Z", "message": "es hit", "log": {"level": "Error"}, "service": {"name": "Forms.Api"}, "trace": {"id": "t9"}}}]}}
        path = self.write("es.json", json.dumps(hits))
        self.assertIn("offset: 0 hours", run("scan_logs.py", "offset", path).stdout)
        found = rows(run("scan_logs.py", "find", path))
        self.assertEqual(found[0][:4], ["2026-10-30 16:15:02.500", "Forms.Api", "Error", "t9"])

    def test_flat_array_and_one_object_per_line_in_a_json_file(self):
        records = [{"@timestamp": "2026-10-30T16:15:01Z", "message": "one"}, {"@timestamp": "2026-10-30T16:15:02Z", "message": "two"}]
        array = self.write("array.json", json.dumps(records))
        lines = self.write("lines.json", "\n".join(json.dumps(r) for r in records) + "\n")
        for path in (array, lines):
            with self.subTest(path=path):
                result = run("scan_logs.py", "find", path)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([r[4] for r in rows(result)], ["one", "two"])

    def test_serilog_compact_json_renders_the_template(self):
        path = self.write("clef.ndjson", json.dumps({"@t": "2026-10-30T16:15:01Z", "@mt": "Contact {ContactId} matches no EnrollmentContact", "@l": "Warning", "ContactId": 7}) + "\n" + json.dumps({"@t": "2026-10-30T16:15:04Z", "@m": "plain", "@x": "System.Exception: boom"}) + "\n")
        found = rows(run("scan_logs.py", "find", path))
        self.assertEqual((found[0][2], found[0][4]), ("Warning", "Contact 7 matches no EnrollmentContact"))
        self.assertEqual(found[1][2], "Information", "a compact event without @l is Information")

    def test_text_log_keeps_the_stack_with_its_record(self):
        text = (
            "2026-10-30 10:15:01.123 -06:00 [INF] Request starting\n"
            "2026-10-30 10:15:02.500 -06:00 [ERR] Forms returned 500\n"
            "System.InvalidOperationException: user not active\n"
            "   at Forms.UsersRepository.Get() in UsersRepository.cs:line 57\n"
            "2026-10-30 10:15:03.000 -06:00 WARN later\n"
        )
        path = self.write("app.log", text)
        found = rows(run("scan_logs.py", "find", path))
        self.assertEqual([(r[0], r[2]) for r in found], [("2026-10-30 16:15:01.123", "Information"), ("2026-10-30 16:15:02.500", "Error"), ("2026-10-30 16:15:03.000", "Warning")])
        digest = run("scan_logs.py", "digest", path, "--out", self.path("digest"))
        self.assertEqual(digest.returncode, 0, digest.stderr)
        with open(self.path("digest", "errors-01.txt"), encoding="utf-8") as handle:
            self.assertIn("UsersRepository.cs:line 57", handle.read())

    def test_text_without_a_zone_is_local_time(self):
        path = self.write("naive.txt", "2026-10-30 10:15:02,500 ERROR no zone\n")
        self.assertNotEqual(run("scan_logs.py", "find", path).returncode, 0)
        self.assertEqual(rows(run("scan_logs.py", "find", path, "--utc-offset", "-6"))[0][0], "2026-10-30 16:15:02.500")

    def test_mixed_zones_sort_by_utc(self):
        zoned = self.write("zoned.log", "2026-10-30 10:15:01.000 -06:00 [INF] first\n")
        naive = self.write("naive.log", "2026-10-30 10:15:02.000 [INF] second, local\n")
        found = rows(run("scan_logs.py", "find", zoned, naive, "--utc-offset", "-6"))
        self.assertEqual([(r[0], r[4]) for r in found], [("2026-10-30 16:15:01.000", "first"), ("2026-10-30 16:15:02.000", "second, local")])

    def test_overlapping_exports_count_a_row_once(self):
        first = self.write("a.csv", KIBANA_HEADER + kibana_row("same", "Oct 28, 2026 @ 14:41:40.000", "boom"))
        second = self.write("b.csv", KIBANA_HEADER + kibana_row("same", "Oct 28, 2026 @ 14:41:40.000", "boom") + kibana_row("other", "Oct 28, 2026 @ 14:41:41.000", "later"))
        self.assertEqual(len(rows(run("scan_logs.py", "find", first, second, "--utc-offset", "-6"))), 2)


class FilterTests(TempDirCase):
    def setUp(self):
        super().setUp()
        body = (
            kibana_row("1", "Oct 28, 2026 @ 14:00:00.000", "request ok", "Information", "tA")
            + kibana_row("2", "Oct 28, 2026 @ 14:00:01.000", "matches no EnrollmentContact", "Warning", "tB")
            + kibana_row("3", "Oct 28, 2026 @ 14:00:02.000", "boom", "Error", "tB")
        )
        self.csv = self.write("f.csv", KIBANA_HEADER + body)

    def find(self, *args: str):
        return rows(run("scan_logs.py", "find", self.csv, "--utc-offset", "-6", *args))

    def test_level_grep_trace_and_window(self):
        self.assertEqual([r[4] for r in self.find("--level", "Warning,Error")], ["matches no EnrollmentContact", "boom"])
        self.assertEqual([r[4] for r in self.find("--grep", "no enrollment")], ["matches no EnrollmentContact"])
        self.assertEqual(len(self.find("--trace", "tB")), 2)
        self.assertEqual([r[4] for r in self.find("--from", "2026-10-28T20:00:01", "--to", "2026-10-28T20:00:01.5")], ["matches no EnrollmentContact"])

    def test_traces_pulls_in_the_whole_request(self):
        self.assertEqual(len(self.find("--grep", "boom", "--traces")), 2)

    def test_max_rows(self):
        self.assertEqual(len(self.find("--max-rows", "1")), 1)


class UnreadableInputTests(TempDirCase):
    def test_unreadable_timestamps_are_reported_not_dropped_silently(self):
        path = self.write("partial.csv", "@timestamp,message\n" + '"Oct 28, 2026 @ 14:41:40.123",ok\n"28 oct",bad\n')
        result = run("scan_logs.py", "find", path, "--utc-offset", "-6")
        self.assertEqual([r[4] for r in rows(result)], ["ok"])
        self.assertIn("1 row(s) have no readable @timestamp", result.stderr)
        self.assertIn("28 oct", result.stderr)

    def test_a_file_with_no_readable_timestamp_is_an_error(self):
        path = self.write("none.csv", "Timestamp,message\n" + '"28 oct 2026",bad\n')
        result = run("scan_logs.py", "find", path, "--utc-offset", "-6")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no readable @timestamp", result.stdout + result.stderr)

    def test_text_with_no_timestamped_line_points_at_the_description(self):
        path = self.write("pasted.txt", "Just an exception\n   at Foo.Bar() in Foo.cs:line 3\n")
        result = run("scan_logs.py", "find", path)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("problem description", result.stdout + result.stderr)

    def test_invalid_json_is_named(self):
        path = self.write("bad.json", '[{"@timestamp": ')
        result = run("scan_logs.py", "find", path)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not valid JSON", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
