from __future__ import annotations

import importlib.util
import io
import json
import os
import shlex
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock


MODULE_PATH = Path(__file__).resolve().parents[1] / "paperscript" / "paperscript.py"
SPEC = importlib.util.spec_from_file_location("paperscript_release_channels", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Could not load PaperScript from {MODULE_PATH}")
paperscript = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = paperscript
SPEC.loader.exec_module(paperscript)


def fill_build(version: str, build: int, channel: str) -> dict[str, object]:
    return {
        "id": build,
        "channel": channel,
        "createdAt": "2026-10-05T00:00:00Z",
        "downloads": {
            "server:default": {
                "name": f"paper-{version}-{build}.jar",
                "url": f"https://example.invalid/paper-{version}-{build}.jar",
                "checksums": {"sha256": "a" * 64},
                "size": 123,
            }
        },
    }


class ReleaseChannelRegressionTests(unittest.TestCase):
    """Exercise release selection through the CLI with Fill v3 response fixtures."""

    NOW = 1_791_158_400.0

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(MODULE_PATH.parents[1])
        self.server_dir = Path(self.directory.name).resolve() / "Floris' Server $(test)"
        self.server_dir.mkdir()
        self.runtime_dir = self.server_dir / "paperscript"
        self.runtime_dir.mkdir()
        (self.runtime_dir / "state.json").write_text("{}\n", encoding="utf-8")
        self.current_jar = self.server_dir / "Paper-26.3-142.jar"
        self.current_jar.write_bytes(b"existing server jar must remain unchanged")
        (self.runtime_dir / paperscript.LAST_LAUNCHED_JAR_MARKER).write_text(
            self.current_jar.name + "\n", encoding="utf-8"
        )
        # Deliberately unordered: the newest build must be chosen numerically.
        self.responses = {
            f"{paperscript.API_ROOT}/versions": {
                "versions": [
                    {"version": {"id": "26.2", "group": "26"}},
                    {"version": {"id": "26.3", "group": "26"}},
                ]
            },
            f"{paperscript.API_ROOT}/versions/26.3/builds": [
                fill_build("26.3", 142, "BETA"),
                fill_build("26.3", 86, "ALPHA"),
                fill_build("26.3", 152, "BETA"),
                fill_build("26.3", 133, "ALPHA"),
                fill_build("26.3", 149, "BETA"),
                fill_build("26.3", 134, "BETA"),
                fill_build("26.3", 143, "BETA"),
            ],
            f"{paperscript.API_ROOT}/versions/26.2/builds": [
                fill_build("26.2", 128, "STABLE"),
                fill_build("26.2", 129, "STABLE"),
            ],
        }
        self.requested_urls: list[str] = []
        self.write_config("BETA")

    def write_config(self, update_channel: str | None, *, default_channel: str | None = None) -> None:
        config = {
            "auto_detect_server_by_port": False,
            "fallback_process_detection": False,
            "command_hint_mode": "always",
            "release_link_mode": "never",
            "http_retries": 0,
        }
        if update_channel is not None:
            config["check_latest_channel_only"] = update_channel
        if default_channel is not None:
            config["default_channel"] = default_channel
        (self.runtime_dir / "config.json").write_text(json.dumps(config), encoding="utf-8")

    def request_json(self, url: str) -> object:
        self.requested_urls.append(url)
        self.assertIn(url, self.responses, f"Unexpected API endpoint: {url}")
        return self.responses[url]

    def promote_26_3_to_stable(self) -> None:
        self.responses[f"{paperscript.API_ROOT}/versions/26.3/builds"].extend([
            fill_build("26.3", 175, "STABLE"),
            fill_build("26.3", 174, "BETA"),
        ])

    def add_26_4_previews(self) -> None:
        versions = f"{paperscript.API_ROOT}/versions"
        self.responses[versions]["versions"].extend([
            {"version": {"id": "26.4-rc-1"}},
            {"version": {"id": "26.4"}},
            {"version": {"id": "26.4-rc-2"}},
            {"version": {
                "id": "26.4.1",
                "support": {"status": "SUPPORTED"},
                "java": {"version": {"minimum": 25}},
            }},
        ])
        self.responses[f"{versions}/26.3/builds"].append(fill_build("26.3", 278, "STABLE"))
        for version, build in [("26.4-rc-1", 45), ("26.4-rc-2", 49), ("26.4", 71)]:
            self.responses[f"{versions}/{version}/builds"] = [fill_build(version, build, "ALPHA")]
        self.responses[f"{versions}/26.4.1/builds"] = [
            fill_build("26.4.1", 88, "BETA"),
            fill_build("26.4.1", 91, "BETA"),
            fill_build("26.4.1", 87, "ALPHA"),
        ]

    def run_cli(self, *command: str, expected_exit: int = 0, explicit_server: bool = True, color: bool = False) -> str:
        stdout, stderr = io.StringIO(), io.StringIO()
        stdout.isatty = lambda: color
        original_jars = {path: path.read_bytes() for path in self.server_dir.glob("*.jar")}
        target = ["--server-dir", str(self.server_dir)] if explicit_server else []
        argv = ["paperscript.py", *target, "--color" if color else "--no-color", "--dry-run", *command]
        guards = [
            mock.patch.object(sys, "argv", argv),
            mock.patch.object(paperscript.time, "time", return_value=self.NOW),
            mock.patch.object(paperscript.PaperAPI, "_request_json", side_effect=self.request_json),
            mock.patch.object(paperscript, "urlopen", side_effect=AssertionError("No real network allowed")),
            mock.patch.object(paperscript.PaperAPI, "download_file", side_effect=AssertionError("No downloads allowed")),
            mock.patch.object(paperscript, "run_command", return_value=paperscript.subprocess.CompletedProcess([], 1, "", "")),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ]
        with ExitStack() as stack:
            for guard in guards:
                stack.enter_context(guard)
            exit_code = paperscript.main()
        self.assertEqual(exit_code, expected_exit, stderr.getvalue())
        if expected_exit == 0:
            self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(
            {path: path.read_bytes() for path in self.server_dir.glob("*.jar")},
            original_jars,
        )
        return stderr.getvalue() if expected_exit else stdout.getvalue()

    def assert_exact_command(self, output: str, version: str, build: int) -> None:
        prefix = "Exact manual command: "
        commands = [shlex.split(line[len(prefix):]) for line in output.splitlines() if line.startswith(prefix)]
        self.assertEqual(commands, [[
            "./paperscript.sh", "--server-dir", str(self.server_dir),
            "download", "--version", version, "--build", str(build),
        ]])

    def test_update_preview_has_distinct_colors_for_preview_and_destructive_actions(self) -> None:
        for build in (140, 141):
            (self.server_dir / f"Paper-26.3-{build}.jar").write_bytes(b"old")
        (self.runtime_dir / "config.json").write_text(json.dumps({
            "check_latest_channel_only": "BETA", "keep_archived_jars": 1,
        }), encoding="utf-8")
        output = self.run_cli("update", color=True)
        self.assertIn("\x1b[38;2;255;210;143mThe launcher-marked server family", output)
        self.assertIn("\x1b[38;2;205;180;255mDry run:\x1b[0m would download", output)
        self.assertIn("\x1b[38;2;255;210;143mDry run:\x1b[0m would permanently prune", output)
        self.assertEqual(paperscript.plain_console_text(output), self.run_cli("update"))
        self.assertNotIn("\x1b", (self.runtime_dir / "logs.log").read_text())

    def test_full_status_colors_update_outcomes_and_each_suggested_command(self) -> None:
        output = self.run_cli("status", "--full", color=True)
        self.assertIn("\x1b[38;2;255;210;143mnewer beta build", output)
        for line in output.splitlines():
            if "./paperscript.sh" in line:
                self.assertIn("\x1b[38;2;205;180;255m./paperscript.sh", line)
        (self.server_dir / "Paper-26.3-152.jar").write_bytes(b"fixture")
        output = self.run_cli("status", "--full", color=True)
        self.assertIn("\x1b[38;2;167;230;188mlatest beta build", output)

    def test_status_and_update_hints_keep_the_selected_server(self) -> None:
        backups = self.runtime_dir / "backups"
        backups.mkdir()
        (backups / "legacy.jar").write_bytes(b"backup")
        status = self.run_cli("status")
        self.write_config(None)
        update = self.run_cli("update")
        prefix = f"./paperscript.sh --server-dir {shlex.quote(str(self.server_dir))}"
        for action in (
            "update --dry-run", "update", "--force update", "verify --next",
            "experimental --download", "cleanup --backups", "cleanup --metadata-cache",
        ):
            self.assertIn(f"{prefix} {action}", status)
        self.assertIn(f"{prefix} --no-metadata-cache inspect 26.3", update)
        self.assertNotIn("./paperscript.sh ", (status + update).replace(prefix, ""))

    def test_summary_starts_with_local_launch_plan_and_one_relevant_command(self) -> None:
        self.add_26_4_previews()
        (self.server_dir / "Paper-26.3-278.jar").write_bytes(b"staged")
        (self.server_dir / "Paper-26.4.1-91.jar").write_bytes(b"separate preview")
        (self.runtime_dir / "config.json").write_text(json.dumps({
            "server_name": "Survival", "auto_detect_server_by_port": False,
            "fallback_process_detection": False,
        }), encoding="utf-8")
        output = self.run_cli("status")
        self.assertIn("Survival", output)
        self.assertRegex(output, r"Last launched\s*:\s*Paper-26\.3-142.jar")
        self.assertRegex(output, r"Next launch\s*:\s*Paper-26\.3-278.jar")
        self.assertIn("next manual start", output)
        self.assertLess(output.index("Last launched"), output.index("Latest stable release"))
        self.assertIn("verify --next", output)
        self.assertEqual(output.count("./paperscript.sh"), 1)
        self.assertNotIn("Legacy backups", output)
        self.assertNotIn("experimental --download", output)

    def test_offline_status_never_contacts_paper_or_changes_the_runtime(self) -> None:
        before = {p: p.read_bytes() for p in self.runtime_dir.iterdir()}
        with mock.patch.object(self, "request_json", side_effect=AssertionError("Unwanted HTTP")):
            output = self.run_cli("status", "--offline")
        self.assertIn("offline", output.lower())
        self.assertIn(self.current_jar.name, output)
        self.assertRegex(output, r"Update status\s*:\s*unknown")
        self.assertNotIn("experimental --download", output)
        self.assertNotIn("verify --next", output)
        self.assertEqual({p: p.read_bytes() for p in self.runtime_dir.iterdir()}, before)

    def test_summary_checks_the_recorded_jar_even_with_an_unrelated_newer_preview(self) -> None:
        self.promote_26_3_to_stable()
        (self.runtime_dir / "config.json").write_text("{}", encoding="utf-8")
        (self.server_dir / "Paper-26.4-12.jar").write_bytes(b"preview")
        staged = self.server_dir / "Paper-26.3-175.jar"
        staged.write_bytes(b"current")
        (self.runtime_dir / "state.json").write_text(json.dumps({
            "staged_jar": staged.name, "staged_version": "26.3", "staged_build": 175,
            "staged_sha256": paperscript.sha256_file(staged),
        }), encoding="utf-8")
        output = self.run_cli("status", "--offline")
        self.assertRegex(output, r"Recorded SHA-256\s*:\s*match .*Paper-26\.3-175.jar")
        staged.write_bytes(b"changed")
        output = self.run_cli("status")
        self.assertRegex(output, r"Recorded SHA-256\s*:\s*MISMATCH .*Paper-26\.3-175.jar")
        self.assertIn("doctor", output)
        self.assertNotIn("already staged", output)
        self.assertNotIn("ready for", output)

    def test_each_view_respects_configuration_and_fetches_each_endpoint_at_most_once(self) -> None:
        (self.runtime_dir / "config.json").write_text(json.dumps({
            "default_status_view": "full", "auto_detect_server_by_port": False, "fallback_process_detection": False,
        }), encoding="utf-8")
        for flags, view in [((), "full"), (("--summary",), "summary"), (("--compact",), "compact")]:
            with self.subTest(view=view):
                self.requested_urls.clear()
                output = self.run_cli("status", "--no-metadata-cache", *flags)
                self.assertEqual(len(self.requested_urls), len(set(self.requested_urls)))
                self.assertEqual("Server directory" in output, view == "full")
                self.assertEqual("Latest preview release" in output, view != "compact")
                self.assertIn("Next launch", output)
                if view == "compact":
                    self.assertLessEqual(len(output.splitlines()), 8)
                    self.assertEqual(self.requested_urls, [f"{paperscript.API_ROOT}/versions/26.3/builds"])
                    self.assertIn("no stable build was found for 26.3", output)

    def test_normal_status_distinguishes_live_and_cached_release_data(self) -> None:
        first = self.run_cli("status", "--summary")
        self.assertRegex(first, r"Release data\s*:\s*live")
        self.requested_urls.clear()
        second = self.run_cli("status", "--summary")
        self.assertRegex(second, r"Release data\s*:\s*.*cache.*0s old")
        self.assertEqual(self.requested_urls, [])
        cached = self.run_cli("status", "--offline")
        self.assertIn("Last known BETA", cached)
        self.assertIn("unknown until", cached)

    def test_outage_keeps_cached_build_and_never_suggests_clearing_it(self) -> None:
        self.run_cli("status")
        (self.runtime_dir / "cache" / "versions.json").unlink()
        with mock.patch.object(self, "request_json", side_effect=paperscript.PaperScriptError("down")):
            output = self.run_cli("status", "--full")
        self.assertIn("Last known BETA", output)
        self.assertIn("unknown until", output)
        self.assertNotIn("cleanup --metadata-cache", output)
        self.assertNotIn("already staged", output)

    def test_corrupt_fresh_cache_is_retried_online(self) -> None:
        self.run_cli("status")
        self.requested_urls.clear()
        for label in ("versions", "builds-26.3"):
            (self.runtime_dir / "cache" / f"{label}.json").write_text(json.dumps({
                "cached_at_epoch": self.NOW - 1, "data": {"versions": [None], "builds": [None]},
            }), encoding="utf-8")
        output = self.run_cli("status")
        self.assertIn("Latest beta release", output)
        self.assertIn("26.3 build #152", output)
        self.assertEqual(self.requested_urls, [
            f"{paperscript.API_ROOT}/versions", f"{paperscript.API_ROOT}/versions/26.3/builds",
        ])

    def test_offline_summary_flags_changed_launcher_without_suggesting_update_or_verify(self) -> None:
        (self.server_dir / "1MB-minecraft.sh").write_text('_minecraftVersion="26.2"\n', encoding="utf-8")
        output = self.run_cli("status", "--offline")
        self.assertIn("now 26.2", output)
        self.assertIn("doctor --offline", output)
        self.assertNotIn("verify --next", output)
        self.assertNotIn("update --dry-run", output)

    def test_process_line_displays_pid_without_exposing_java_arguments(self) -> None:
        with mock.patch.object(paperscript.PaperScriptApp, "detect_running_server_processes",
                               return_value=[(1234, "java -Dsecret=private")]):
            output = self.run_cli("status", "--full")
        self.assertIn("PID 1234", output)
        self.assertNotIn("-Dsecret", output)
        self.assertNotIn("-Dsecret", (self.runtime_dir / "logs.log").read_text(encoding="utf-8"))

    def test_offline_flag_cannot_be_used_to_bypass_live_build_checks(self) -> None:
        for command in [[], ["verify"], ["update"], ["download", "--version", "26.3"]]:
            with self.subTest(command=command), mock.patch.object(
                sys, "argv", ["paperscript.py", "--offline", *command]
            ), mock.patch.object(paperscript, "PaperScriptApp") as app, redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    paperscript.main()
                self.assertEqual(error.exception.code, 2)
                app.assert_not_called()

    def test_expired_cache_is_labelled_and_only_used_for_status(self) -> None:
        cache = self.runtime_dir / "cache"
        cache.mkdir(mode=0o700)
        path = cache / "builds-26.3.json"
        path.write_text(json.dumps({
            "cached_at_epoch": self.NOW - 7200,
            "data": self.responses[f"{paperscript.API_ROOT}/versions/26.3/builds"],
        }), encoding="utf-8")
        path.chmod(0o600)
        with mock.patch.object(self, "request_json", side_effect=paperscript.PaperScriptError("simulated outage")):
            for command in [("--offline", "status"), ("status", "--compact")]:
                with self.subTest(command=command):
                    output = self.run_cli(*command)
                    self.assertRegex(output, r"Last known BETA\s*:\s*26\.3 build #152 .*stale.*2h")
                    self.assertRegex(output, r"Update status\s*:\s*unknown")
                    self.assertNotIn("already staged", output)
            uncached = self.run_cli("status", "--offline", "--no-metadata-cache")
            self.assertNotIn("#152", uncached)
            for command in [("update",), ("download", "--version", "26.3"), ("verify", "--next")]:
                error = self.run_cli(*command, expected_exit=1)
                self.assertIn("simulated outage", error)

    def test_bad_cache_or_malformed_api_never_hides_local_status(self) -> None:
        cache = self.runtime_dir / "cache"
        cache.mkdir(mode=0o700)
        path = cache / "builds-26.3.json"
        for builds in ([{"downloads": None}], [{"id": "bad", "downloads": {"server:default": {"url": "invalid"}}}]):
            with self.subTest(builds=builds):
                path.write_text(json.dumps({"cached_at_epoch": self.NOW - 900, "data": builds}), encoding="utf-8")
                output = self.run_cli("status", "--offline")
                self.assertIn(self.current_jar.name, output)
                self.assertNotIn("Last known", output)
        self.responses[f"{paperscript.API_ROOT}/versions"] = {"versions": [None]}
        output = self.run_cli("status")
        self.assertIn(self.current_jar.name, output)
        self.assertIn("PaperMC unavailable", output)

    def test_real_transport_timeout_leaves_local_report_available(self) -> None:
        stdout = io.StringIO()
        argv = ["paperscript.py", "status", "--compact", "--server-dir", str(self.server_dir)]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(
            paperscript, "urlopen", side_effect=TimeoutError("timed out")
        ) as request, mock.patch.object(paperscript, "run_command"), redirect_stdout(stdout):
            self.assertEqual(paperscript.main(), 0)
        request.assert_called_once()
        self.assertIn("PaperMC unavailable", stdout.getvalue())
        self.assertIn(self.current_jar.name, stdout.getvalue())

    def test_hints_outside_checkout_use_its_launcher(self) -> None:
        os.chdir(self.server_dir)
        output = self.run_cli("stable", explicit_server=False)
        command = output.split("Exact manual command: ", 1)[1].splitlines()[0]
        self.assertEqual(shlex.split(command), [
            str(MODULE_PATH.parents[1] / "paperscript.sh"), "download", "--version", "26.2", "--build", "129",
        ])

    def test_missing_build_and_version_errors_keep_the_selected_server(self) -> None:
        prefix = f"./paperscript.sh --server-dir {shlex.quote(str(self.server_dir))}"
        missing_build = self.run_cli("download", "--version", "26.2", "--build", "999", expected_exit=1)
        self.assertIn(f"{prefix} inspect 26.2", missing_build)
        with mock.patch.object(self, "request_json", side_effect=paperscript.PaperScriptError("VERSION_NOT_FOUND")):
            missing_version = self.run_cli("inspect", "26.99", expected_exit=1)
        self.assertIn(f"{prefix} list-versions --channels", missing_version)
        self.assertIn(f"{prefix} experimental", missing_version)

    def test_list_versions_orders_and_groups_patch_release_and_hyphenated_candidates(self) -> None:
        self.add_26_4_previews()

        output = self.run_cli("list-versions", "--limit", "4")

        entries = [line.strip() for line in output.splitlines() if line.startswith("  - ")]
        self.assertEqual(entries, [
            "- 26.4.1 (group 26.4; support SUPPORTED; java 25+)",
            "- 26.4 (group 26.4)",
            "- 26.4-rc-2 (group 26.4)",
            "- 26.4-rc-1 (group 26.4)",
        ])

    def test_patch_preview_is_available_without_moving_stable_updates(self) -> None:
        self.add_26_4_previews()
        self.write_config(None)

        self.assertIn("would atomically publish Paper-26.3-278.jar", self.run_cli("update"))
        preview = self.run_cli("experimental", "--download")
        self.assertIn("26.4.1 build #91 (BETA", preview)
        self.assert_exact_command(preview, "26.4.1", 91)
        self.assertIn("would atomically publish Paper-26.4.1-91.jar", preview)
        explicit = self.run_cli("download", "--version", "26.4.1", "--channel", "BETA")
        self.assertIn("would atomically publish Paper-26.4.1-91.jar", explicit)

    def test_patch_launcher_requires_opt_in_to_beta_updates(self) -> None:
        self.add_26_4_previews()
        patch_jar = self.server_dir / "Paper-26.4.1-88.jar"
        patch_jar.write_bytes(b"existing beta")
        (self.runtime_dir / paperscript.LAST_LAUNCHED_JAR_MARKER).write_text(
            patch_jar.name + "\n", encoding="utf-8"
        )

        self.write_config(None)
        output = self.run_cli("update")
        self.assertIn("No STABLE build was found", output)
        self.assertNotIn("would atomically publish", output)

        self.write_config("BETA")
        self.assertIn("would atomically publish Paper-26.4.1-91.jar", self.run_cli("update"))

    def test_default_command_beta_update_bypasses_valid_build_142_cache(self) -> None:
        cache_dir = self.runtime_dir / "cache"
        cache_dir.mkdir(mode=0o700)
        cache_path = cache_dir / "builds-26.3.json"
        cache_path.write_text(
            json.dumps({
                "cached_at": "2026-10-05T00:00:00Z",
                "cached_at_epoch": self.NOW - 1,
                "data": [fill_build("26.3", 142, "BETA")],
            }),
            encoding="utf-8",
        )
        cache_path.chmod(0o600)

        output = self.run_cli()

        self.assertIn("would atomically publish Paper-26.3-152.jar", output)
        self.assertIn(f"{paperscript.API_ROOT}/versions/26.3/builds", self.requested_urls)

    def test_default_stable_channel_refuses_beta_only_launcher_family(self) -> None:
        self.write_config(None)

        output = self.run_cli()

        self.assertIn("No STABLE build was found", output)
        self.assertIn("26.3", output)
        self.assertNotIn("would atomically publish", output)

    def test_default_stable_update_follows_promotion_despite_cached_beta_metadata(self) -> None:
        self.write_config(None)
        cache_dir = self.runtime_dir / "cache"
        cache_dir.mkdir(mode=0o700)
        cache_path = cache_dir / "builds-26.3.json"
        cache_path.write_text(
            json.dumps({
                "cached_at_epoch": self.NOW - 1,
                "data": self.responses[f"{paperscript.API_ROOT}/versions/26.3/builds"],
            }),
            encoding="utf-8",
        )
        cache_path.chmod(0o600)
        self.promote_26_3_to_stable()

        output = self.run_cli()

        self.assertIn("Update channel: STABLE", output)
        self.assertIn("would atomically publish Paper-26.3-175.jar", output)
        self.assertNotIn("would atomically publish Paper-26.3-174.jar", output)
        self.assertIn(f"{paperscript.API_ROOT}/versions/26.3/builds", self.requested_urls)

    def test_default_fresh_install_and_download_follow_promoted_stable_release(self) -> None:
        self.write_config(None)
        self.promote_26_3_to_stable()
        self.current_jar.unlink()
        (self.runtime_dir / paperscript.LAST_LAUNCHED_JAR_MARKER).unlink()

        update_output = self.run_cli()
        download_output = self.run_cli("download", "--version", "26.3")
        stable_output = self.run_cli("stable")

        self.assertIn("No managed Paper jar detected. Latest stable is version 26.3 build #175", update_output)
        for output in (update_output, download_output):
            self.assertIn("would atomically publish Paper-26.3-175.jar", output)
            self.assertNotIn("would atomically publish Paper-26.3-174.jar", output)
        self.assertIn("Latest stable release overall: 26.3 build #175", stable_output)

    def test_default_beta_update_without_managed_jar_uses_configured_channel(self) -> None:
        self.current_jar.unlink()
        (self.runtime_dir / paperscript.LAST_LAUNCHED_JAR_MARKER).unlink()

        output = self.run_cli()

        self.assertIn("No managed Paper jar detected. Latest beta is version 26.3 build #152", output)
        self.assertIn("would atomically publish Paper-26.3-152.jar", output)
        self.assertNotIn("would atomically publish Paper-26.2-129.jar", output)

    def test_default_download_channel_beta_does_not_opt_update_into_beta(self) -> None:
        self.write_config(None, default_channel="BETA")

        update_output = self.run_cli()
        download_output = self.run_cli("download", "--version", "26.3")

        self.assertIn("No STABLE build was found", update_output)
        self.assertNotIn("would atomically publish", update_output)
        self.assertIn("would atomically publish Paper-26.3-152.jar", download_output)

    def test_experimental_with_beta_update_config_finds_preview_newer_than_actual_stable(self) -> None:
        output = self.run_cli("experimental")

        self.assertIn("26.3 build #152 (BETA", output)
        self.assert_exact_command(output, "26.3", 152)
        self.assertNotIn("No preview release newer", output)
        self.assertIn(f"{paperscript.API_ROOT}/versions/26.2/builds", self.requested_urls)

    def test_experimental_download_with_beta_update_config_revalidates_actual_preview(self) -> None:
        output = self.run_cli("experimental", "--download")

        self.assertIn("would atomically publish Paper-26.3-152.jar", output)
        self.assertNotIn("No preview release newer", output)

    def test_stable_with_beta_update_config_returns_actual_stable_release(self) -> None:
        output = self.run_cli("stable")

        self.assertIn("Latest stable release overall: 26.2 build #129", output)
        self.assert_exact_command(output, "26.2", 129)
        self.assertNotIn("Latest stable release overall: 26.3", output)

    def test_stable_download_with_beta_update_config_revalidates_stable_channel(self) -> None:
        output = self.run_cli("stable", "--download")

        self.assertIn("would atomically publish Paper-26.2-129.jar", output)
        self.assertNotIn("would atomically publish Paper-26.3-152.jar", output)

    def test_beta_update_describes_the_selected_channel_accurately(self) -> None:
        output = self.run_cli("update")

        self.assertIn("would atomically publish Paper-26.3-152.jar", output)
        self.assertRegex(output.lower(), r"latest beta build[^\n]*#152")
        self.assertNotRegex(output.lower(), r"latest stable build[^\n]*#152")

    def test_status_with_beta_update_config_keeps_actual_stable_and_preview_distinct(self) -> None:
        output = self.run_cli("status")

        release = f"{paperscript.APP_RELEASE} ({paperscript.APP_RELEASE_DATE})"
        self.assertIn(release, output)
        self.assertRegex(output, r"Latest stable release\s*:\s*26\.2 build #129")
        self.assertRegex(output, r"Latest preview release\s*:\s*26\.3 build #152 \(BETA\)")
        self.assertRegex(output, r"Latest beta release\s*:\s*26\.3 build #152")
        self.assertNotIn("newer stable build available for launcher family 26.3", output)

    def test_beta_update_config_does_not_make_older_beta_a_preview_after_stable_catches_up(self) -> None:
        self.promote_26_3_to_stable()

        experimental_output = self.run_cli("experimental", "--download")
        status_output = self.run_cli("status")

        self.assertIn("No preview release newer than the current stable release was found", experimental_output)
        self.assertIn("Stable is 26.3 build #175", experimental_output)
        self.assertNotIn("would atomically publish", experimental_output)
        self.assertRegex(status_output, r"Latest stable release\s*:\s*26\.3 build #175")
        self.assertRegex(status_output, r"Latest beta release\s*:\s*26\.3 build #174")
        self.assertRegex(
            status_output,
            r"Latest preview release\s*:\s*none newer than stable \(26\.3 build #175\)",
        )


if __name__ == "__main__":
    unittest.main()
