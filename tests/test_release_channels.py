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

    def run_cli(self, *command: str, expected_exit: int = 0, explicit_server: bool = True) -> str:
        stdout, stderr = io.StringIO(), io.StringIO()
        original_jars = {path: path.read_bytes() for path in self.server_dir.glob("*.jar")}
        target = ["--server-dir", str(self.server_dir)] if explicit_server else []
        argv = ["paperscript.py", *target, "--no-color", "--dry-run", *command]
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
