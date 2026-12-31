"""Exercise the CLI against disposable roots and an in-memory Paper API."""
from __future__ import annotations

import base64
import errno
import hashlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from test_paperscript import ByteResponse, build_info, executable_jar_bytes, fill_build_payload, paperscript


class FixtureCLI(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.runtime = self.root / "paperscript"
        self.runtime.mkdir()
        self.config = self.runtime / "config.json"
        self.configure()
        self.active = self.root / "Paper-26.2-83.jar"
        self.active.write_bytes(executable_jar_bytes(b"active"))
        self.marker = self.runtime / "last-launched-jar.txt"
        self.marker.write_text(self.active.name + "\n", encoding="utf-8")
        self.state = self.runtime / "state.json"
        self.state.write_text(json.dumps({
            "staged_jar": self.active.name,
            "staged_sha256": hashlib.sha256(self.active.read_bytes()).hexdigest(),
        }), encoding="utf-8")
        self.jar = executable_jar_bytes(b"next")
        self.build = build_info()
        self.build.sha256 = hashlib.sha256(self.jar).hexdigest()
        self.build.size = len(self.jar)
        self.target = self.root / self.build.filename
        self.cache = self.runtime / "cache"
        self.versions_url = paperscript.API_ROOT + "/versions"
        self.builds_url = self.versions_url + "/26.2/builds"
        self.versions = {"versions": [{"id": "26.2"}]}
        self.requests = []

    def configure(self, **overrides) -> None:
        config = dict(paperscript.DEFAULT_CONFIG, auto_detect_server_by_port=False,
                      fallback_process_detection=False, http_retries=0)
        config.update(overrides)
        self.config.write_text(json.dumps(config), encoding="utf-8")

    def response(self, request, timeout):
        url = request.full_url
        self.requests.append(url)
        if url == self.build.download_url:
            return ByteResponse(self.jar)
        payload = {self.versions_url: self.versions, self.builds_url: fill_build_payload(self.build)}[url]
        return ByteResponse(json.dumps(payload).encode())

    def cli(self, *args, response=None):
        argv = ["paperscript.sh", "--server-dir", str(self.root), *args]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(sys, "stdin", io.StringIO()), \
                mock.patch.object(sys, "stdout", out), \
                mock.patch.object(sys, "stderr", err), \
                mock.patch.object(paperscript, "urlopen", side_effect=response or self.response), \
                mock.patch.object(paperscript, "run_command", side_effect=AssertionError("unexpected process")):
            code = paperscript.main()
        return code, out.getvalue(), err.getvalue()

    def status(self, code, outcome, *options, **kwargs):
        actual, output, errors = self.cli("status", "--json", *options, **kwargs)
        self.assertEqual((actual, errors), (code, ""), output)
        self.assertEqual(len(output.splitlines()), 1)
        self.assertNotIn("\033", output)
        data = json.loads(output)
        self.assertEqual(set(data), {"schema_version", "outcome", "exit_code", "local", "releases"})
        self.assertEqual((data["schema_version"], data["outcome"], data["exit_code"]), (1, outcome, code))
        return data


class StatusJSONTests(FixtureCLI):
    def test_documented_exit_codes_and_usage_errors(self):
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
        for outcome, code in paperscript.STATUS_EXIT_CODES.items():
            self.assertIn(f"| {code} | `{outcome}` |", readme)
        for args in (("status", "--json", "--full"), ("update", "--json"), ("--json", "status")):
            with self.subTest(args=args), self.assertRaises(SystemExit) as error:
                self.cli(*args)
            self.assertEqual(error.exception.code, 2)
        self.assertEqual(self.requests, [])

    def test_setup_error_and_interruption_have_the_same_envelope(self):
        data = self.status(1, "error", "--server-dir", str(self.root / "missing"))
        self.assertIsNone(data["local"])
        self.assertFalse((self.root / "missing").exists())
        data = self.status(130, "interrupted", response=KeyboardInterrupt())
        self.assertIsNone(data["releases"])

    def test_ids_only_and_no_config_migration_or_logging(self):
        self.config.write_text('{"default_status_view":"compact","contact":"fixture-secret"}', encoding="utf-8")
        before = self.snapshot_files()
        with mock.patch.object(paperscript.PaperScriptApp, "detect_running_server_processes",
                               return_value=[(4321, "java -Dtoken=fixture-secret")]):
            data = self.status(10, "update_available", "--debug-http", "--color", "--no-metadata-cache")
        self.assertEqual(data["local"]["process_ids"], [4321])
        self.assertEqual(data["local"]["checksum"], "match")
        self.assertNotIn("fixture-secret", json.dumps(data))
        self.assertEqual(self.snapshot_files(), before)

    def snapshot_files(self):
        return {p: p.stat().st_mtime_ns for p in self.root.rglob("*")}

    def test_comparison_uses_selected_family_and_distinguishes_pending_launch(self):
        data = self.status(10, "update_available", "--color", "--debug-http", "--quiet")
        local = data["local"]
        self.assertEqual(local["checksum"], "match")
        self.assertIsNone(local["process_ids"])
        self.assertEqual(local["last_launched"], {"name": self.active.name, "version": "26.2", "build": 83})
        self.assertEqual(local["next_launch"], local["last_launched"])
        self.assertFalse(local["pending"])
        self.assertEqual(data["releases"]["source"], "live")
        self.assertEqual(data["releases"]["family"], {"version": "26.2", "build": 84, "channel": "STABLE"})
        self.target.write_bytes(self.jar)
        data = self.status(11, "staged")
        self.assertEqual(data["releases"]["source"], "cache")
        self.assertEqual(data["local"]["next_launch"]["name"], self.target.name)
        self.assertTrue(data["local"]["pending"])
        self.marker.write_text(self.target.name, encoding="utf-8")
        self.status(0, "current")
        self.assertEqual(self.requests, [self.versions_url, self.builds_url])
        self.build.build_id = 83
        self.status(12, "no_op", "--no-metadata-cache")

    def test_no_jar_disabled_upgrades_and_missing_channel(self):
        self.configure(allow_same_version_build_upgrade=False)
        self.status(12, "no_op")
        for path in (self.active, self.marker, self.state):
            path.unlink()
        data = self.status(10, "update_available")
        self.assertIsNone(data["local"]["basis"])
        self.assertIsNone(data["local"]["pending"])
        self.configure(check_latest_channel_only="BETA")
        self.status(12, "no_op")

    def test_new_family_does_not_change_marker_comparison_or_authorize_partial_results(self):
        newer = build_info("26.3", 91)
        (self.root / newer.filename).write_bytes(self.jar)
        self.versions["versions"].append({"id": "26.3"})
        self.build.build_id = 83

        def two_families(request, timeout):
            if request.full_url == self.versions_url + "/26.3/builds":
                return ByteResponse(json.dumps(fill_build_payload(newer)).encode())
            return self.response(request, timeout)

        data = self.status(0, "current", response=two_families)
        self.assertEqual(data["local"]["newest"]["version"], "26.3")
        self.assertEqual(data["local"]["basis"]["version"], "26.2")
        self.assertEqual(data["releases"]["latest"]["version"], "26.3")
        self.assertEqual(data["releases"]["family"]["version"], "26.2")
        (self.cache / "builds-26.2.json").unlink()
        failed = self.status(21, "degraded", response=TimeoutError())
        for field in ("latest", "stable", "family", "preview"):
            self.assertIsNone(failed["releases"][field])

    def test_offline_outage_and_bad_metadata_never_report_current(self):
        self.cache.mkdir()
        leaf = self.cache / "builds-26.2.json"
        leaf.write_text(json.dumps({"cached_at_epoch": 1, "data": fill_build_payload(self.build)}), encoding="utf-8")
        before = self.snapshot_files()
        data = self.status(21, "degraded", "--offline")
        self.assertEqual(data["releases"]["source"], "offline")
        self.assertTrue(data["releases"]["last_known"]["stale"])
        self.assertIsNone(data["releases"]["family"])
        data = self.status(21, "degraded", "--offline", "--no-metadata-cache")
        self.assertIsNone(data["releases"]["last_known"])
        self.assertEqual(self.requests, [])
        self.assertEqual(before, self.snapshot_files())
        for response in (TimeoutError("secret detail"), lambda *a, **k: ByteResponse(b"not-json")):
            data = self.status(21, "degraded", response=response)
            self.assertEqual(data["releases"]["source"], "unavailable")
            self.assertNotIn("secret", json.dumps(data))
            self.assertEqual(data["local"]["checksum"], "match")

    def test_local_problems_take_priority_even_offline(self):
        self.active.write_bytes(b"changed")
        data = self.status(20, "mismatch")
        self.assertEqual(data["local"]["checksum"], "mismatch")
        self.state.write_bytes(b"{")
        self.marker.write_text("../outside.jar", encoding="utf-8")
        data = self.status(20, "mismatch", "--offline")
        self.assertCountEqual(data["local"]["issues"], ["invalid_marker", "invalid_state"])
        self.assertIsNone(data["local"]["next_launch"])
        self.assertEqual(self.state.read_bytes(), b"{")

    def test_ambiguous_or_reconfigured_launcher_has_no_prediction(self):
        (self.root / "Paper-26.2-083.jar").write_bytes(self.jar)
        local = self.status(20, "mismatch", "--offline")["local"]
        self.assertIn("ambiguous_launch", local["issues"])
        self.assertIsNone(local["next_launch"])
        (self.root / "1MB-minecraft.sh").write_text('_minecraftVersion="26.3"\n', encoding="utf-8")
        local = self.status(20, "mismatch", "--offline")["local"]
        self.assertIn("launcher_version", local["issues"])
        self.assertIsNone(local["pending"])

    def test_configuration_errors_are_structured_and_private(self):
        for raw in (b"{", b'{"contact":"secret", "unknown":true}', b'{"backup_dir":"../outside"}',
                    json.dumps({"http_retry_backoff_seconds": 10**400}).encode()):
            self.config.write_bytes(raw)
            data = self.status(22, "invalid_config", "--color")
            self.assertIsNone(data["local"])
            self.assertIsNone(data["releases"])
            self.assertEqual(self.config.read_bytes(), raw)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.cli("status", "--offline")[0], 1)

    def test_text_status_and_cleanup_json_keep_their_contracts(self):
        code, output, errors = self.cli("status", "--offline", "--no-color")
        self.assertEqual((code, errors), (0, ""))
        self.assertIn("unknown until an online check succeeds", output)
        code, output, errors = self.cli("cleanup", "--json", "--dry-run", "--no-color")
        self.assertEqual((code, errors), (0, ""))
        self.assertIn("config.json", output)
        self.assertIn("state.json", output)
        self.assertTrue(self.config.exists() and self.state.exists())


