"""config_diff.py, package_check.py, branch_context.py and ghcli.py. No test touches the network.

The fixture mirrors a real crash loop in shape only: a service whose Helm values give a Kafka topic list that its
appsettings do not match. It holds no real names, ids or secrets.
"""
import os
import subprocess
import sys
import unittest
import unittest.mock as mock

from support import SCRIPTS, TempDirCase, run

import branch_context
import config_diff
import ghcli
import package_check

APPSETTINGS = """{
  // the defaults a developer runs with
  "Kafka": {
    "ConsumerSettings": {
      "Topics": ["orders-svc", "billing-svc", "tenant-svc"], // three topics the code maps
      "GroupId": "demo-svc"
    }
  },
  "Elasticsearch": { "ApiKey": "", "Url": "https://example.test/*not a comment*/" },
  "Email": { "Uri": "http://localhost:5305" },
  "Db": { "Password": "hunter2", "Name": "demo" },
}
"""

VALUES = """image:
  tag: "demo-1"
volumes:
  - name: certs
    secret: {}
env:
  - name: Kafka__ConsumerSettings__Topics__0
    value: "orders-svc"
  - name: Kafka__ConsumerSettings__Topics__1
    value: "billing-svc"
  - name: Kafka__ConsumerSettings__Topics__2
    value: "tenant-svc"
  - name: Kafka__ConsumerSettings__Topics__3
    value: "notification-svc"
  - name: Db__Password
    valueFrom:
      secretKeyRef:
        name: demo
        key: password
  - name: Db__Name
    value: "demo-dev" # the dev copy
  - name: Feature__NewFlow
    value: true
  - name: Links__Tenant
    value: http://tenant.cluster.local
pullSecrets:
  - name: registry
"""


class ConfigDiffTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.write("code/src/appsettings.json", APPSETTINGS)
        self.write("ops/environments/development/_base/demo-api/values.yaml", VALUES)

    def diff(self, *extra):
        return run(
            "config_diff.py", "--code", self.path("code"), "--appsettings", "src/appsettings.json",
            "--devops", self.path("ops"), "--env", "development", "--service", "demo-api", *extra,
        )

    def test_the_helm_topic_list_that_outgrew_the_code_is_shown_with_both_sides(self):
        result = self.diff()
        self.assertEqual(result.returncode, 0, result.stderr)
        row = next(line for line in result.stdout.splitlines() if line.startswith("list\t"))
        self.assertIn("Kafka__ConsumerSettings__Topics", row)
        self.assertIn("appsettings=['orders-svc', 'billing-svc', 'tenant-svc']", row)
        self.assertIn("'notification-svc'", row.split("helm=")[1])

    def test_a_shorter_helm_list_leaves_the_tail_of_the_appsettings_list_in_the_merge(self):
        app = {"T__0": "a", "T__1": "b", "T__2": "c"}
        lists, *_ = config_diff.compare(app, {"T__0": "x"})
        self.assertIn("merged=['x', 'b', 'c']", lists[0])

    def test_empty_and_localhost_defaults_that_helm_never_sets_are_unset(self):
        out = self.diff().stdout
        self.assertIn("unset\tElasticsearch__ApiKey\t(empty)", out)
        self.assertIn("unset\tEmail__Uri\thttp://localhost:5305", out)

    def test_a_comment_marker_inside_a_string_survives(self):
        self.assertEqual(config_diff.parse_appsettings(APPSETTINGS)["Elasticsearch__Url"], "https://example.test/*not a comment*/")

    def test_secrets_are_never_printed(self):
        out = self.diff("--show-overrides").stdout
        self.assertNotIn("hunter2", out)
        self.assertIn("Db__Password\tappsettings=<hidden>\thelm=<from secret>", out)

    def test_only_the_env_block_is_read(self):
        out = self.diff().stdout
        self.assertNotIn("certs", out)
        self.assertNotIn("registry", out)

    def test_overrides_are_counted_and_listed_on_request(self):
        default = self.diff().stdout
        self.assertIn("2 override (not listed)", default)
        self.assertNotIn("override\t", default)
        self.assertIn("override\tDb__Name\tappsettings=demo\thelm=demo-dev", self.diff("--show-overrides").stdout)

    def test_helm_only_keys_are_named_with_their_values(self):
        out = self.diff().stdout
        self.assertIn("helm-only\tFeature__NewFlow\ttrue", out)
        self.assertIn("helm-only\tLinks__Tenant\thttp://tenant.cluster.local", out)

    def test_keys_that_name_a_key_a_salt_or_a_signing_secret_are_hidden_even_as_literals(self):
        for key in ("Jwt__SigningKey", "Crypto__Salt", "Storage__AccessKey", "Vendor__ApiKey", "Service__ClientSecret"):
            with self.subTest(key=key):
                self.assertEqual(config_diff.shown(key, "literal-value"), "<hidden>")
        self.assertEqual(config_diff.shown("Links__Tenant", "http://tenant"), "http://tenant")

    def test_a_local_checkout_is_labelled_as_read_as_it_lies(self):
        out = self.diff("--code-ref", "rel/2611.1").stdout
        self.assertIn("local checkout as it lies; rel/2611.1 was NOT read", out)
        self.assertIn("main was NOT read", out)

    def test_a_missing_values_file_is_an_error_not_a_pass(self):
        result = run(
            "config_diff.py", "--code", self.path("code"), "--appsettings", "src/appsettings.json",
            "--devops", self.path("ops"), "--env", "qa", "--service", "demo-api",
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("no values file", result.stderr)

    def test_rows_are_capped_and_the_cap_is_announced(self):
        result = self.diff("--max-rows", "1")
        self.assertEqual(len([line for line in result.stdout.splitlines() if "\t" in line]), 1)
        self.assertIn("more rows hidden", result.stderr)


class PackageCheckTests(unittest.TestCase):
    def test_versions_order_numerically_and_a_release_beats_its_prerelease(self):
        self.assertGreater(package_check.version_key("10.0.0"), package_check.version_key("9.9.9"))
        self.assertGreater(package_check.version_key("10.0.1"), package_check.version_key("10.0.1-rc.5"))
        self.assertGreater(package_check.version_key("1.2"), package_check.version_key("1.1.9"))

    def test_a_floating_version_has_no_key(self):
        self.assertIsNone(package_check.version_key("10.*"))

    def test_the_central_version_is_used_when_the_csproj_names_none(self):
        files = {
            "src/Directory.Packages.props": '<Project><ItemGroup><PackageVersion Include="A.B" Version="2.0.0" /></ItemGroup></Project>',
            "src/Api/Api.csproj": '<Project><ItemGroup><PackageReference Include="A.B" /><PackageReference Include="C.D" Version="1.0.0" /></ItemGroup></Project>',
        }
        self.assertEqual(package_check.references(files), {"A.B": "2.0.0", "C.D": "1.0.0"})

    def test_development_wants_any_newer_version_bumped(self):
        self.assertEqual(package_check.verdict("development", None, "2026-01-01T00:00:00Z"), "bump")

    def test_a_release_after_the_build_may_be_a_hotfix_the_branch_missed(self):
        self.assertEqual(package_check.verdict("qa", "2026-11-03T00:52:40Z", "2026-11-03T23:17:07Z"), "after-build")
        self.assertEqual(package_check.verdict("qa", "2026-11-03T00:52:40Z", "2026-10-08T16:34:09Z"), "before-build")

    def test_a_release_cannot_be_placed_without_the_build_date(self):
        self.assertIn("--deployed-at", package_check.verdict("production", None, "2026-11-03T23:17:07Z"))



class PackageCheckRunTests(TempDirCase):
    """main() with the feed answered by a stub, so the whole path runs with no network."""

    FEED = {
        "orgs/acme/packages?package_type=nuget&per_page=100&page=1": [{"name": "Acme.Core"}, {"name": "Acme.Floating"}, {"name": "Acme.Current"}],
        "orgs/acme/packages/nuget/Acme.Core/versions?per_page=100": [
            {"name": "10.3.0-rc.1", "created_at": "2026-11-04T00:00:00Z"},
            {"name": "10.2.0", "created_at": "2026-11-03T23:00:00Z"},
            {"name": "10.0.0", "created_at": "2026-10-01T00:00:00Z"},
        ],
        "orgs/acme/packages/nuget/Acme.Current/versions?per_page=100": [{"name": "1.0.0", "created_at": "2026-01-01T00:00:00Z"}],
        "orgs/acme/packages/nuget/Acme.Floating/versions?per_page=100": [{"name": "5.0.0", "created_at": "2026-01-01T00:00:00Z"}],
    }

    def run_main(self, *extra):
        self.write(
            "code/src/Api/Api.csproj",
            '<Project><ItemGroup><PackageReference Include="Acme.Core" Version="10.0.0" /><PackageReference Include="Acme.Current" Version="1.0.0" />'
            '<PackageReference Include="Acme.Floating" Version="5.*" /><PackageReference Include="Other.Public" Version="1.0.0" /></ItemGroup></Project>',
        )
        argv = ["package_check.py", "--code", self.path("code"), "--path", "src/Api", "--org", "acme", *extra]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(ghcli, "json_api", side_effect=self.FEED.__getitem__), mock.patch("builtins.print") as printed:
            code = package_check.main()
        return code, [call.args[0] for call in printed.call_args_list]

    def test_qa_names_the_newest_stable_release_and_whether_it_came_after_the_build(self):
        code, lines = self.run_main("--env", "qa", "--deployed-at", "2026-11-03T00:52:40Z")
        self.assertEqual(code, 0)
        self.assertIn("after-build\tAcme.Core\t10.0.0\t10.2.0\t2026-11-03T23:00:00Z", lines)

    def test_a_floating_version_is_named_and_a_current_package_is_silent(self):
        _, lines = self.run_main("--env", "development")
        self.assertIn("floating\tAcme.Floating\t5.*", lines)
        self.assertFalse(any("Acme.Current" in line and "\t" in line for line in lines))
        self.assertIn("summary: 4 packages referenced, 3 on the acme feed, 1 current", lines)

    def test_a_local_checkout_says_the_ref_was_not_read(self):
        _, lines = self.run_main("--env", "qa", "--code-ref", "rel/2611.1")
        note = next(line for line in lines if line.startswith("note:"))
        self.assertIn("rel/2611.1 was NOT read", note)

    def test_a_remote_repository_is_read_from_its_tree_and_needs_no_note(self):
        tree = {"tree": [
            {"path": "src/Api/Api.csproj", "type": "blob"},
            {"path": "src/Directory.Packages.props", "type": "blob"},
            {"path": "other/Skip.csproj", "type": "blob"},
        ]}
        texts = {
            "src/Api/Api.csproj": '<Project><ItemGroup><PackageReference Include="Acme.Core" /></ItemGroup></Project>',
            "src/Directory.Packages.props": '<Project><ItemGroup><PackageVersion Include="Acme.Core" Version="10.0.0" /></ItemGroup></Project>',
        }
        feed = dict(self.FEED, **{"repos/acme/code/git/trees/rel/2611.1?recursive=1": tree})
        argv = ["package_check.py", "--code", "acme/code", "--code-ref", "rel/2611.1", "--path", "src/Api", "--org", "acme", "--env", "qa", "--deployed-at", "2026-11-03T00:52:40Z"]
        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.object(ghcli, "json_api", side_effect=feed.__getitem__),
            mock.patch.object(ghcli, "read_file", side_effect=lambda repo, path, ref: texts[path]),
            mock.patch("builtins.print") as printed,
        ):
            code = package_check.main()
        lines = [call.args[0] for call in printed.call_args_list]
        self.assertEqual(code, 0)
        self.assertIn("after-build\tAcme.Core\t10.0.0\t10.2.0\t2026-11-03T23:00:00Z", lines)
        self.assertFalse(any(line.startswith("note:") for line in lines))

    def test_a_package_the_feed_does_not_hold_is_not_checked(self):
        _, lines = self.run_main("--env", "development")
        self.assertFalse(any("Other.Public" in line for line in lines))

    def test_a_denied_feed_prints_how_to_fix_it_and_exits_2(self):
        with mock.patch.object(ghcli, "json_api", side_effect=ghcli.Unavailable("run `gh auth refresh -s read:packages`")):
            self.write("code/src/Api/Api.csproj", "<Project/>")
            argv = ["package_check.py", "--code", self.path("code"), "--path", "src/Api", "--org", "acme", "--env", "development"]
            with mock.patch.object(sys, "argv", argv), mock.patch("builtins.print") as printed:
                code = package_check.main()
        self.assertEqual(code, 2)
        self.assertIn("read:packages", printed.call_args_list[-1].args[0])


