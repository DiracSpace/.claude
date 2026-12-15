"""The scripts keep their output small, and put the rest in a file: extract_facts.py, --out, the row caps and the size note."""
import os
import unittest

import fixtures
from support import TempDirCase, run

REPORT = """\
Forms returns HTTP 500 when Ada Reese is added to an observation on Oct 30, 2026 @ 10:15:02.500 (2026-10-30T16:15:02.500Z).
POST /api/observations failed through /EnrollmentApi.Observations.v1.Observations/CreateObservation.
System.InvalidOperationException: User 11111111-2222-4333-8444-555555555555 is not active
   at EdGraph.Services.Forms.Infrastructure.UsersRepository.GetAsync(Guid id) in C:\\src\\Forms\\UsersRepository.cs:line 57
   at EdGraph.Services.Forms.Application.CreateObservationCommandHandler.Handle() in C:\\src\\Forms\\CreateObservationCommandHandler.cs:line 31
Trace 0123456789abcdef0123456789abcdef. Maybe the forms-jobs fix (commit abcdef0123) or bug 19287, see AB#19079.
Traceback: File "/app/sync.py", line 88, in run
ValueError: bad roster
  at Object.run (/srv/app/index.js:12:5)
  at com.acme.Orders.place(Orders.java:204)
"""


def facts(text: str) -> set[tuple[str, str]]:
    return {tuple(line.split("\t")[:2]) for line in text.splitlines() if line and not line.startswith("#")}