class CorruptCacheTests(FixtureCLI):
    def setUp(self):
        super().setUp()
        self.cache.mkdir(mode=0o700)
        self.leaf = self.cache / "builds-26.2.json"
        self.evidence = self.cache / "corrupt-cache.json"

    def test_bad_bytes_and_invalid_payload_saved_before_replacement(self):
        bad = b"{\xff\x00do-not-print"
        self.leaf.write_bytes(bad)
        malformed = json.dumps({"cached_at_epoch": time.time(), "data": {"versions": [None]}}).encode()
        (self.cache / "versions.json").write_bytes(malformed)
        real_write = paperscript.atomic_write_cache_text

        def observe(fd, name, content, mode=0o600):
            if name == self.leaf.name:
                self.assertEqual(self.leaf.read_bytes(), bad)
                self.assertTrue(self.evidence.is_file())
            real_write(fd, name, content, mode)

        with mock.patch.object(paperscript, "atomic_write_cache_text", side_effect=observe):
            data = self.status(10, "update_available")
        self.assertNotIn("do-not-print", json.dumps(data))
        entries = json.loads(self.evidence.read_bytes())["entries"]
        self.assertEqual([entry["leaf"] for entry in entries], ["versions.json", self.leaf.name])
        self.assertEqual([base64.b64decode(entry["prefix_base64"]) for entry in entries], [malformed, bad])
        self.assertEqual(self.evidence.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.leaf.read_bytes())["data"], fill_build_payload(self.build))

    def test_history_has_count_and_byte_limits_and_expired_data_is_not_corruption(self):
        self.leaf.write_text(json.dumps({"cached_at_epoch": 1, "data": fill_build_payload(self.build)}), encoding="utf-8")
        self.status(10, "update_available")
        self.assertFalse(self.evidence.exists())
        for n in range(6):
            self.leaf.write_bytes(bytes([n]) * 17000)
            self.status(10, "update_available")
        entries = json.loads(self.evidence.read_bytes())["entries"]
        self.assertEqual([base64.b64decode(e["prefix_base64"]) for e in entries],
                         [bytes([n]) * 16384 for n in range(2, 6)])
        self.assertTrue(all(e["size"] == 17000 for e in entries))
        self.assertLess(self.evidence.stat().st_size, 96 * 1024)
        self.assertEqual(len(list(self.cache.iterdir())), 3)

    def test_offline_outage_and_failed_evidence_write_preserve_original(self):
        self.leaf.write_bytes(b"broken")
        self.status(21, "degraded", "--offline")
        self.status(21, "degraded", response=TimeoutError())
        self.assertFalse(self.evidence.exists())
        real_write = paperscript.atomic_write_cache_text

        def fail(fd, name, content, mode=0o600):
            if name == self.evidence.name:
                raise OSError(errno.ENOSPC, "simulated full disk")
            real_write(fd, name, content, mode)

        with mock.patch.object(paperscript, "atomic_write_cache_text", side_effect=fail):
            self.status(10, "update_available")
        self.assertEqual(self.leaf.read_bytes(), b"broken")
        self.assertFalse(self.evidence.exists())

    def test_unsafe_evidence_and_linked_cache_are_never_copied(self):
        self.leaf.write_bytes(b"broken")
        self.evidence.symlink_to(self.state)
        original = self.state.read_bytes()
        self.status(10, "update_available")
        self.assertTrue(self.evidence.is_symlink())
        self.assertEqual(self.leaf.read_bytes(), b"broken")
        self.assertEqual(self.state.read_bytes(), original)
        self.evidence.unlink()
        self.leaf.unlink()
        os.link(self.state, self.leaf)
        self.status(10, "update_available")
        self.assertFalse(self.evidence.exists())
        self.assertEqual(self.state.read_bytes(), original)

    def test_replaced_leaf_is_left_alone_after_evidence_is_saved(self):
        self.leaf.write_bytes(b"broken")
        real_write = paperscript.atomic_write_cache_text

        def replace(fd, name, content, mode=0o600):
            real_write(fd, name, content, mode)
            if name == self.evidence.name:
                other = self.cache / "new-entry"
                other.write_bytes(b"concurrent writer")
                os.replace(other, self.leaf)

        with mock.patch.object(paperscript, "atomic_write_cache_text", side_effect=replace):
            self.status(10, "update_available")
        self.assertEqual(self.leaf.read_bytes(), b"concurrent writer")

    def test_oversize_entry_and_corrupt_history_fail_safely(self):
        self.evidence.write_bytes(b"{")
        self.leaf.write_bytes(b"!" * 20000)
        with mock.patch.object(paperscript, "MAX_CACHE_BYTES", 18000):
            self.status(10, "update_available")
            self.assertEqual(self.leaf.read_bytes(), b"!" * 20000)
            self.assertEqual(self.evidence.read_bytes(), b"{")
            self.evidence.unlink()
            report = self.status(10, "update_available")
        self.assertEqual(report["releases"]["source"], "mixed")
        entry, = json.loads(self.evidence.read_bytes())["entries"]
        self.assertEqual(entry["size"], 20000)
        self.assertEqual(base64.b64decode(entry["prefix_base64"]), b"!" * 16384)

    def test_bypassing_cache_for_artifact_selection_still_preserves_bad_entry(self):
        self.leaf.write_bytes(b"bad")
        code, _, errors = self.cli("download", "--version", "26.2", "--build", "84", "--dry-run")
        self.assertEqual((code, errors), (0, ""))
        entry, = json.loads(self.evidence.read_bytes())["entries"]
        self.assertEqual(base64.b64decode(entry["prefix_base64"]), b"bad")
        self.assertEqual(self.requests, [self.builds_url, self.builds_url])
        self.assertFalse(self.target.exists())