class BranchContextTests(unittest.TestCase):
    def test_the_newest_release_branch_is_chosen_by_number_not_by_text(self):
        refs = [{"ref": f"refs/heads/{name}"} for name in ("rel/2610.1.1", "rel/2611.1", "rel/2610.10", "rel/2611.1.2", "rel/notes")]
        with mock.patch.object(ghcli, "json_api", return_value=refs):
            self.assertEqual(branch_context.newest_release("acme/code"), "rel/2611.1.2")

    def test_a_release_branch_on_the_second_page_is_not_missed(self):
        first = [{"ref": f"refs/heads/rel/2601.{number}"} for number in range(branch_context.PAGE)]
        second = [{"ref": "refs/heads/rel/2611.1"}]
        with mock.patch.object(ghcli, "json_api", side_effect=[first, second]) as called:
            self.assertEqual(branch_context.newest_release("acme/code"), "rel/2611.1")
        self.assertIn("page=2", called.call_args_list[1].args[0])

    def test_the_revision_and_path_are_quoted_in_the_commits_query(self):
        commit = [{"sha": "a" * 40, "commit": {"message": "chore: bump", "committer": {"date": "2026-11-03T00:00:00Z"}}}]
        with mock.patch.object(ghcli, "json_api", return_value=commit) as called:
            branch_context.values_commit("acme/ops", "qa", "demo-api", "feat/x&y#z")
        endpoint = called.call_args.args[0]
        self.assertIn("sha=feat%2Fx%26y%23z", endpoint)
        self.assertIn("path=environments/qa/_base/demo-api/values.yaml", endpoint)

    def test_development_is_the_development_branch_and_needs_no_lookup(self):
        self.assertEqual(branch_context.code_branch("development", None), "development")

    def test_the_argo_revision_is_read_from_the_applicationset(self):
        text = "generators:\n  - git:\n      repoURL: https://example.test/ops.git\n      revision: main\n"
        with mock.patch.object(ghcli, "read_file", return_value=text):
            self.assertEqual(branch_context.argo_revision("acme/ops", "qa"), "main")