class ExtractFactsTests(TempDirCase):
    def extract(self, text: str):
        return run("extract_facts.py", self.write("description.txt", text))

    def test_pulls_every_kind_of_fact_out_of_a_pasted_report(self):
        result = self.extract(REPORT)
        self.assertEqual(result.returncode, 0, result.stderr)
        found = facts(result.stdout)
        for expected in [
            ("exception", "System.InvalidOperationException"),
            ("exception", "ValueError"),
            ("frame", "UsersRepository.cs:57"),
            ("frame", "CreateObservationCommandHandler.cs:31"),
            ("frame", "sync.py:88"),
            ("frame", "index.js:12"),
            ("frame", "Orders.java:204"),
            ("id", "11111111222243338444555555555555"),
            ("id", "0123456789abcdef0123456789abcdef"),
            ("time", "2026-10-30T16:15:02.500Z"),
            ("time", "Oct 30, 2026 @ 10:15:02.500"),
            ("request", "/api/observations"),
            ("request", "/EnrollmentApi.Observations.v1.Observations/CreateObservation"),
            ("status", "500"),
            ("name", "CreateObservationCommandHandler"),
            ("commit", "abcdef0123"),
            ("ticket", "19287"),
            ("ticket", "19079"),
        ]:
            self.assertIn(expected, found)

    def test_the_exception_keeps_its_message(self):
        line = next(l for l in self.extract(REPORT).stdout.splitlines() if l.startswith("exception\tSystem."))
        self.assertTrue(line.endswith("is not active"), line)

    def test_a_guid_is_reported_once_whatever_its_spelling(self):
        out = self.extract("11111111-2222-4333-8444-555555555555 and 11111111222243338444555555555555").stdout
        self.assertEqual([l for l in out.splitlines() if l.startswith("id\t")], ["id\t11111111222243338444555555555555\t"])

    def test_hostile_text_cannot_make_a_pattern_backtrack(self):
        """CodeQL py/redos: a long run of capitals once made the name pattern take minutes."""
        hostile = [
            "Ab" + "A" * 30 + "!",
            "Ab" + "A" * 50_000 + "!",
            "A." * 20_000 + "!",
            "Ab" * 50_000 + "!",
            "System." * 20_000 + "Exception" + "x" * 50_000,
            "/" + "a." * 30_000 + "/",
            "at " + "x " * 50_000,
            "1" * 100_000,
        ]
        for text in hostile:
            with self.subTest(sample=text[:16], length=len(text)):
                result = run("extract_facts.py", self.write("hostile.txt", text), timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_names_and_exceptions_still_match_after_bounding(self):
        out = self.extract("UsersRepository CreateObservationCommandHandler A.B.C.DeepNestedException: boom").stdout
        found = facts(out)
        self.assertIn(("name", "UsersRepository"), found)
        self.assertIn(("name", "CreateObservationCommandHandler"), found)
        self.assertIn(("exception", "A.B.C.DeepNestedException"), found)

    def test_nothing_to_find_says_so_on_stderr(self):
        result = self.extract("just words")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("no exception", result.stderr)

    def test_a_missing_file_is_an_error(self):
        self.assertNotEqual(run("extract_facts.py", self.path("nope.txt")).returncode, 0)


class OutFileTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.csv = self.write("many.csv", "_id,@timestamp,service.name,log.level,message,trace.id\n" + "".join(f'{i},"Oct 28, 2026 @ 14:{i // 60:02d}:{i % 60:02d}.000",Api,Error,"row {i}",t{i}\n' for i in range(100)))

    def test_find_prints_40_rows_by_default_and_writes_them_all_to_the_file(self):
        out = self.path("rows", "errors.tsv")
        os.makedirs(os.path.dirname(out))
        result = run("scan_logs.py", "find", self.csv, "--utc-offset", "-6", "--out", out)
        self.assertEqual(len(result.stdout.splitlines()) - 1, 40)
        self.assertIn("60 more row(s) not shown", result.stderr)
        self.assertIn("Haiku", result.stderr)
        with open(out, encoding="utf-8") as handle:
            written = handle.read().splitlines()
        self.assertEqual(len(written) - 1, 100)
        self.assertTrue(written[0].startswith("time(UTC)\t"))

    def test_the_file_is_the_same_whatever_the_cap(self):
        first, second = self.path("a.tsv"), self.path("b.tsv")
        run("scan_logs.py", "find", self.csv, "--utc-offset", "-6", "--out", first)
        run("scan_logs.py", "find", self.csv, "--utc-offset", "-6", "--out", second, "--max-rows", "3")
        with open(first, encoding="utf-8") as a, open(second, encoding="utf-8") as b:
            self.assertEqual(a.read(), b.read())

    def test_a_large_result_is_split_into_files_a_cheap_model_can_read_whole(self):
        body = "".join(f'{i},"Oct 28, 2026 @ 14:{(i // 60) % 60:02d}:{i % 60:02d}.000",Api,Error,"row {i}",t{i}\n' for i in range(700))
        path = self.write("big.csv", "_id,@timestamp,service.name,log.level,message,trace.id\n" + body)
        out = self.path("rows", "all.tsv")
        os.makedirs(os.path.dirname(out))
        result = run("scan_logs.py", "find", path, "--utc-offset", "-6", "--out", out)
        files = [self.path("rows", f"all-{n:02d}.tsv") for n in (1, 2, 3)]
        self.assertTrue(all(os.path.isfile(f) for f in files), result.stderr)
        self.assertFalse(os.path.exists(out), "a split result has no unnumbered file")
        counts = []
        for f in files:
            with open(f, encoding="utf-8") as handle:
                lines = handle.read().splitlines()
            self.assertTrue(lines[0].startswith("time(UTC)\t"), "every file repeats the header")
            counts.append(len(lines) - 1)
        self.assertEqual(counts, [300, 300, 100])

    def test_group_collapses_repeated_messages_into_counted_lines(self):
        body = "".join(f'{i},"Oct 28, 2026 @ 14:00:{i:02d}.000",Api,Warning,"event type X is not registered",t{i}\n' for i in range(30))
        body += '99,"Oct 28, 2026 @ 14:01:00.000",Forms,Error,"boom",tz\n'
        path = self.write("g.csv", "_id,@timestamp,service.name,log.level,message,trace.id\n" + body)
        result = run("scan_logs.py", "find", path, "--utc-offset", "-6", "--group")
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "count\tfirst(UTC)\tlast(UTC)\tservice\tlevel\ttemplate\tsample trace.id")
        self.assertEqual(len(lines) - 1, 2)
        first = lines[1].split("\t")
        self.assertEqual(first[:5], ["30", "2026-10-28 20:00:00.000", "2026-10-28 20:00:29.000", "Api", "Warning"])
        self.assertEqual(lines[2].split("\t")[0], "1")
        self.assertIn("row(s) matched", result.stderr)

    def test_a_small_result_is_not_a_notice(self):
        result = run("scan_logs.py", "find", self.csv, "--utc-offset", "-6", "--grep", "row 7$")
        self.assertNotIn("more row(s)", result.stderr)
        self.assertNotIn("tokens", result.stderr)

    def test_a_big_stdout_says_roughly_how_many_tokens_it_held(self):
        wide = "x" * 2000
        body = "".join(f'{i},"Oct 28, 2026 @ 14:00:{i:02d}.000",Api,Error,"{wide}",t{i}\n' for i in range(30))
        path = self.write("wide.csv", "_id,@timestamp,service.name,log.level,message,trace.id\n" + body)
        result = run("scan_logs.py", "find", path, "--utc-offset", "-6", "--full")
        self.assertRegex(result.stderr, r"# stdout was about [\d,]+ tokens")


class DumpOutTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.path_ = self.path("edgraph.identity-svc-outbox.json")
        fixtures.write_json(fixtures.planted_outbox(), self.path_)

    def test_the_cohort_list_is_capped_and_complete_in_the_file(self):
        out = self.path("cohort.tsv")
        result = run("trace_dump.py", self.path_, "--cohort", fixtures.DEACTIVATED, "--then", fixtures.ADDED, "--key", "userId,id", "--out", out)
        shown = [l for l in result.stdout.splitlines() if l.split("\t")[0] in ("yes", "no")]
        self.assertEqual(len(shown), 40)
        with open(out, encoding="utf-8") as handle:
            self.assertEqual(len(handle.read().splitlines()) - 1, fixtures.USERS)

    def test_the_timeline_is_capped_and_complete_in_the_file(self):
        out = self.path("timeline.tsv")
        result = run("trace_dump.py", self.path_, fixtures.TENANT, "--hops", "0", "--out", out)
        shown = [l for l in result.stdout.splitlines() if l.startswith("2026")]
        self.assertEqual(len(shown), 40)
        with open(out, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        self.assertGreater(len(lines) - 1, 100)
        self.assertIn("Haiku", result.stderr)

    def test_group_gives_one_line_per_event(self):
        result = run("trace_dump.py", self.path_, fixtures.TENANT, "--hops", "0", "--group")
        lines = [l for l in result.stdout.splitlines() if not l.startswith("seeds:")]
        self.assertEqual(lines[0].split("\t")[:6], ["count", "first(UTC)", "last(UTC)", "collection", "kind", "distinct ids"])
        by_kind = {l.split("\t")[4]: l.split("\t") for l in lines[1:]}
        self.assertEqual(by_kind[fixtures.DEACTIVATED][0], str(fixtures.USERS))
        self.assertEqual(by_kind[fixtures.DEACTIVATED][5], str(fixtures.USERS))
        self.assertLess(len(lines), 10)

    def test_pipeline_output_can_go_to_a_file_too(self):
        out = self.path("pipeline.tsv")
        run("trace_dump.py", self.path_, fixtures.TENANT, "--hops", "0", "--pipeline", "--out", out)
        with open(out, encoding="utf-8") as handle:
            self.assertTrue(handle.readline().startswith("first(UTC)\t"))

    def test_the_default_cap_can_be_raised_when_asked(self):
        result = run("trace_dump.py", self.path_, fixtures.TENANT, "--hops", "0", "--max-rows", "200")
        self.assertGreater(len([l for l in result.stdout.splitlines() if l.startswith("2026")]), 100)


class BriefTests(unittest.TestCase):
    """The two Haiku briefs exist, name no tool beyond Read, and forbid diagnosis."""

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def test_each_brief_holds_the_rules_the_skill_relies_on(self):
        for name in ("BRIEF-LOG-TRIAGE.md", "BRIEF-ROW-READER.md", "BRIEF-CODE-TRACE.md"):
            with self.subTest(brief=name):
                with open(os.path.join(self.ROOT, name), encoding="utf-8") as handle:
                    text = handle.read()
                self.assertRegex(text, r"Do not say what caused (anything|the problem)|do not say what caused")
                if name == "BRIEF-ROW-READER.md":
                    self.assertIn("at most 300 rows", text, "the brief says how large a file to expect")
                self.assertRegex(text, r"Do not (open any other file, run any command, or search|run, build or edit anything)")
                self.assertRegex(text, r"(Twenty|Sixty) lines at most")
                self.assertNotIn("{", text.replace('{"status"', ""), "a brief has no placeholders: the caller's two lines carry the inputs")

    def read(self, name):
        with open(os.path.join(self.ROOT, name), encoding="utf-8") as handle:
            text = handle.read()
        return text

    def test_the_script_runner_brief_runs_only_what_it_is_given_and_never_signs_in(self):
        text = self.read("BRIEF-SCRIPT-RUNNER.md")
        self.assertRegex(text, r"Do not say what caused anything")
        self.assertRegex(text, r"Run nothing except the commands given")
        self.assertRegex(text, r"Never run `gh auth`, `az login`")
        self.assertRegex(text, r"Forty lines at most")
        self.assertIn("Exit 2 means the caller's environment does not allow the call", text)
        self.assertNotIn("{", text, "a brief has no placeholders: the caller's commands carry the inputs")

    def test_the_skill_sends_every_environment_script_through_that_brief(self):
        skill = self.read("SKILL.md")
        self.assertIn("BRIEF-SCRIPT-RUNNER.md", skill)
        for script in ("branch_context.py", "config_diff.py", "package_check.py"):
            with self.subTest(script=script):
                self.assertIn(script, skill)
        self.assertIn("unavailable:", skill)

    def test_the_code_trace_brief_asks_for_the_cache_line(self):
        text = self.read("BRIEF-CODE-TRACE.md")
        self.assertIn("cache:", text)
        self.assertIn("Do not say whether a cache caused anything", text)

    def test_the_skill_asks_before_changing_anything(self):
        skill = self.read("SKILL.md")
        self.assertIn("Never change code, configuration, data or a package version without the investigator's yes", skill)

    def test_the_skill_keeps_trying_before_it_stops(self):
        skill = self.read("SKILL.md")
        self.assertIn("### Step 6A", skill)
        self.assertIn("Keep trying until the cause is Confirmed", skill)
        self.assertIn("### Step 8A", skill)

    def test_the_ed_fi_reference_and_the_http_template_are_wired_in(self):
        skill = self.read("SKILL.md")
        for path in ("references/ed-fi.md", "templates/repro-http.py"):
            self.assertIn(path, skill)
            self.assertTrue(os.path.isfile(os.path.join(self.ROOT, *path.split("/"))), path)

    def test_the_code_trace_brief_asks_how_names_are_built(self):
        text = self.read("BRIEF-CODE-TRACE.md")
        self.assertIn("names:", text)
        self.assertIn("default value of any parameter", text)

    def test_the_skill_dispatches_haiku_with_a_one_line_brief(self):
        with open(os.path.join(self.ROOT, "SKILL.md"), encoding="utf-8") as handle:
            skill = handle.read()
        self.assertIn('model: "haiku"', skill)
        self.assertIn("BRIEF-LOG-TRIAGE.md", skill)
        self.assertIn("BRIEF-ROW-READER.md", skill)
        self.assertIn("BRIEF-CODE-TRACE.md", skill)
        self.assertIn('model: "sonnet"', skill)
        self.assertIn("extract_facts.py", skill)


if __name__ == "__main__":
    unittest.main()