class StagingRecoveryTests(FixtureCLI):
    def setUp(self):
        super().setUp()
        self.archive = self.runtime / "backups" / "jars" / "26.2" / "Paper-26.2-82.jar"
        self.archive.parent.mkdir(parents=True)
        self.archive.write_bytes(executable_jar_bytes(b"archived"))
        self.backup = self.runtime / "backups" / "previous.jar"
        self.backup.write_bytes(b"legacy backup")
        self.protected = {p: self.snapshot(p) for p in (self.active, self.marker, self.backup, self.archive)}
        self.original_state = self.snapshot(self.state)

    @staticmethod
    def snapshot(path):
        return path.stat().st_ino, path.read_bytes()

    def download(self, *options, **kwargs):
        return self.cli("download", "--version", "26.2", "--build", "84", "--yes", *options, **kwargs)

    def assert_protected(self):
        for path, before in self.protected.items():
            self.assertEqual(self.snapshot(path), before, path)
        self.assertEqual(list(self.root.rglob("*.part")), [])
        self.assertEqual(list(self.root.rglob("*.tmp")), [])

    def assert_success(self):
        self.assert_protected()
        self.assertEqual(self.target.read_bytes(), self.jar)
        state = json.loads(self.state.read_bytes())
        self.assertEqual(state["staged_jar"], self.target.name)
        self.assertEqual(state["staged_sha256"], self.build.sha256)

    def assert_recoverable(self, *, published=False):
        """Repeat the real CLI flow with fresh fixture metadata after removing the fault."""
        self.assert_protected()
        self.assertEqual(self.snapshot(self.state), self.original_state)
        if published:
            self.assertEqual(self.target.read_bytes(), self.jar)
            before = self.snapshot(self.target)
            code, _, errors = self.download("--force")
            self.assertEqual(self.snapshot(self.target), before)
        else:
            self.assertFalse(self.target.exists())
            code, _, errors = self.download()
        self.assertEqual((code, errors), (0, ""))
        self.assert_success()

    def test_interruption_after_partial_stream_removes_only_private_download(self):
        def partial(request, timeout):
            response = self.response(request, timeout)
            if request.full_url == self.build.download_url:
                response.read = mock.Mock(side_effect=[self.jar[:37], KeyboardInterrupt()])
            return response

        self.assertEqual(self.download(response=partial)[0], 130)
        self.assert_recoverable()

    def test_interruption_after_publication_leaves_complete_recheckable_target(self):
        real_link = os.link

        def interrupt(source, destination, **kwargs):
            real_link(source, destination, **kwargs)
            if destination == self.target:
                raise KeyboardInterrupt

        with mock.patch.object(os, "link", side_effect=interrupt):
            self.assertEqual(self.download()[0], 130)
        self.assert_recoverable(published=True)

    def test_no_space_syncing_private_jar(self):
        real_sync = os.fsync

        def sync(fd):
            for path in self.root.glob(".*.part"):
                if os.path.samestat(path.stat(), os.fstat(fd)):
                    raise OSError(errno.ENOSPC, "simulated full disk")
            real_sync(fd)

        with mock.patch.object(os, "fsync", side_effect=sync):
            code, _, errors = self.download()
        self.assertEqual(code, 1)
        self.assertIn("simulated full disk", errors)
        self.assert_recoverable()

    def test_no_space_committing_state_keeps_old_json_and_published_jar(self):
        real_replace = os.replace

        def replace(source, destination, **kwargs):
            if destination == self.state:
                raise OSError(errno.ENOSPC, "simulated full disk")
            real_replace(source, destination, **kwargs)

        with mock.patch.object(os, "replace", side_effect=replace):
            code, _, errors = self.download()
        self.assertEqual(code, 1)
        self.assertIn("simulated full disk", errors)
        self.assert_recoverable(published=True)

    def test_checksum_mismatch_never_publishes(self):
        def corrupt(request, timeout):
            if request.full_url == self.build.download_url:
                return ByteResponse(b"!" + self.jar[1:])
            return self.response(request, timeout)

        code, _, errors = self.download(response=corrupt)
        self.assertEqual(code, 1)
        self.assertIn("Checksum mismatch", errors)
        self.assert_recoverable()

    def test_corrupt_fresh_authorization_does_not_fall_back_to_cache(self):
        def corrupt(request, timeout):
            response = self.response(request, timeout)
            if self.requests.count(self.builds_url) == 2:
                return ByteResponse(b'{"builds":[null]}')
            return response

        code, _, errors = self.download(response=corrupt)
        self.assertEqual(code, 1)
        self.assertIn("Unexpected build payload", errors)
        self.assertEqual(self.requests, [self.builds_url, self.builds_url])
        self.assertEqual(json.loads((self.cache / "builds-26.2.json").read_bytes())["data"],
                         fill_build_payload(self.build))
        self.assert_recoverable()

    def test_contending_cli_cannot_touch_in_flight_download_or_state(self):
        def contend(request, timeout):
            if request.full_url == self.build.download_url:
                # Enter a second CLI with its own lock descriptor while the first is mid-stream.
                part, = self.root.glob(".*.part")
                before = self.snapshot(part)
                code, _, errors = self.download()
                self.assertEqual(code, 1)
                self.assertIn("already running", errors)
                self.assertEqual(self.snapshot(part), before)
                self.assertFalse(self.target.exists())
                self.assertEqual(self.snapshot(self.state), self.original_state)
            return self.response(request, timeout)

        self.assertEqual(self.download(response=contend)[0], 0)
        self.assertEqual(self.requests.count(self.build.download_url), 1)
        self.assert_success()

    def test_retry_restarts_hash_and_truncates_partial_stream(self):
        self.configure(http_retries=1)

        def transient(request, timeout):
            response = self.response(request, timeout)
            if request.full_url == self.build.download_url and self.requests.count(self.build.download_url) == 1:
                response.read = mock.Mock(side_effect=[b"partial", TimeoutError()])
            return response

        with mock.patch.object(paperscript.time, "sleep") as pause:
            self.assertEqual(self.download(response=transient)[0], 0)
        pause.assert_called_once()
        self.assertEqual(self.requests.count(self.build.download_url), 2)
        self.assert_success()
