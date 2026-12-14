"""fetch_protos.py, render_repro.py and create_work_items.py. None of these tests touches the network."""
import json
import os
import unittest

from support import TEMPLATES, TempDirCase, run


class FetchProtosTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.root = self.path("repo", "src")
        self.write("repo/src/orders/v1/order.proto", 'syntax = "proto3";\nimport "common/money.proto";\nimport "google/protobuf/timestamp.proto";\nmessage Order {}\n')
        self.write("repo/src/common/money.proto", 'syntax = "proto3";\nmessage Money {}\n')
        self.out = self.path("out")

    def test_follows_imports_and_skips_well_known_types(self):
        result = run("fetch_protos.py", "--out", self.out, "--root", self.root, os.path.join(self.root, "orders", "v1", "order.proto"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.out, "orders", "v1", "order.proto")))
        self.assertTrue(os.path.isfile(os.path.join(self.out, "common", "money.proto")))
        self.assertFalse(os.path.exists(os.path.join(self.out, "google")))

    def test_deduces_the_root_from_the_first_import_that_resolves(self):
        result = run("fetch_protos.py", "--out", self.out, os.path.join(self.root, "orders", "v1", "order.proto"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.out, "common", "money.proto")))

    def test_an_unresolved_import_is_reported_after_writing_the_rest(self):
        self.write("repo/src/orders/v1/lonely.proto", 'import "missing/gone.proto";\n')
        result = run("fetch_protos.py", "--out", self.out, "--root", self.root, os.path.join(self.root, "orders", "v1", "lonely.proto"))
        self.assertEqual(result.returncode, 1)
        self.assertIn('unresolved import "missing/gone.proto"', result.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.out, "orders", "v1", "lonely.proto")))

    def test_an_import_cannot_climb_out_of_the_output_directory(self):
        outside = self.path("outside.proto")
        self.write("outside.proto", 'syntax = "proto3";\n')
        self.write("repo/src/evil.proto", 'import "x\\\\..\\\\..\\\\..\\\\outside.proto";\nimport "../../outside.proto";\n')
        result = run("fetch_protos.py", "--out", self.path("sandbox", "out"), "--root", self.root, os.path.join(self.root, "evil.proto"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.count("unresolved import"), 2)
        self.assertFalse(os.path.exists(self.path("sandbox", "outside.proto")))
        self.assertTrue(os.path.exists(outside))

    def test_a_directory_source_takes_every_proto_in_it(self):
        result = run("fetch_protos.py", "--out", self.out, self.root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.out, "orders", "v1", "order.proto")))

    def test_a_url_that_is_not_github_is_refused(self):
        result = run("fetch_protos.py", "--out", self.out, "https://example.com/a/b/blob/main/x.proto")
        self.assertNotEqual(result.returncode, 0)


class RenderReproTests(TempDirCase):
    def render(self, name: str = "echo", expected: str = "status OK", title: str = "Echo test"):
        protos = self.path("protos")
        self.write("protos/echo.proto", 'syntax = "proto3";\npackage demo.v1;\nservice Echo { rpc Say (Req) returns (Rep); }\nmessage Req {}\nmessage Rep {}\n')
        request = self.write("request.json", json.dumps({"name": "Chloe"}))
        out = self.path("repro", name + ".py")
        return out, run("render_repro.py", "--out", out, "--title", title, "--expected", expected, "--proto-dir", protos, "--proto", "echo.proto", "--service", "demo.v1.Echo", "--method", "Say", "--request-json", request)

    def test_renders_a_script_with_the_pep_723_header(self):
        out, result = self.render()
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(out, encoding="utf-8") as handle:
            source = handle.read()
        self.assertTrue(source.startswith("# /// script\n# requires-python"))
        self.assertIn('"grpcio>=1.60", "grpcio-tools>=1.60"', source)
        self.assertIn('GRPC_SERVICE = "demo.v1.Echo"', source)
        compile(source, out, "exec")

    def test_a_windows_path_in_the_expected_text_still_renders(self):
        out, result = self.render(expected=r"file C:\Users\me\x is missing")
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(out, encoding="utf-8") as handle:
            self.assertIn(r"C:\Users\me\x", handle.read())

    def test_never_overwrites(self):
        out, first = self.render()
        self.assertEqual(first.returncode, 0)
        _, second = self.render()
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("already exists", second.stdout + second.stderr)

    def test_refuses_a_missing_proto(self):
        request = self.write("request.json", "{}")
        result = run("render_repro.py", "--out", self.path("x.py"), "--title", "t", "--expected", "e", "--proto-dir", self.path("none"), "--proto", "echo.proto", "--service", "s.S", "--method", "M", "--request-json", request)
        self.assertNotEqual(result.returncode, 0)

    def test_template_guards_are_present(self):
        with open(os.path.join(TEMPLATES, "repro-grpc.py"), encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn("refusing to run", source)
        self.assertIn("--dry-run", source)
        self.assertIn("--insecure with --token-env", source)


class CreateWorkItemsTests(TempDirCase):
    def spec(self, **overrides) -> str:
        spec = {"kind": "bug", "title": "Forms: user not active", "body": "<p>Log: Contact {contactId} matches no EnrollmentContact</p>", "task": {"title": "Fix it", "body": "<p>Fix for {parentType} {parentId}</p>"}}
        spec.update(overrides)
        return self.write("spec.json", json.dumps(spec))

    def test_a_dry_run_sends_nothing_and_keeps_literal_braces(self):
        result = run("create_work_items.py", self.spec())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("dry run: nothing was sent", result.stdout)
        self.assertIn("Microsoft.VSTS.TCM.ReproSteps", result.stdout)
        self.assertIn("{contactId}", result.stdout)

    def test_user_story_uses_the_description_field(self):
        self.assertIn("System.Description", run("create_work_items.py", self.spec(kind="user-story")).stdout)

    def test_a_guidance_comment_stops_the_run(self):
        result = run("create_work_items.py", self.spec(body="<p><!-- fill me in --></p>"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("guidance", result.stdout + result.stderr)

    def test_rejects_a_missing_task_an_empty_title_and_a_bad_kind(self):
        for overrides in ({"task": None}, {"title": " "}, {"kind": "epic"}):
            with self.subTest(overrides=overrides):
                self.assertNotEqual(run("create_work_items.py", self.spec(**overrides)).returncode, 0)

    def test_a_missing_attachment_stops_the_run(self):
        self.assertNotEqual(run("create_work_items.py", self.spec(attachments=[self.path("nope.py")])).returncode, 0)

    def test_the_token_is_never_sent_to_another_host(self):
        result = run("create_work_items.py", self.spec(), "--org", "http://evil.example")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("https://dev.azure.com/", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