class GhcliTests(unittest.TestCase):
    def test_a_missing_gh_names_the_install_and_sign_in_steps(self):
        with mock.patch("shutil.which", return_value=None), self.assertRaises(ghcli.Unavailable) as caught:
            ghcli.gh_path()
        self.assertIn("gh auth login", str(caught.exception))

    def test_a_403_names_the_scope_and_the_account_switch(self):
        error = ghcli.explain("gh: Resource not accessible (HTTP 403)")
        self.assertIsInstance(error, ghcli.Unavailable)
        self.assertIn("gh auth refresh -s read:packages", str(error))
        self.assertIn("gh auth switch", str(error))

    def test_an_expired_token_is_an_environment_problem_with_the_sign_in_fix(self):
        for text in ("gh: Bad credentials (HTTP 401)", '{"message": "Bad credentials"}\ngh: Bad credentials (HTTP 401)'):
            with self.subTest(text=text):
                error = ghcli.explain(text)
                self.assertIsInstance(error, ghcli.Unavailable)
                self.assertIn("gh auth login", str(error))

    def test_a_403_does_not_claim_the_cause_is_only_the_package_scope(self):
        self.assertIn("rate limit", str(ghcli.explain("gh: Forbidden (HTTP 403)")))

    def test_a_404_is_not_an_environment_problem(self):
        self.assertIsInstance(ghcli.explain("gh: Not Found (HTTP 404)"), ghcli.NotFound)

    def test_a_script_with_no_gh_on_the_path_exits_2_with_the_fix(self):
        env = {key: value for key, value in os.environ.items() if key.upper() in ("SYSTEMROOT", "TEMP", "TMP")}
        env["PATH"] = ""
        result = subprocess.run(
            [sys.executable, "-I", "-B", os.path.join(SCRIPTS, "branch_context.py"), "--env", "qa", "--code-repo", "acme/code"],
            capture_output=True, text=True, env=env, timeout=60,
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("unavailable:", result.stdout)
        self.assertIn("gh auth login", result.stdout)


if __name__ == "__main__":
    unittest.main()
