"""trace_dump.py against a planted error, in every dump format and both outbox shapes."""
import os
import struct
import unittest

import fixtures
from support import TempDirCase, run

FORMATS = list(fixtures.WRITERS)


def lines(result) -> list[str]:
    return result.stdout.splitlines()


class PlantedErrorTests(TempDirCase):
    """The same known incident in five formats must give the same answers."""

    def dump(self, fmt: str, shape: str = "identity", reactivate: bool = False) -> str:
        name, writer = fixtures.WRITERS[fmt]
        path = self.path(shape + "-" + str(reactivate), name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        writer(fixtures.planted_outbox(shape, reactivate), path)
        return path

    def test_summary_finds_the_burst(self):
        for fmt in FORMATS:
            for shape in ("identity", "camel"):
                with self.subTest(fmt=fmt, shape=shape):
                    result = run("trace_dump.py", self.dump(fmt, shape), "--summary")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    out = lines(result)
                    self.assertTrue(any(l.startswith("identity-svc-outbox\t") and f"\t{len(fixtures.planted_outbox(shape))}\t" in l for l in out), out[:4])
                    burst = [l for l in out if l.startswith("2026-10-26 21:36\t")]
                    self.assertIn(f"2026-10-26 21:36\t{fixtures.DEACTIVATED}\t{fixtures.USERS}\t{fixtures.USERS}", burst)

    def test_cohort_counts_who_never_came_back(self):
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                result = run("trace_dump.py", self.dump(fmt), "--cohort", fixtures.DEACTIVATED, "--then", fixtures.ADDED, "--key", "userId,id", "--max-rows", "5")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"cohort {fixtures.DEACTIVATED}: {fixtures.USERS} record(s)", result.stdout)
                self.assertIn(f"1 of them have a later {fixtures.ADDED}; {fixtures.USERS - 1} do not", result.stdout)
                first_row = lines(result)[3].split("\t")
                self.assertEqual((first_row[0], first_row[2]), ("yes", fixtures.TARGET_USER.hex), "the re-added user comes first")

    def test_nobody_reactivated(self):
        result = run("trace_dump.py", self.dump("json"), "--cohort", fixtures.DEACTIVATED, "--then", fixtures.ACTIVATED, "--key", "userId,id")
        self.assertIn(f"0 of them have a later {fixtures.ACTIVATED}; {fixtures.USERS} do not", result.stdout)

    def test_negative_control_everyone_reactivated(self):
        result = run("trace_dump.py", self.dump("json", reactivate=True), "--cohort", fixtures.DEACTIVATED, "--then", fixtures.ACTIVATED, "--key", "userId,id")
        self.assertIn(f"{fixtures.USERS} of them have a later {fixtures.ACTIVATED}; 0 do not", result.stdout)

    def test_cohort_without_key_uses_the_aggregate_id(self):
        result = run("trace_dump.py", self.dump("json"), "--cohort", fixtures.DEACTIVATED, "--then", fixtures.REMOVED)
        self.assertIn(f"cohort {fixtures.DEACTIVATED}: {fixtures.USERS} record(s)", result.stdout)

    def test_timeline_of_one_user(self):
        user = str(fixtures.TARGET_USER)
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                result = run("trace_dump.py", self.dump(fmt), user, "--hops", "0")
                self.assertEqual(result.returncode, 0, result.stderr)
                rows = [l.split("\t") for l in lines(result) if l[:4] == "2026"]
                self.assertEqual([r[2] for r in rows], [fixtures.REMOVED, fixtures.DEACTIVATED, fixtures.ADDED, fixtures.UPDATED])
                self.assertEqual(rows[0][0][:19], "2026-10-26 21:36:00")
                self.assertEqual(rows[2][0], "2026-10-29 23:12:18.000")

    def test_a_seed_without_dashes_finds_the_same_rows(self):
        dashed = run("trace_dump.py", self.dump("json"), str(fixtures.TARGET_USER), "--hops", "0").stdout.count("\n2026")
        bare = run("trace_dump.py", self.dump("json"), fixtures.TARGET_USER.hex, "--hops", "0").stdout.count("\n2026")
        self.assertEqual((dashed, bare), (4, 4))

    def test_pipeline_has_one_chain_per_request(self):
        result = run("trace_dump.py", self.dump("bson"), str(fixtures.TARGET_USER), "--hops", "0", "--pipeline")
        chains = [l for l in lines(result) if l[:4] == "2026"]
        self.assertEqual(len(chains), 4)
        self.assertTrue(all("identity:" in l for l in chains))

    def test_an_accented_seed_matches_in_every_format(self):
        for fmt in FORMATS:
            with self.subTest(fmt=fmt):
                result = run("trace_dump.py", self.dump(fmt), "josé", "--hops", "0")
                self.assertIn("1 document(s)", result.stderr)

    def test_a_directory_is_read_whole(self):
        self.dump("bson")
        result = run("trace_dump.py", self.path("identity-False"), "--summary")
        self.assertIn("identity-svc-outbox", result.stdout)

    def test_a_seed_that_matches_nothing(self):
        result = run("trace_dump.py", self.dump("bson"), "no-such-record", "--hops", "0")
        self.assertEqual(result.returncode, 0)
        self.assertIn("0 document(s)", result.stderr)

    def test_no_arguments_is_an_error(self):
        self.assertNotEqual(run("trace_dump.py", self.dump("json")).returncode, 0)


class MalformedBsonTests(TempDirCase):
    """A broken or hostile .bson is reported and skipped. It never hangs and never prints a traceback."""

    nul = bytes([0])

    def document(self, elements: bytes) -> bytes:
        return struct.pack("<i", len(elements) + 5) + elements + self.nul

    def check(self, name: str, data: bytes) -> None:
        path = self.path(name + ".bson")
        with open(path, "wb") as handle:
            handle.write(data)
        for args in (["--summary"], ["ABCDEF", "--hops", "0"]):
            with self.subTest(case=name, args=args[0]):
                result = run("trace_dump.py", path, *args, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                if args == ["--summary"]:
                    self.assertIn("corrupt", result.stderr)

    def test_element_whose_length_points_back_at_itself(self):
        self.check("loop", self.document(b"\x02a" + self.nul + struct.pack("<i", -7)))

    def test_wanted_field_that_loops(self):
        self.check("loop_wanted", self.document(b"\x02eventName" + self.nul + struct.pack("<i", -15)))

    def test_name_without_a_terminator(self):
        self.check("no_nul", self.document(b"\x02abcdefgh"))

    def test_negative_string_length(self):
        self.check("negative", self.document(b"\x02eventName" + self.nul + struct.pack("<i", -4)))

    def test_nested_document_with_a_huge_length(self):
        self.check("huge", self.document(b"\x03headers" + self.nul + struct.pack("<i", 2_000_000_000)))

    def test_truncated_file(self):
        self.check("truncated", self.document(b"\x02eventName" + self.nul + struct.pack("<i", 2) + b"X" + self.nul)[:-6])

    def test_empty_file(self):
        path = self.path("empty.bson")
        open(path, "wb").close()
        result = run("trace_dump.py", path, "--summary")
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
