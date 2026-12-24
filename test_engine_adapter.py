"""Offline regression tests; never use a real Apple ID or make purchases."""
import json
import plistlib
import zipfile
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock, MagicMock
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from engine_adapter import EngineSession, auth_result, version_rows, redact_output, account_country, storefront_country_codes


class AdapterTests(unittest.TestCase):
    def test_deep_native_build_scratch_cleans_readonly_module(self):
        import stat
        from prepare_engine import build_workspace
        with build_workspace() as work:
            deep = work.joinpath(*(["module-cache-fixture"] * 12))
            accessible = str(deep)
            if os.name == "nt":
                slash = chr(92)
                prefix = slash * 2 + "?" + slash
                if not accessible.startswith(prefix):
                    accessible = prefix + ("UNC" + slash + accessible[2:] if accessible.startswith(slash * 2) else accessible)
            deep = Path(accessible)
            deep.mkdir(parents=True)
            child = deep / "sample.txt"
            child.write_text("fixture")
            child.chmod(stat.S_IREAD)
        self.assertFalse(work.exists())


    def test_cli_output_is_bounded_without_losing_final_result(self):
        with tempfile.TemporaryDirectory() as folder:
            session = EngineSession(folder)
            script = "import sys; sys.stdout.write(('x' * 8192 + '\\n') * 600); print('FINAL-RESULT')"
            rc, output = session.execute([sys.executable, "-c", script], os.environ.copy(), 15)
            self.assertEqual(rc, 0)
            self.assertLessEqual(len(output), 1024 * 1024)
            self.assertTrue(output.endswith("FINAL-RESULT\n"))
            self.assertFalse(session._processes)
            session.clear_credentials()

    def test_version_ids_canonicalized_and_hostile_numbers_rejected(self):
        rows = version_rows(json.dumps({"success": True, "externalVersionIdentifiers":
                                       ["001", "1", "0", "9" * 5000, True, "２"]}))
        self.assertEqual([row["external_id"] for row in rows], ["1"])

    def test_build_overlay_is_identical_for_lf_and_windows_crlf(self):
        from build_engine import copy_build_text
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, content in (("storefronts.json", b'{\n  "143441": "us"\n}\n'),
                                  ("storefront_compat.go", b'package appstore\n//go:embed storefronts.json\n')):
                source, target = root / name, root / (name + ".out")
                for newline in (b"\n", b"\r\n"):
                    source.write_bytes(content.replace(b"\n", newline))
                    copy_build_text(source, target)
                    self.assertEqual(target.read_bytes(), content)

    def test_account_country_uses_storefront_not_email_or_exit_code(self):
        for storefront, expected in (("143441-19,29", "us"), ("143465,34", "cn"), ("143463", "hk")):
            output = json.dumps({"success": True, "email": "test@example.invalid", "storeFront": storefront})
            self.assertEqual(account_country(0, output), expected)
            self.assertEqual(account_country(1, output), "")
        for output in ('{"success":true,"email":"test@qq.com"}',
                       '{"success":true,"email":"test@example.invalid","storeFront":"999999"}',
                       '{"success":true,"email":"test@example.invalid","storeFront":"143441","countryCode":"CN"}'):
            self.assertEqual(account_country(0, output), "")

    def test_known_region_table_contains_all_gui_regions(self):
        regions = storefront_country_codes()
        self.assertEqual(len(regions), 134)
        for code in ("cn", "hk", "mo", "tw", "us", "jp", "gb", "kr", "sg"):
            self.assertIn(code, regions.values())

    def test_python_https_initialization_retains_verification(self):
        import ssl
        import urllib.request
        context = ssl.create_default_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.assertTrue(any(isinstance(handler, urllib.request.HTTPSHandler) for handler in opener.handlers))

    def test_bundled_apple_root_matches_official_fingerprint(self):
        import base64
        import hashlib
        import re
        source = (Path(__file__).parent / "ipatool" / "compat" / "http_client.go").read_text(encoding="utf-8")
        encoded = re.search(r'const appleRootDERBase64 = "([^"]+)"', source).group(1)
        self.assertEqual(hashlib.sha256(base64.b64decode(encoded, validate=True)).hexdigest(),
                         "b0b1730ecbc7ff4505142c49f1295e6eda6bcaed7e2c68c5be91b5a11001f024")
        self.assertNotIn("InsecureSkipVerify: true", source)
        self.assertNotIn("CertAddCertificateContextToStore", source)

    def test_engine_version_has_one_source_of_truth(self):
        from engine_adapter import ENGINE_VERSION
        from prepare_engine import VERSION
        self.assertEqual(ENGINE_VERSION, VERSION)
        self.assertEqual(VERSION, "2.8.2")

    def test_modern_asset_seeds_do_not_use_legacy_framework_profile(self):
        from engine_adapter import SEED_FILES
        self.assertNotIn("apple-assets/CommerceKit", SEED_FILES)
        self.assertIn("apple-assets/adid", SEED_FILES)
        for source, (target, digest) in SEED_FILES.items():
            if source.startswith("apple-assets/"):
                self.assertIn("apple-assets-macos-27-26A434-arm64-v5/", target)
            self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_progress_is_delivered_before_process_exit_without_duplicates(self):
        with tempfile.TemporaryDirectory() as root:
            session = EngineSession(root)
            progress = []
            process_running = []
            def receive(line):
                progress.append(line)
                process_running.append(any(p.poll() is None for p in session._processes))
            script = ("import time; print('准备认证', flush=True); time.sleep(0.55); "
                      "print('ready', end='', flush=True)")
            rc, out = session.execute([sys.executable, "-c", script],
                                      {**os.environ, "PYTHONIOENCODING": "utf-8"},
                                      5, on_output=receive)
            self.assertEqual(rc, 0)
            self.assertEqual(progress, ["准备认证", "ready"])
            self.assertTrue(process_running[0])
            self.assertIn("准备认证", out)
            self.assertFalse(session._processes)
            session.clear_credentials()

    def test_adapter_blocks_purchase_and_download_acquisition_flags(self):
        with tempfile.TemporaryDirectory() as folder:
            session = EngineSession(folder)
            try:
                for args in (["purchase"], ["download", "--purchase"], ["download", "--purchase=true"]):
                    with self.subTest(args=args), self.assertRaisesRegex(ValueError, "official App Store"):
                        session.command("fixture", args)
                self.assertIn("list-versions", session.command("fixture", ["list-versions"]))
                self.assertIn("download", session.command("fixture", ["download", "--platform", "iphone"]))
            finally:
                session.clear_credentials()

    def test_engine_archive_rejects_a_changed_checksum(self):
        from prepare_engine import unpack_verified
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            unpack_verified(b"not the official archive")

    def test_failed_engine_preparation_preserves_existing_file(self):
        from prepare_engine import prepare
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "ipatool" / "majd" / "ipatool.exe"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"existing file")
            archive = Path(folder) / "bad.tar.gz"
            archive.write_bytes(b"tampered archive")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                prepare(folder, archive)
            self.assertEqual(target.read_bytes(), b"existing file")
            self.assertFalse(list(target.parent.glob("*.tmp")))

    def test_only_dead_process_session_directories_are_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dead = root / "sessions" / "run-424242-dead"
            live = root / "sessions" / "run-101-live"
            unrelated = root / "sessions" / "documents"
            cache = root / "engine-cache"
            for directory in (dead, live, unrelated, cache):
                directory.mkdir(parents=True)
                (directory / "keep.txt").write_text("fixture", encoding="utf-8")
            with patch("engine_adapter.process_is_running", side_effect=lambda pid: pid == 101):
                session = EngineSession(root)
            self.assertFalse(dead.exists())
            self.assertTrue(live.exists())
            self.assertTrue(unrelated.exists())
            self.assertTrue((cache / "keep.txt").exists())
            session.clear_credentials()

    def test_exit_zero_2fa_is_not_success(self):
        self.assertEqual(auth_result(0, json.dumps({"message": "2FA code is required; supply --auth-code"})),
                         (False, True, ""))

    def test_success_after_prompt_wins(self):
        out = '{"message":"2FA code is required"}\n{"success":true,"email":"test@example.invalid"}'
        self.assertEqual(auth_result(0, out), (True, False, "test@example.invalid"))

    def test_errors_are_not_wrong_codes(self):
        for message in ("Apple rejected the signed authentication request",
                        "2FA verification request failed: HTTP 403", "invalid --auth-code option"):
            self.assertEqual(auth_result(1, json.dumps({"success": False, "error": message})),
                             (False, False, ""))
        self.assertEqual(auth_result(1, '{"error":"apple did not complete verification; try a fresh 2FA code"}'),
                         (False, True, ""))

    def test_only_identity_success_is_authentication(self):
        self.assertEqual(auth_result(0, '{"success":true}'), (False, False, ""))
        self.assertEqual(auth_result(1, '{"success":true,"email":"test@example.invalid"}')[0], False)

    def test_versions_numeric_sorted_deduplicated(self):
        out = json.dumps({"success": True, "externalVersionIdentifiers": ["9", "100", "9", "", "wrong", True]})
        rows = version_rows(out)
        self.assertEqual([row["external_id"] for row in rows], ["100", "9"])
        self.assertTrue(all(row["version"] == "" for row in rows))

    def test_secrets_are_redacted(self):
        text = '{"passwordToken":"secret-token","dsid":1234567,"password":"private"} leaked=p@ssword code=654321'
        safe = redact_output(text, ("p@ssword", "654321"))
        for secret in ("secret-token", "1234567", "private", "p@ssword", "654321"):
            self.assertNotIn(secret, safe)

    def test_windows_home_cache_and_cleanup_are_separate(self):
        with tempfile.TemporaryDirectory() as root:
            first, second = EngineSession(root), EngineSession(root)
            self.assertNotEqual(first.home, second.home)
            self.assertNotEqual(first.passphrase, second.passphrase)
            env = first.environment("http://127.0.0.1:7897")
            self.assertEqual(env["HOMEDRIVE"] + env["HOMEPATH"], str(first.home))
            self.assertTrue(env["XDG_STATE_HOME"].startswith(str(first.home)))
            self.assertEqual(env["LOCALAPPDATA"], str(first.cache))
            marker = first.cache / "cache-kept"
            marker.touch()
            credentials = first.home / "cookies"
            credentials.touch()
            first.clear_credentials()
            self.assertFalse(credentials.exists())
            self.assertTrue(marker.exists())
            self.assertTrue(second.home.exists())

    def test_frozen_child_does_not_inherit_qt_paths(self):
        with tempfile.TemporaryDirectory() as root:
            frozen = str(Path(root) / "_MEI123")
            session = EngineSession(root, frozen_root=frozen)
            with patch.dict(os.environ, {"PATH": frozen + os.sep + "PyQt6" + os.pathsep + "C:\\Windows",
                                         "NO_PROXY": "*", "QT_PLUGIN_PATH": frozen}):
                env = session.environment("http://127.0.0.1:7897")
            self.assertNotIn(frozen, env["PATH"])
            self.assertNotIn("NO_PROXY", env)
            self.assertNotIn("QT_PLUGIN_PATH", env)

    def test_timeout_terminates_child(self):
        with tempfile.TemporaryDirectory() as root:
            session = EngineSession(root)
            start = time.monotonic()
            rc, _ = session.execute([sys.executable, "-c", "import time;time.sleep(10)"],
                                    os.environ.copy(), 0.25)
            self.assertEqual(rc, -2)
            self.assertLess(time.monotonic() - start, 3)
            self.assertFalse(session._processes)

    def test_cancel_terminates_child(self):
        with tempfile.TemporaryDirectory() as root:
            session, event = EngineSession(root), threading.Event()
            timer = threading.Timer(0.25, event.set)
            timer.start()
            try:
                rc, _ = session.execute([sys.executable, "-c", "import time;time.sleep(10)"],
                                        os.environ.copy(), 20, event)
                self.assertEqual(rc, -4)
                self.assertFalse(session._processes)
            finally:
                timer.cancel()


class GuiIntegrationTests(unittest.TestCase):
    def _pump_until(self, predicate, timeout=3):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(predicate())

    def test_busy_login_locks_identity_and_shows_cancellable_progress(self):
        with patch.object(self.dialog, "_run_tool_async"):
            self.dialog._run_login("fixture@example.invalid", "fake-password")
        self.assertTrue(self.dialog.email_edit.isReadOnly())
        self.assertTrue(self.dialog.pwd_edit.isReadOnly())
        self.assertFalse(self.dialog.login_progress.isHidden())
        self.assertFalse(self.dialog.cancel_login_btn.isHidden())
        self.assertFalse(self.dialog.login_btn.isEnabled())

    def test_twofa_prompt_is_inline_and_cannot_restart_password_login(self):
        with patch.object(self.gui.MacStyleMessageBox, "exec") as popup:
            self.dialog._on_login_done(0, '{"message":"2FA code is required"}', False)
            popup.assert_not_called()
        self.assertFalse(self.dialog.twofa_row_widget.isHidden())
        self.assertFalse(self.dialog.login_btn.isEnabled())
        self.assertTrue(self.dialog.email_edit.isReadOnly())
        self.assertFalse(self.dialog.twofa_btn.isEnabled())
        self.dialog.twofa_edit.setText("123 456")
        self.assertTrue(self.dialog.twofa_btn.isEnabled())
        self.dialog.twofa_edit.setText("123")
        self.assertFalse(self.dialog.twofa_btn.isEnabled())
        with patch.object(self.dialog, "_run_tool_async") as run:
            self.dialog._do_login()
            run.assert_not_called()

    def test_code_error_clears_old_code_and_keeps_current_challenge(self):
        self.dialog._pending_pwd = "fake"
        self.dialog.twofa_edit.setText("123456")
        self.dialog._on_login_done(1, '{"error":"connection reset"}', True)
        self.assertEqual(self.dialog._login_phase, "waiting_code")
        self.assertEqual(self.dialog.twofa_edit.text(), "")
        self.assertEqual(self.dialog._pending_pwd, "fake")
        self.assertFalse(self.dialog.twofa_btn.isEnabled())

    def test_cancel_waiting_code_clears_challenge_and_restores_form(self):
        self.dialog._pending_email = "fixture@example.invalid"
        self.dialog._pending_pwd = "fake"
        self.dialog.pwd_edit.setText("fake")
        self.dialog._on_login_done(0, '{"message":"2FA code is required"}', False)
        with patch.object(self.gui, "_clear_runtime_auth", return_value=True) as clean:
            self.dialog._cancel_login()
            self._pump_until(lambda: self.dialog._login_phase == "idle")
            clean.assert_called_once()
        self.assertEqual(self.dialog._pending_pwd, "")
        self.assertEqual(self.dialog._pending_email, "")
        self.assertEqual(self.dialog.pwd_edit.text(), "")
        self.assertTrue(self.dialog.login_btn.isEnabled())
        self.assertFalse(self.dialog.email_edit.isReadOnly())
        self.assertFalse(self.gui._AUTH_RESET_PENDING.is_set())

    def test_cancelled_login_ignores_late_success_and_progress(self):
        started = threading.Event()
        def late_success(args, timeout, proxy, cancel, progress):
            started.set()
            cancel.wait(2)
            progress('{"message":"late result"}')
            return 0, '{"success":true,"email":"fixture@example.invalid"}'
        with patch.object(self.gui, "run_tool", side_effect=late_success), \
                patch.object(self.gui, "_clear_runtime_auth", return_value=True), \
                patch.object(self.dialog, "_begin_login_confirmation") as confirm:
            self.dialog._run_login("fixture@example.invalid", "fake")
            self._pump_until(started.is_set)
            self.dialog._cancel_login()
            self._pump_until(lambda: self.dialog._login_phase == "idle")
            confirm.assert_not_called()
        self.assertNotIn("late result", self.dialog.status_card.text())
        self.assertFalse(self.dialog._login_busy)
        self.assertTrue(self.dialog.login_btn.isEnabled())

    def test_cancel_cleanup_failure_blocks_another_password_attempt(self):
        self.dialog._login_phase = "waiting_code"
        with patch.object(self.gui, "_clear_runtime_auth", return_value=False):
            self.dialog._cancel_login()
            self._pump_until(lambda: self.dialog._login_phase == "cleanup_failed")
        self.assertFalse(self.dialog.login_btn.isEnabled())
        self.dialog.email_edit.setText("fixture@example.invalid")
        self.dialog.pwd_edit.setText("fake")
        with patch.object(self.dialog, "_run_tool_async") as run:
            self.dialog._do_login()
            run.assert_not_called()

    def test_new_login_waits_for_previous_cancel_cleanup(self):
        self.gui._AUTH_RESET_PENDING.set()
        def execute(*args, **kwargs):
            self.assertFalse(self.gui._AUTH_RESET_PENDING.is_set())
            return 0, '{"message":"2FA code is required"}'
        timer = threading.Timer(0.1, self.gui._AUTH_RESET_PENDING.clear)
        timer.start()
        try:
            with patch.object(self.gui._ENGINE_SESSION, "execute", side_effect=execute) as run:
                rc, _ = self.gui.run_tool(["auth", "login", "--email", "fixture@example.invalid", "--password", "fake"],
                                          proxy="", timeout=2)
                self.assertEqual(rc, 0)
                run.assert_called_once()
        finally:
            timer.cancel()
            self.gui._AUTH_RESET_PENDING.clear()

    def test_waiting_for_cleanup_can_be_cancelled_without_starting_engine(self):
        self.gui._AUTH_RESET_PENDING.set()
        cancel = threading.Event()
        cancel.set()
        try:
            with patch.object(self.gui._ENGINE_SESSION, "execute") as run:
                rc, _ = self.gui.run_tool(["auth", "login", "--password", "fake"], proxy="", cancel=cancel)
                self.assertEqual(rc, -4)
                run.assert_not_called()
        finally:
            self.gui._AUTH_RESET_PENDING.clear()

    def test_status_probe_waits_for_cancel_cleanup_in_a_reopened_dialog(self):
        self.gui._AUTH_RESET_PENDING.set()
        def execute(*args, **kwargs):
            self.assertFalse(self.gui._AUTH_RESET_PENDING.is_set())
            return 1, '{"error":"not logged in"}'
        timer = threading.Timer(0.1, self.gui._AUTH_RESET_PENDING.clear)
        timer.start()
        try:
            with patch.object(self.gui._ENGINE_SESSION, "execute", side_effect=execute) as run:
                rc, _ = self.gui.run_tool(["auth", "info"], proxy="", timeout=2)
                self.assertEqual(rc, 1)
                run.assert_called_once()
        finally:
            timer.cancel()
            self.gui._AUTH_RESET_PENDING.clear()

    def test_elapsed_login_status_does_not_invent_percentage(self):
        self.dialog._login_busy = True
        self.dialog._login_phase = "confirming"
        self.dialog._login_started_at = time.monotonic() - 62
        self.dialog._sync_auth_controls()
        self.assertIn("62", self.dialog.login_elapsed.text())
        self.assertEqual(self.dialog.login_progress.maximum(), 0)
        self.assertEqual(self.dialog.login_btn.text(), self.gui.tr("confirm_login"))

    def test_language_refresh_keeps_waiting_code_controls_correct(self):
        self.dialog._login_phase = "waiting_code"
        self.dialog.twofa_edit.setText("123456")
        with patch.object(self.gui, "LANGUAGE_MODE", "en"):
            self.dialog._retranslate_ui()
            self.assertEqual(self.dialog.cancel_login_btn.text(), "Cancel sign-in")
        self.assertFalse(self.dialog.login_btn.isEnabled())
        self.assertTrue(self.dialog.twofa_btn.isEnabled())

    def test_login_field_labels_fit_in_both_languages(self):
        for language in ("zh", "en"):
            with patch.object(self.gui, "LANGUAGE_MODE", language):
                self.dialog._retranslate_ui()
                for label in self.dialog.findChildren(self.gui.QLabel):
                    if label.property("formField"):
                        self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))

    def test_login_and_code_submission_ignored_during_signout(self):
        self.dialog._logout_busy = True
        with patch.object(self.dialog, "_run_tool_async") as run:
            self.dialog._run_login("test@example.invalid", "fake")
            self.dialog._do_login_with_2fa()
            run.assert_not_called()

    def test_signout_ignored_during_login(self):
        self.dialog._login_busy = True
        with patch.object(self.dialog, "_run_tool_async") as run:
            self.dialog._do_logout()
            run.assert_not_called()

    def test_signout_failure_still_clears_parent_login_status(self):
        parent = SimpleNamespace(_on_login_status=Mock())
        with patch.object(self.dialog, "parent", return_value=parent), \
                patch.object(self.gui, "_clear_runtime_auth", return_value=True), \
                patch.object(self.dialog, "_refresh_status"):
            self.dialog._on_logout_done(1, '{"error":"network failed"}')
        parent._on_login_status.assert_called_once_with(1, "")

    def test_cleanup_failure_is_not_reported_as_successful_signout(self):
        for language, expected in (("zh", "本地凭据清理失败"), ("en", "Local credentials could not be cleared")):
            with self.subTest(language=language), patch.object(self.gui, "LANGUAGE_MODE", language), \
                    patch.object(self.gui, "_clear_runtime_auth", return_value=False), \
                    patch.object(self.dialog, "_refresh_status") as refresh:
                self.dialog._on_logout_done(0, '{"success":true}')
                refresh.assert_not_called()
                self.assertIn(expected, self.dialog.status_card.text())

    def test_stale_auth_info_cannot_restore_login_after_account_change(self):
        for use_settings in (False, True):
            window = self.dialog if use_settings else self._region_test_window()
            worker = self.gui.ToolWorker(["auth", "info"])
            callback = Mock()
            with patch.object(self.gui, "ToolWorker", return_value=worker), \
                    patch.object(worker, "start"), patch.object(self.gui, "_AUTH_REVISION", 10):
                window._run_tool_async(["auth", "info"], callback)
                self.gui._AUTH_REVISION += 1
                worker.done.emit(0, '{"success":true,"email":"old@example.invalid"}')
                callback.assert_not_called()
                worker.finished.emit()

    def test_country_change_cancels_old_results_and_clears_selected_app(self):
        window = self._region_test_window()
        window.current_app = {"track_id": 123}
        window.search_results = [{"track_id": 123}]
        old_generation = window._search_generation
        target = "jp" if window.country_combo.currentData() != "jp" else "cn"
        window.country_combo.setCurrentIndex(window.country_combo.findData(target))
        self.assertIsNone(window.current_app)
        self.assertFalse(window.search_results)
        window._on_search_data([{"track_id": 999}], old_generation)
        self.assertFalse(window.search_results)
        self.assertTrue(window.search_btn.isEnabled())
        self.assertTrue(window.history_load_btn.isEnabled())

    def test_history_mode_switch_invalidates_pending_query(self):
        window = self._region_test_window()
        old_generation = window._history_generation
        window.history_table.setRowCount(1)
        window.history_mode_combo.setCurrentIndex(window.history_mode_combo.findData("local"))
        window._on_history_data([{"external_id": "1"}], old_generation)
        self.assertEqual(window.history_mode, "local")
        self.assertEqual(window.history_table.rowCount(), 0)

    def test_replaced_query_restores_both_action_buttons(self):
        window = self._region_test_window()
        window.search_btn.setEnabled(False)
        window.history_load_btn.setEnabled(False)
        window._stop_content_worker()
        self.assertTrue(window.search_btn.isEnabled())
        self.assertTrue(window.history_load_btn.isEnabled())

    def test_late_download_progress_cannot_undo_pause_or_cancel(self):
        window = self._region_test_window()
        for status in ("paused", "cancelled", "queued"):
            task = {"id": "1", "status": status}
            window.download_queue = [task]
            with patch.object(window, "_update_download_queue_row"), \
                    patch.object(window, "_update_overall_download_progress"):
                window._on_download_task_update("1", {"status": "downloading", "downloaded": 100, "speed": 20})
            self.assertEqual(task["status"], status)
            self.assertEqual(task["speed"], 0)
            self.assertEqual(task["downloaded"], 100)

    def test_resume_while_stopping_is_retained_until_worker_finishes(self):
        window = self._region_test_window()
        task = {"id": "1", "status": "paused"}
        window.download_queue = [task]
        worker = Mock()
        window._download_workers = {"1": worker}
        with patch.object(window, "_update_download_queue_row"), \
                patch.object(window, "_start_download") as start, \
                patch.object(self.gui.QTimer, "singleShot"):
            window._download_task_pause_resume("1")
            start.assert_not_called()
            window._on_single_download_done({"id": "1", "status": "paused"}, worker)
            self.assertEqual(task["status"], "queued")
            self.assertNotIn("_resume_when_done", task)

    def test_malformed_optional_search_metadata_does_not_discard_other_apps(self):
        response = {"results": [None, {"trackName": "first", "trackId": 1, "description": 123,
                                         "currentVersionReleaseDate": None, "genres": ["Games", None],
                                         "fileSizeBytes": "invalid", "averageUserRating": float("nan")},
                                        {"trackName": "second", "trackId": 2, "genres": "invalid", "price": "0.00"}]}
        with patch.object(self.gui, "_http_get_json", return_value=response):
            rows = self.gui.api_search_apps("fixture")
        self.assertEqual([row["track_name"] for row in rows], ["first", "second"])
        self.assertEqual([row["genres"] for row in rows], ["Games", ""])
        self.assertEqual(rows[0]["description"], "")
        self.assertEqual(rows[0]["release_date"], "")
        self.assertEqual(rows[0]["size"], 0)
        self.assertEqual(rows[0]["rating"], 0)
        self.assertEqual(rows[0]["price"], self.gui.tr("not_available"))
        self.assertFalse(rows[0]["is_free"])
        self.assertEqual(rows[1]["price"], self.gui.tr("free"))
        self.assertTrue(rows[1]["is_free"])

    def test_search_rejects_invalid_ids_instead_of_coercing_them_to_other_apps(self):
        invalid = [True, False, 42.9, 42.0, None, -1, 0, "0", "1.1", "２", "9" * 350, 10**350]
        response = {"results": [{"trackId": value, "price": 0} for value in invalid] +
                    [{"trackId": "000405"}, {"trackId": 406}]}
        with patch.object(self.gui, "_http_get_json", return_value=response):
            rows = self.gui.api_search_apps("fixture")
        self.assertEqual([row["track_id"] for row in rows], [405, 406])

    def test_malformed_search_counts_and_sizes_do_not_interrupt_qt_results(self):
        window = self._region_test_window()
        invalid = [True, 4.5, "3.5", "9" * 350, 10**350, 2**63]
        response = {"results": [
            {"trackId": i, "fileSizeBytes": value, "userRatingCount": value, "averageUserRating": 4}
            for i, value in enumerate(invalid, 1)
        ] + [{"trackId": 123, "fileSizeBytes": "4096", "userRatingCount": 7}]}
        with patch.object(self.gui, "_http_get_json", return_value=response):
            rows = self.gui.api_search_apps("fixture")
        window._on_search_data(rows)
        self.assertEqual(window.search_list.count(), len(invalid) + 1)
        self.assertEqual([(r["size"], r["rating_count"]) for r in rows],
                         [(0, 0)] * len(invalid) + [(4096, 7)])

    def test_malformed_history_sizes_do_not_interrupt_qt_results(self):
        window = self._region_test_window()
        window.current_app = {"track_name": "fixture", "track_id": 123, "bundle_id": "com.test"}
        sizes = [True, 42.9, "9" * 350, 10**350, "1024"]
        response = {"code": 200, "total": len(sizes), "data": [
            {"bundle_version": "1.0", "external_identifier": str(i), "size": value}
            for i, value in enumerate(sizes, 1)
        ]}
        with patch.object(self.gui, "_http_get_json", return_value=response):
            rows = self.gui.api_fetch_history_local(123)
        window._on_history_data(rows)
        self.assertEqual(window.history_table.rowCount(), len(sizes))
        self.assertEqual([row["size"] for row in rows], [0, 0, 0, 0, 1024])

    def test_malformed_history_date_keeps_valid_version(self):
        response = {"code": 200, "total": 2, "data": [
            {"bundle_version": "1.1", "external_identifier": "2", "size": 2, "created_at": 123},
            {"bundle_version": "1.0", "external_identifier": "1", "size": 1, "created_at": "2026-01-01T02:03:04Z"},
        ]}
        with patch.object(self.gui, "_http_get_json", return_value=response):
            rows = self.gui.api_fetch_history_local(1)
        self.assertEqual([r["external_id"] for r in rows], ["2", "1"])
        self.assertEqual([r["date"] for r in rows], ["", "2026-01-01 02:03:04"])

    def test_history_deduplicates_repeated_pages_and_string_total(self):
        page = {"code": 200, "total": "200", "data": [None,
                {"bundle_version": "1.0", "external_identifier": "001", "size": 1},
                {"bundle_version": "1.0", "external_identifier": "1", "size": 1}]}
        with patch.object(self.gui, "_http_get_json", return_value=page) as fetch:
            rows = self.gui.api_fetch_history_local(123)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual([row["external_id"] for row in rows], ["1"])

    def test_filename_stays_within_windows_utf16_component_limit(self):
        name = self.gui.safe_filename("𠮷" * 100, "𠮷" * 100, "1", "2")
        self.assertLessEqual(len(name.encode("utf-16-le")) // 2, 165)

    def test_missing_completed_file_can_be_downloaded_again(self):
        window = self._region_test_window()
        with tempfile.TemporaryDirectory() as folder, patch.object(self.gui, "IPAS_DIR", folder):
            item = {"name": "App", "app_id": "1", "version_id": "2", "bundle": "com.test", "version": "1.0"}
            window._enqueue(item)
            task = window.download_queue[0]
            task.update(status="completed", percent=100)
            self.assertTrue(window._enqueue(item))
            self.assertEqual(task["status"], "queued")
            self.assertEqual(task["percent"], 0)

    def test_packaged_engine_never_falls_back_to_neighbor_or_tampered_file(self):
        import hashlib
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            external = root / "external" / "ipatool" / "majd" / "ipatool.exe"
            external.parent.mkdir(parents=True)
            external.write_bytes(b"verified engine fixture")
            digest = hashlib.sha256(external.read_bytes()).hexdigest()
            with patch.object(self.gui, "APP_DIR", str(root / "external")), \
                    patch.object(self.gui, "_MEIPASS", str(root / "frozen")), \
                    patch("prepare_engine.EXE_SHA256", digest):
                self.assertIsNone(self.gui.find_ipatool())
                bundled = root / "frozen" / "ipatool" / "majd" / "ipatool.exe"
                bundled.parent.mkdir(parents=True)
                bundled.write_bytes(b"tampered")
                self.assertIsNone(self.gui.find_ipatool())
                bundled.write_bytes(external.read_bytes())
                self.assertEqual(self.gui.find_ipatool(), str(bundled))

    def test_package_delete_does_not_remove_active_download_output(self):
        window = self._region_test_window()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "in-use.ipa"
            path.write_bytes(b"being patched")
            window.download_queue = [{"id": "1", "out": str(path)}]
            window._download_workers = {"1": Mock()}
            with patch.object(window, "_install_collect_selected_paths", return_value=[str(path)]):
                window._install_delete_selected()
            self.assertEqual(path.read_bytes(), b"being patched")

    def test_right_click_delete_does_not_remove_active_install_package(self):
        window = self._region_test_window()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "result.ipa"
            path.write_bytes(b"fixture")
            item = self.gui.QListWidgetItem("fixture")
            item.setData(self.gui.Qt.ItemDataRole.UserRole, str(path))
            window.download_queue = [{"id": "1", "out": str(path)}]
            window._download_workers = {"1": Mock()}
            open_action, copy_action, delete_action = object(), object(), object()
            with patch.object(window.install_list, "itemAt", return_value=item), \
                    patch.object(self.gui, "QMenu") as menu, \
                    patch.object(self.gui.MacStyleMessageBox, "exec", return_value=self.gui.QDialog.DialogCode.Accepted):
                menu.return_value.addAction.side_effect = [open_action, copy_action, delete_action]
                menu.return_value.exec.return_value = delete_action
                window._on_install_context_menu(self.gui.QPoint(0, 0))
            self.assertEqual(path.read_bytes(), b"fixture")

    def test_single_package_delete_blocks_active_download_before_and_after_confirmation(self):
        window = self._region_test_window()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "result.ipa"
            path.write_bytes(b"fixture")
            window.download_queue = [{"id": "1", "out": str(path)}]
            worker = Mock()
            with patch.object(self.gui, "MacStyleMessageBox") as message:
                window._download_workers = {"1": worker}
                window._install_delete_one(str(path))
                self.assertEqual(path.read_bytes(), b"fixture")
                self.assertEqual(message.call_count, 1)  # In-use notice, no delete confirmation.

                def start_during_confirmation():
                    window._download_workers["1"] = worker
                    return self.gui.QDialog.DialogCode.Accepted

                window._download_workers.clear()
                message.reset_mock()
                answers = iter([start_during_confirmation, None])

                def answer():
                    value = next(answers)
                    return value() if callable(value) else value

                message.return_value.exec.side_effect = answer
                window._install_delete_one(str(path))
                self.assertEqual(path.read_bytes(), b"fixture")
                self.assertEqual(message.call_count, 2)  # Confirmation then in-use notice.

                window._download_workers.clear()
                message.return_value.exec.side_effect = None
                message.return_value.exec.return_value = self.gui.QDialog.DialogCode.Accepted
                window._install_delete_one(str(path))
                self.assertFalse(path.exists())

    def test_batch_delete_rechecks_after_modal_dialog(self):
        window = self._region_test_window()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "result.ipa"
            path.write_bytes(b"fixture")
            window.download_queue = [{"id": "1", "out": str(path)}]

            def accept(*args):
                window._download_workers["1"] = Mock()
                return self.gui.QDialog.DialogCode.Accepted

            with patch.object(self.gui, "IPAS_DIR", folder), \
                    patch.object(window, "_install_collect_selected_paths", return_value=[str(path)]), \
                    patch.object(self.gui.MacStyleMessageBox, "exec", side_effect=accept):
                for delete in (window._install_delete_selected, window._install_clear_all):
                    window._download_workers.clear()
                    delete()
                    self.assertEqual(path.read_bytes(), b"fixture")

    def _exercise_package_delete(self, mode, change):
        window = self._region_test_window()
        with tempfile.TemporaryDirectory() as folder, patch.object(self.gui, "IPAS_DIR", folder):
            original = Path(folder) / "first.ipa"
            original.write_bytes(b"keep if the second file changed")
            path = Path(folder) / "second.ipa"
            path.write_bytes(b"old")
            window.download_queue = [{"id": "1", "out": str(path), "status": "queued"}]
            calls = []

            def confirm():
                if not calls:
                    if change == "replace":
                        # A download can start AND finish while the modal dialog is up.
                        replacement = Path(folder) / "download.tmp"
                        replacement.write_bytes(b"new")
                        previous = path.stat()
                        os.utime(replacement, ns=(previous.st_atime_ns, previous.st_mtime_ns))
                        os.replace(replacement, path)
                        window.download_queue[0]["status"] = "completed"
                    elif change == "rewrite":
                        path.write_bytes(b"new file contents")
                    elif change == "disappear":
                        path.unlink()
                calls.append(True)
                return self.gui.QDialog.DialogCode.Accepted

            with patch.object(window, "_install_collect_selected_paths", return_value=[str(original), str(path)]), \
                    patch.object(self.gui.MacStyleMessageBox, "exec", side_effect=confirm):
                if mode == "single":
                    window._install_delete_one(str(path))
                elif mode == "selected":
                    window._install_delete_selected()
                else:
                    window._install_clear_all()
            self.assertTrue(calls)
            self.assertEqual(original.exists(), mode == "single" or bool(change))
            if change in ("replace", "rewrite"):
                self.assertEqual(path.read_bytes(), b"new" if change == "replace" else b"new file contents")
            else:
                self.assertFalse(path.exists())
            if change:
                self.assertEqual(len(calls), 2)  # Confirmation and a changed-file notice.

    def test_package_delete_stops_if_download_replaced_file_during_confirmation(self):
        for mode in ("single", "selected", "clear"):
            with self.subTest(mode=mode):
                self._exercise_package_delete(mode, "replace")

    def test_package_delete_stops_on_rewrite_or_missing_file_before_deleting_any(self):
        for mode in ("single", "selected", "clear"):
            for change in ("rewrite", "disappear"):
                with self.subTest(mode=mode, change=change):
                    self._exercise_package_delete(mode, change)

    def test_package_delete_still_removes_unchanged_files(self):
        for mode in ("single", "selected", "clear"):
            with self.subTest(mode=mode):
                self._exercise_package_delete(mode, None)

    def test_queue_delete_waits_for_worker_then_removes_only_partial_files(self):
        window = self._region_test_window()
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "result.ipa"
            partials = [Path(str(output) + suffix) for suffix in (".tmp", ".part")]
            for path in [output, *partials]:
                path.write_bytes(b"fixture")
            task = {"id": "1", "out": str(output), "status": "downloading"}
            window.download_queue = [task]
            worker = Mock()
            worker.isRunning.return_value = True
            window._download_workers = {"1": worker}
            with patch.object(window, "_update_download_queue_row"), \
                    patch.object(window, "_refresh_download_queue"), \
                    patch.object(window, "_refresh_install_list"), \
                    patch.object(self.gui.QTimer, "singleShot"):
                window._download_task_delete("1")
                worker.cancel.assert_called_once()
                window._finalize_download_worker("1", worker)
                self.assertTrue(all(path.exists() for path in partials))
                self.assertIs(window._download_workers["1"], worker)
                worker.isRunning.return_value = False
                window._finalize_download_worker("1", worker)
            self.assertTrue(output.exists())
            self.assertFalse(any(path.exists() for path in partials))
            self.assertEqual(window.download_queue, [])

    def test_quick_resume_keeps_successful_final_result(self):
        window = self._region_test_window()
        task = {"id": "1", "status": "paused"}
        window.download_queue = [task]
        worker = Mock()
        window._download_workers = {"1": worker}
        with patch.object(window, "_update_download_queue_row"), \
                patch.object(self.gui.QTimer, "singleShot"):
            window._download_task_pause_resume("1")
            window._on_single_download_done({"id": "1", "status": "completed"}, worker)
        self.assertEqual(task["status"], "completed")
        self.assertNotIn("_resume_when_done", task)

    @classmethod
    def setUpClass(cls):
        import ios_old_app_downloader as gui
        cls.gui = gui
        cls.app = gui.QApplication.instance() or gui.QApplication([])
        # This offline suite mocks the CLI; no downloaded binary is needed.
        cls.engine_fixture = tempfile.TemporaryDirectory()
        executable = Path(cls.engine_fixture.name) / "offline-engine.exe"
        executable.write_bytes(b"offline test placeholder; never executed")
        cls.engine_path = patch.object(gui, "IPATOOL_PATH", str(executable))
        cls.engine_path.start()

    @classmethod
    def tearDownClass(cls):
        cls.engine_path.stop()
        cls.engine_fixture.cleanup()

    def setUp(self):
        self.diagnostics = patch.object(self.gui, "_diagnostic")
        self.diagnostics.start()
        self.dialogs = patch.object(self.gui.MacStyleMessageBox, "exec", return_value=0)
        self.dialogs.start()
        with patch.object(self.gui.SettingsDialog, "_refresh_status"):
            self.dialog = self.gui.SettingsDialog()

    def tearDown(self):
        self.dialog.reject()
        self._pump_until(lambda: not any(worker.isRunning() for worker in self.dialog._threads))
        self.app.processEvents()
        self.dialog.deleteLater()
        self.dialogs.stop()
        self.diagnostics.stop()

    def test_filename_fields_cannot_escape_download_directory(self):
        name = self.gui.safe_filename("..\\CON:/app", "../../1:2\\3", "123", "456")
        self.assertNotRegex(name, r'[\\/:*?"<>|]')
        self.assertFalse(name.startswith("."))
        self.assertTrue(name.endswith(".ipa"))
        self.assertLessEqual(len(self.gui.safe_filename("长" * 1000, "9" * 1000, 123, 456)), 165)

    def _region_test_window(self):
        cls = self.gui.TransparentMacWindow
        with patch.object(cls, "_refresh_login_status"), \
                patch.object(cls, "_setup_tray", lambda window: setattr(window, "tray_icon", None)):
            window = cls()
        self.addCleanup(window.deleteLater)
        return window

    def test_login_immediately_syncs_region_without_warning_popup(self):
        with patch.object(self.gui, "COUNTRY_SAVE", "cn"):
            window = self._region_test_window()
            window.search_list.addItem("stale country result")
            output = '{"success":true,"email":"test@example.invalid","storeFront":"143441-1,34","countryCode":"US"}'
            with patch.object(window, "_on_country_changed") as warning:
                window._on_login_status(0, output)
                warning.assert_not_called()
            self.assertEqual(window.country_combo.currentData(), "us")
            self.assertEqual(self.gui.COUNTRY_SAVE, "us")
            self.assertEqual(window.search_list.count(), 0)

    def test_status_refresh_preserves_manual_region_and_account_switch_resyncs(self):
        with patch.object(self.gui, "COUNTRY_SAVE", "cn"):
            window = self._region_test_window()
            first = '{"success":true,"email":"first@example.invalid","storeFront":"143441"}'
            window._on_login_status(0, first)
            blocked = window.country_combo.blockSignals(True)
            window.country_combo.setCurrentIndex(window.country_combo.findData("jp"))
            window.country_combo.blockSignals(blocked)
            window._on_login_status(0, first)
            self.assertEqual(window.country_combo.currentData(), "jp")
            window._on_login_status(0, first, force_region_sync=True)
            self.assertEqual(window.country_combo.currentData(), "us")
            window._on_login_status(0, '{"success":true,"email":"second@example.invalid","storeFront":"143463"}')
            self.assertEqual(window.country_combo.currentData(), "hk")

    def test_missing_account_region_does_not_guess_from_account_email(self):
        with patch.object(self.gui, "COUNTRY_SAVE", "jp"):
            window = self._region_test_window()
            window._on_login_status(0, '{"success":true,"email":"test@qq.com"}')
            self.assertEqual(window.country_combo.currentData(), "jp")

    def test_additional_account_region_survives_language_refresh(self):
        with patch.object(self.gui, "COUNTRY_SAVE", "cn"):
            window = self._region_test_window()
            window._on_login_status(0, '{"success":true,"email":"test@example.invalid","storeFront":"143443","countryCode":"DE"}')
            self.assertEqual(window.country_combo.currentData(), "de")
            window._apply_language()
            self.assertEqual(window.country_combo.currentData(), "de")

    def test_filename_distinguishes_same_names_and_unknown_versions(self):
        file_name = self.gui.safe_filename
        self.assertNotEqual(file_name("App", "1.0", 123, 1), file_name("App", "1.0", 456, 1))
        self.assertNotEqual(file_name("App", "", 123, 1), file_name("App", "", 123, 2))

    def test_ipa_validation_rejects_html_and_wrong_bundle(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "example.ipa"
            path.write_bytes(b"<html>not an IPA</html>" * 100)
            self.assertFalse(self.gui._is_valid_ipa(path))
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("Payload/App.app/Info.plist", plistlib.dumps({"CFBundleIdentifier": "com.test.app"}))
            self.assertTrue(self.gui._is_valid_ipa(path, "com.test.app"))
            self.assertFalse(self.gui._is_valid_ipa(path, "com.different.app"))

    def test_ipa_validation_rejects_invalid_plist(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "invalid.ipa"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("Payload/App.app/Info.plist", b"<?xml version='1.0'?><plist><broken>")
            self.assertFalse(self.gui._is_valid_ipa(path))

    def test_package_list_skips_directories_named_as_ipa(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "not-a-file.ipa").mkdir()
            path = Path(folder) / "package.ipa"
            path.write_bytes(b"package listing fixture")
            listing = self.gui.QListWidget()
            with patch.object(self.gui, "IPAS_DIR", folder):
                self.gui.TransparentMacWindow._refresh_install_list(SimpleNamespace(install_list=listing))
            self.assertEqual(listing.count(), 1)
            self.assertEqual(listing.item(0).data(self.gui.Qt.ItemDataRole.UserRole), str(path))
            listing.deleteLater()

    def test_cancelled_http_request_does_not_open_connection(self):
        cancel = threading.Event()
        cancel.set()
        with patch.object(self.gui, "_build_opener") as opener:
            with self.assertRaises(self.gui.RequestCancelled):
                self.gui._http_get_bytes("https://example.invalid", cancel=cancel)
            opener.assert_not_called()

    def test_http_retries_share_one_timeout_budget(self):
        opener = Mock()
        opener.open.side_effect = OSError("offline")
        with patch.object(self.gui, "_http_route_candidates", return_value=["", "http://proxy.invalid"]), \
                patch.object(self.gui, "_build_opener", return_value=opener), \
                patch.object(self.gui.time, "monotonic", side_effect=[0, 0, 30, 30]), \
                patch.object(self.gui.time, "sleep"):
            with self.assertRaises(TimeoutError):
                self.gui._http_get_bytes("https://example.invalid", timeout=25)
        opener.open.assert_called_once()

    def test_http_read_stops_when_cancelled(self):
        cancel = threading.Event()
        response = Mock()
        def read(_size):
            cancel.set()
            return b"partial"
        response.read1.side_effect = read
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        with patch.object(self.gui, "_http_route_candidates", return_value=[""]), \
                patch.object(self.gui, "_build_opener", return_value=opener):
            with self.assertRaises(self.gui.RequestCancelled):
                self.gui._http_get_bytes("https://example.invalid", cancel=cancel)
        response.read1.assert_called_once()

    def test_http_response_size_is_limited(self):
        response = Mock()
        response.read1.return_value = b"123456789"
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        with patch.object(self.gui, "_http_route_candidates", return_value=[""]), \
                patch.object(self.gui, "_build_opener", return_value=opener), \
                patch.object(self.gui.time, "sleep"):
            with self.assertRaisesRegex(ValueError, "size limit"):
                self.gui._http_get_bytes("https://example.invalid", max_bytes=8)

    def test_icon_cache_has_a_byte_budget(self):
        with patch.dict(self.gui._ICON_CACHE, {"a": b"aa", "b": b"bb"}, clear=True), \
                patch.object(self.gui, "_ICON_CACHE_BYTE_LIMIT", 5), \
                patch.object(self.gui, "_http_get_bytes", return_value=b"cccc"):
            self.assertEqual(self.gui._get_cached_icon("c"), b"cccc")
            self.assertLessEqual(sum(map(len, self.gui._ICON_CACHE.values())), 5)

    def test_local_history_filters_invalid_identifiers_and_sizes(self):
        data = {"code": 200, "total": 1, "data": [
            {"bundle_version": "1.0", "external_identifier": "9", "size": "invalid"},
            {"bundle_version": "bad", "external_identifier": "../unsafe"}]}
        with patch.object(self.gui, "_http_get_json", return_value=data):
            rows = self.gui.api_fetch_history_local(123)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["external_id"], "9")
        self.assertEqual(rows[0]["size"], 0)

    def test_paused_download_does_not_launch_a_process(self):
        worker = self.gui.DownloadWorker("", {"id": "1", "out": "unused.ipa"})
        worker.pause()
        with patch.object(self.gui, "_ipatool_env") as environment, \
                patch.object(self.gui._ENGINE_SESSION, "launch") as launch:
            self.assertEqual(worker._stream(worker.task, []), ("paused", ""))
            environment.assert_not_called()
            launch.assert_not_called()

    def test_cancel_during_preparation_does_not_launch_a_process(self):
        worker = self.gui.DownloadWorker("", {"id": "1", "out": "unused.ipa"})
        with patch.object(self.gui, "_ipatool_env", side_effect=lambda **kw: worker.cancel() or {}), \
                patch.object(self.gui._ENGINE_SESSION, "launch") as launch:
            self.assertEqual(worker._stream(worker.task, []), ("cancelled", ""))
            launch.assert_not_called()

    def test_stream_error_stops_monitor_and_child_process(self):
        worker = self.gui.DownloadWorker("", {"id": "1", "out": "unused.ipa"})
        process = MagicMock()
        process.stdout.readline.side_effect = OSError("broken pipe")
        process.poll.return_value = None
        monitor = Mock()
        with patch.object(self.gui, "_ipatool_env", return_value={}), \
                patch.object(self.gui._ENGINE_SESSION, "launch", return_value=process), \
                patch.object(self.gui.threading, "Thread", return_value=monitor):
            with self.assertRaisesRegex(OSError, "broken pipe"):
                worker._stream(worker.task, [])
        process.kill.assert_called_once()
        process.stdout.close.assert_called_once()
        monitor.join.assert_called_once()
        self.assertIsNone(worker._proc)

    def test_stream_checks_real_child_output_and_ipa_before_success(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "result.ipa"
            task = {"id": "1", "out": str(path), "bundle": "com.test.app"}
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("Payload/App.app/Info.plist", plistlib.dumps({"CFBundleIdentifier": "com.test.app"}))
            command = [sys.executable, "-c", "print('component finished')"]
            with patch.object(self.gui, "_ipatool_env", return_value=os.environ.copy()), \
                    patch.object(self.gui, "_ipatool_command", return_value=command):
                valid = self.gui.DownloadWorker("", task)
                self.assertEqual(valid._stream(task, [])[0], "completed")
                path.write_bytes(b"not an IPA" * 200)
                invalid = self.gui.DownloadWorker("", task)
                status, reason = invalid._stream(task, [])
                self.assertEqual(status, "failed")
                self.assertIn("IPA", reason)

    def test_active_downloads_prevent_account_state_reset(self):
        parent = SimpleNamespace(_download_workers={"1": object()})
        with patch.object(self.dialog, "parent", return_value=parent), \
                patch.object(self.dialog, "_run_tool_async") as run:
            self.dialog._do_login()
            self.dialog._do_logout()
            run.assert_not_called()

    def test_search_cancellation_is_not_reported_as_an_error(self):
        worker = self.gui.SearchWorker("example")
        errors = []
        worker.signals.error.connect(errors.append)
        worker.stop()
        with patch.object(self.gui, "_build_opener") as opener:
            worker.run()
            opener.assert_not_called()
        self.assertFalse(errors)

    def test_history_cancellation_is_not_reported_as_an_error(self):
        worker = self.gui.HistoryWorker(123)
        errors = []
        worker.signals.error.connect(errors.append)
        worker.stop()
        with patch.object(self.gui, "_http_get_json") as query:
            worker.run()
            query.assert_not_called()
        self.assertFalse(errors)

    def test_exit_waits_for_running_workers_before_quitting_qt(self):
        worker = Mock()
        state = SimpleNamespace(_exit_workers=[worker], _finish_exit=Mock())
        with patch.object(self.gui.QTimer, "singleShot") as timer, \
                patch.object(self.gui.QApplication, "quit") as quit_app:
            worker.isRunning.return_value = True
            self.gui.TransparentMacWindow._finish_exit(state)
            quit_app.assert_not_called()
            timer.assert_called_once_with(100, state._finish_exit)
            worker.isRunning.return_value = False
            self.gui.TransparentMacWindow._finish_exit(state)
            quit_app.assert_called_once()

    def test_code_failure_does_not_start_another_login(self):
        with patch.object(self.dialog, "_run_tool_async") as run:
            self.dialog._on_login_done(1, '{"error":"Apple rejected the signed authentication request","success":false}', True)
            run.assert_not_called()
        self.assertEqual(self.dialog._login_phase, "waiting_code")

    def test_success_requires_info_confirmation(self):
        with patch.object(self.dialog, "_run_tool_async") as run:
            self.dialog._on_login_done(0, '{"success":true,"email":"test@example.invalid"}', True)
            self.assertEqual(run.call_args.args[0][:2], ["auth", "info"])

    def test_confirmation_failure_never_replays_password(self):
        with patch.object(self.dialog, "_run_tool_async") as run:
            self.dialog._on_login_verified(1, '{"error":"not logged in"}', True)
            run.assert_not_called()

    def test_success_ok_closes_settings_without_signing_out(self):
        def confirm(message):
            self.assertTrue(self.dialog.isVisible())
            self.assertFalse(self.dialog._closing)
            self.gui.QTimer.singleShot(0, message.findChild(self.gui.QPushButton).click)
            return self.gui.QDialog.exec(message)

        self.dialog.pwd_edit.setText("not-a-real-password")
        self.dialog._pending_pwd = "not-a-real-password"
        self.dialog.twofa_edit.setText("123456")
        self.dialog.show()
        with patch.object(self.gui.MacStyleMessageBox, "exec", new=confirm), \
                patch.object(self.gui, "_clear_runtime_auth") as clear_auth:
            self.dialog._on_login_verified(0, '{"success":true,"email":"test@example.invalid"}', True)
            clear_auth.assert_not_called()
        self.assertFalse(self.dialog.isVisible())
        self.assertEqual(self.dialog.result(), self.gui.QDialog.DialogCode.Accepted)
        self.assertTrue(self.dialog._closing)
        self.assertEqual(self.dialog.pwd_edit.text(), "")
        self.assertEqual(self.dialog.twofa_edit.text(), "")
        self.assertEqual(self.dialog._pending_pwd, "")

    def test_dismissed_success_notice_keeps_settings_open(self):
        self.dialog.show()
        self.dialog._on_login_verified(0, '{"success":true,"email":"test@example.invalid"}', False)
        self.assertTrue(self.dialog.isVisible())
        self.assertFalse(self.dialog._closing)

    def test_failed_confirmation_keeps_settings_open(self):
        self.dialog.show()
        self.dialog._on_login_verified(1, '{"error":"not logged in"}', True)
        self.assertTrue(self.dialog.isVisible())
        self.assertFalse(self.dialog._closing)

    def test_long_message_is_scrollable_with_visible_ok_button(self):
        message = self.gui.MacStyleMessageBox(message="Long authentication error. " * 500)
        message.show()
        self.app.processEvents()
        self.assertIsNotNone(message._scroll_host)
        self.assertGreater(message._scroll_host.verticalScrollBar().maximum(), 0)
        button = message.findChild(self.gui.QPushButton)
        self.assertLessEqual(button.mapTo(message, button.rect().bottomRight()).y(), message.height())
        message.reject()
        message.deleteLater()

    def test_busy_submit_is_ignored(self):
        self.dialog._login_busy = True
        with patch.object(self.dialog, "_run_tool_async") as run:
            self.dialog._do_login_with_2fa()
            run.assert_not_called()

    def test_official_cli_commands(self):
        args = self.gui._official_version_list_args(123, "com.test.app")
        self.assertEqual(args[0], "list-versions")
        self.assertIn("iphone", args)

    def test_custom_socks_proxy_never_starts_direct_http_or_engine(self):
        worker = self.gui.DownloadWorker("", {"id": "1", "out": "unused.ipa"})
        with patch.object(self.gui, "PROXY_MODE", "custom"), \
                patch.object(self.gui, "PROXY_CUSTOM", "socks5://name:secret@proxy.invalid:1080"), \
                patch.object(self.gui, "_build_opener", side_effect=AssertionError("unexpected HTTP route")) as opener, \
                patch.object(self.gui._ENGINE_SESSION, "environment") as environment, \
                patch.object(self.gui._ENGINE_SESSION, "clear_credentials") as clear, \
                patch.object(self.gui._ENGINE_SESSION, "execute") as execute, \
                patch.object(self.gui._ENGINE_SESSION, "launch") as launch:
            with self.assertRaisesRegex(ValueError, "SOCKS"):
                self.gui._http_get_bytes("https://example.invalid")
            for args in (["auth", "info"], ["auth", "login", "--password", "fixture"]):
                rc, message = self.gui.run_tool(args)
                self.assertEqual(rc, -3)
                self.assertIn("SOCKS", message)
                self.assertNotIn("secret", message)
            with self.assertRaisesRegex(ValueError, "SOCKS"):
                worker._stream(worker.task, [])
            for start in (opener, environment, clear, execute, launch):
                start.assert_not_called()

    def test_proxy_guard_preserves_custom_http_and_existing_auto_direct_routes(self):
        address = "http://proxy.invalid:8080"
        with patch.object(self.gui._ENGINE_SESSION, "environment", return_value={}) as environment, \
                patch.object(self.gui, "PROXY_CUSTOM", address), \
                patch.object(self.gui, "PROXY_MODE", "custom"):
            self.assertEqual(self.gui._http_route_candidates(), [address])
            self.gui._ipatool_env()
            environment.assert_called_once_with(address)
        with patch.object(self.gui._ENGINE_SESSION, "environment", return_value={}) as environment, \
                patch.object(self.gui, "PROXY_CUSTOM", "socks5://proxy.invalid:1080"), \
                patch.object(self.gui, "PROXY_MODE", "direct"):
            self.assertEqual(self.gui._http_route_candidates(), [""])
            self.gui._ipatool_env()
            environment.assert_called_once_with("")
        with patch.object(self.gui._ENGINE_SESSION, "environment", return_value={}) as environment, \
                patch.object(self.gui, "PROXY_MODE", "auto"), \
                patch.object(self.gui, "_candidate_proxies", return_value=["socks5://proxy.invalid:1080", ""]):
            self.assertEqual(self.gui._http_route_candidates(), [""])
            self.gui._ipatool_env(proxy="socks5://proxy.invalid:1080")
            environment.assert_called_once_with("")

    def test_auto_proxy_falls_back_to_direct_without_listeners(self):
        with patch.object(self.gui, "PROXY_MODE", "auto"), patch.object(self.gui, "_local_proxy_cache", None), \
                patch.object(self.gui, "_windows_system_proxy", return_value=""), \
                patch.object(self.gui, "_env_proxy", return_value=""), patch.object(self.gui.socket, "socket") as socket:
            socket.return_value.connect.side_effect = OSError("no listener")
            self.assertEqual(self.gui._candidate_proxies(), [""])
            self.assertEqual(self.gui._resolve_proxy(), "")
            self.assertEqual(socket.call_count, len(self.gui._LOCAL_PROXY_PORTS))

    def test_auto_proxy_finds_local_listener(self):
        def connect(address):
            if address != ("127.0.0.1", 7897):
                raise OSError("no listener")
        with patch.object(self.gui, "PROXY_MODE", "auto"), patch.object(self.gui, "_local_proxy_cache", None), \
                patch.object(self.gui, "_windows_system_proxy", return_value=""), \
                patch.object(self.gui, "_env_proxy", return_value=""), patch.object(self.gui.socket, "socket") as socket:
            socket.return_value.connect.side_effect = connect
            self.assertEqual(self.gui._resolve_proxy(), "http://127.0.0.1:7897")
            self.assertEqual(self.gui._candidate_proxies(), ["http://127.0.0.1:7897", ""])

    def test_password_login_entry_reaches_engine_in_auto_mode(self):
        def run_worker(args, callback, timeout=60, proxy=None):
            worker = self.gui.ToolWorker(args, timeout, proxy=proxy)
            worker.done.connect(callback)
            worker.run()
        self.dialog.email_edit.setText("integration-check@example.invalid")
        self.dialog.pwd_edit.setText("not-a-real-password")
        with patch.object(self.gui, "PROXY_MODE", "auto"), patch.object(self.gui, "_local_proxy_cache", None), \
                patch.object(self.gui, "APPLE_ID_SAVE", ""), \
                patch.object(self.gui, "_windows_system_proxy", return_value=""), \
                patch.object(self.gui, "_env_proxy", return_value=""), patch.object(self.gui.socket, "socket") as socket, \
                patch.object(self.dialog, "_run_tool_async", side_effect=run_worker), \
                patch.object(self.gui._ENGINE_SESSION, "execute", return_value=(0, '{"message":"2FA code is required"}')) as execute:
            socket.return_value.connect.side_effect = OSError("no listener")
            self.dialog._do_login()
            execute.assert_called_once()
            self.assertEqual(self.dialog._login_phase, "waiting_code")
            self.assertFalse(self.dialog._login_busy)

    def test_no_undefined_global_names_in_app(self):
        import builtins
        import symtable
        path = Path(self.gui.__file__)
        symbols = symtable.symtable(path.read_text(encoding="utf-8"), str(path), "exec")
        known = {s.get_name() for s in symbols.get_symbols()
                 if s.is_assigned() or s.is_imported() or s.is_namespace()}
        known.update(dir(builtins))
        known.update(("__file__", "__name__", "__package__", "__doc__", "__builtins__"))
        missing = set()
        def check(table):
            for symbol in table.get_symbols():
                if symbol.is_global() and symbol.is_referenced() and symbol.get_name() not in known:
                    missing.add(symbol.get_name())
            for child in table.get_children():
                check(child)
        check(symbols)
        self.assertEqual(missing, set())

    def test_code_is_never_retried_on_another_route(self):
        self.gui._set_login_challenge_proxy("http://127.0.0.1:7897")
        with patch.object(self.gui._ENGINE_SESSION, "execute", return_value=(1, '{"error":"connection reset"}')) as execute:
            self.gui.run_tool(["auth", "login", "--email", "test@example.invalid", "--password", "fake",
                               "--auth-code", "123456"], timeout=5)
            self.assertEqual(execute.call_count, 1)
            self.assertEqual(execute.call_args.args[1]["HTTPS_PROXY"], "http://127.0.0.1:7897")

    def test_password_sign_in_clears_old_credentials_and_cookies(self):
        with tempfile.TemporaryDirectory() as root:
            session = EngineSession(root)
            session.environment("")
            cookie = session.home / "state" / "ipatool" / "cookies"
            cookie.parent.mkdir(parents=True)
            cookie.write_text("old-cookie", encoding="utf-8")
            account = cookie.parent / "account"
            account.write_text("old-account", encoding="utf-8")
            asset = session.cache / "asset-kept"
            asset.touch()
            def execute(*args):
                self.assertFalse(cookie.exists())
                self.assertFalse(account.exists())
                self.assertTrue(asset.exists())
                return 0, '{"message":"2FA code is required"}'
            with patch.object(self.gui, "_ENGINE_SESSION", session), \
                    patch.object(session, "execute", side_effect=execute) as run:
                self.gui.run_tool(["auth", "login", "--email", "test@example.invalid", "--password", "fake"],
                                  timeout=5, proxy="")
                run.assert_called_once()

    def test_code_continuation_preserves_challenge_cookies(self):
        with tempfile.TemporaryDirectory() as root:
            session = EngineSession(root)
            session.environment("")
            cookie = session.home / "cookies"
            cookie.write_text("challenge-cookie", encoding="utf-8")
            anisette = session.home / "anisette-v4"
            anisette.write_text("current-provisioning-state", encoding="utf-8")
            with patch.object(self.gui, "_ENGINE_SESSION", session), \
                    patch.object(session, "clear_credentials", wraps=session.clear_credentials) as clear, \
                    patch.object(session, "execute", return_value=(0, '{"success":true,"email":"test@example.invalid"}')):
                self.gui.run_tool(["auth", "login", "--email", "test@example.invalid", "--password", "fake",
                                   "--auth-code", "123456"], timeout=5, proxy="")
                clear.assert_not_called()
                self.assertEqual(cookie.read_text(encoding="utf-8"), "challenge-cookie")
                self.assertEqual(anisette.read_text(encoding="utf-8"), "current-provisioning-state")

    def test_streaming_login_output_redacts_password_and_code(self):
        password, code = "private-password", "123456"
        def execute(*args, on_output=None):
            line = json.dumps({"message": f"status {password} {code}", "passwordToken": "secret-token"})
            on_output(line)
            return 1, line
        progress = []
        with patch.object(self.gui._ENGINE_SESSION, "execute", side_effect=execute):
            _, output = self.gui.run_tool(["auth", "login", "--email", "test@example.invalid",
                "--password", password, "--auth-code", code], timeout=5, proxy="", progress=progress.append)
        for text in [output, *progress]:
            for secret in (password, code, "secret-token"):
                self.assertNotIn(secret, text)

    def test_login_progress_is_escaped_and_ignored_after_completion(self):
        self.dialog._login_phase = "verifying_password"
        self.dialog._on_login_progress('{"message":"准备 <unsafe> & components"}')
        self.assertNotIn("ipatool", self.dialog.status_card.text().lower())
        self.assertIn("&lt;unsafe&gt;", self.dialog.status_card.text())
        self.dialog._login_phase = "idle"
        self.dialog.status_card.setText("signed in")
        self.dialog._on_login_progress('{"message":"late progress"}')
        self.assertEqual(self.dialog.status_card.text(), "signed in")

    def test_preparing_login_progress_is_localized_without_backend_version(self):
        with patch.object(self.gui, "LANGUAGE_MODE", "zh"):
            self.dialog._login_phase = "verifying_password"
            self.dialog._on_login_progress('{"message":"preparing authentication; the first login may take a few minutes"}')
            text = self.dialog.status_card.text()
            self.assertIn("正在准备安全认证", text)
            self.assertNotIn("preparing authentication", text)
            self.assertNotIn("ipatool", text.lower())

    def test_settings_dropdowns_use_vector_chevrons(self):
        for combo in self.dialog.findChildren(self.gui.QComboBox):
            self.assertIsInstance(combo, self.gui.ChevronComboBox)

    def test_first_login_allows_modern_runtime_initialization(self):
        with patch.object(self.dialog, "_run_tool_async") as run:
            self.dialog._run_login("test@example.invalid", "fake-password")
            self.assertEqual(run.call_args.kwargs["timeout"], 300)
            self.assertIn("--non-interactive", run.call_args.args[0])

    def test_apple_account_action_is_not_hidden_by_setup_message(self):
        output = ('{"message":"preparing authentication; the first login may take a few minutes"}\n'
                  '{"error":"Apple requires account review (Continue: https://account.apple.com/)"}')
        detail = self.gui._friendly_auth_error(output)
        self.assertNotIn("preparing authentication", detail)
        self.assertIn("https://account.apple.com/", detail)
        self.assertFalse(self.gui._auth_result(1, output)[1])

    def test_password_sign_in_stops_if_state_cleanup_fails(self):
        with patch.object(self.gui._ENGINE_SESSION, "clear_credentials", side_effect=OSError("locked")), \
                patch.object(self.gui._ENGINE_SESSION, "execute") as execute:
            rc, _ = self.gui.run_tool(["auth", "login", "--email", "test@example.invalid", "--password", "fake"],
                                      timeout=5, proxy="")
            self.assertEqual(rc, -3)
            execute.assert_not_called()

    def test_version_metadata_uses_same_id(self):
        responses = [(0, '{"success":true,"externalVersionIdentifiers":["100"]}'),
                     (0, '{"success":true,"externalVersionID":"100","displayVersion":"8.0","releaseDate":"2026-10-10T00:00:00Z"}')]
        with patch.object(self.gui, "run_tool", side_effect=responses) as run, patch.object(self.gui, "api_fetch_history_local", return_value=[]):
            rows = self.gui.api_fetch_history_apple(123, "com.test.app")
        self.assertEqual(rows[0]["version"], "8.0")
        self.assertEqual(run.call_args_list[1].args[0][0], "get-version-metadata")

    def test_paid_app_never_auto_purchased(self):
        with patch.object(self.gui, "run_tool", return_value=(1, '{"error":"license is required"}')) as run, patch.object(self.gui, "api_fetch_history_local", return_value=[]):
            self.gui.api_fetch_history_apple(123, "com.test.app", allow_auto_purchase=False)
            self.assertEqual(run.call_count, 1)

    def test_history_failure_never_acquires_even_with_legacy_flag(self):
        for flag in (False, True):
            with self.subTest(legacy_flag=flag), patch.object(self.gui, "run_tool", return_value=(1, '{"error":"license is required"}')) as run, patch.object(self.gui, "api_fetch_history_local", return_value=[]):
                self.gui.api_fetch_history_apple(123, "com.test.app", allow_auto_purchase=flag)
                self.assertEqual([call.args[0][0] for call in run.call_args_list], ["list-versions"])

    def test_download_constructs_only_no_acquire_command(self):
        with tempfile.TemporaryDirectory() as folder:
            q = {"id":"fixture", "out":str(Path(folder)/"target.ipa"), "bundle":"example.fixture", "app_id":1, "version_id":2}
            w = self.gui.DownloadWorker("", q)
            with patch.object(w,"_stream",return_value=("failed","fixture")) as run:
                w.run()
            args = run.call_args.args[1]
            self.assertEqual(args[0],"download")
            self.assertNotIn("--purchase",args)

    def test_diagnostics_hide_phone_email_token_and_name(self):
        raw = '{"email":"+1 202-555-0123","name":"Example","passwordToken":"dummy-token"} person@example.invalid 13812345678'
        out = self.gui._log_output(raw)
        for term in ("202-555","Example","dummy-token","person@","13812345678"):
            self.assertNotIn(term, out)
        self.assertIn("App Store", self.gui._friendly_auth_error("manual App Store terms review required"))

    def test_busy_password_submit_does_not_change_pending_credentials(self):
        self.dialog._login_busy = True
        self.dialog._pending_pwd = "first"
        self.dialog.pwd_edit.setText("second")
        self.dialog._do_login()
        self.assertEqual(self.dialog._pending_pwd, "first")

    def test_settings_layout_with_code(self):
        self.dialog.twofa_row_widget.setVisible(True)
        self.dialog.status_card.setText(self.gui.tr("twofa_status_html"))
        self.dialog.show()
        self.app.processEvents()
        # QLabel.sizeHint() uses a preferred width, not the width supplied by
        # the scroll area. Font fallback on CI can make that hint much taller.
        self.assertGreaterEqual(self.dialog.status_card.height(),
                                self.dialog.status_card.heightForWidth(self.dialog.status_card.width()))

    def test_version_footer_only_displays_application_version(self):
        for language in ("zh", "en"):
            with patch.object(self.gui, "LANGUAGE_MODE", language):
                text = self.gui.tr("software_version")
                self.assertIn(self.gui.APP_VERSION, text)
                self.assertNotIn("ipatool", text.lower())

    def test_startup_repository_link_is_not_clipped(self):
        for language in ("zh", "en"):
            with self.subTest(language=language), patch.object(self.gui, "LANGUAGE_MODE", language):
                box = self.gui.MacStyleMessageBox(message=self.gui.startup_login_message(), rich_message=True)
                box.show()
                self.app.processEvents()
                label = box.message_label
                self.assertIn(self.gui.STARTUP_REPO_URL, label.text())
                self.assertTrue(label.openExternalLinks())
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                button = box.findChild(self.gui.QPushButton)
                self.assertGreater(button.geometry().top(), label.geometry().bottom())
                self.assertLessEqual(button.geometry().bottom(), box.height())
                box.reject()
                box.deleteLater()

    def test_long_status_text_is_fully_reachable_by_scrolling(self):
        self.dialog.twofa_row_widget.setVisible(True)
        self.dialog.status_card.setText("Long authentication failure. " * 300)
        self.dialog.show()
        self.app.processEvents()
        label = self.dialog.status_card
        scroll = self.dialog.status_scroll
        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        self.assertGreaterEqual(scroll.verticalScrollBar().maximum(),
                                label.height() - scroll.viewport().height())
        self.assertLessEqual(self.dialog.twofa_row_widget.geometry().bottom(), self.dialog.height())
        self.dialog.hide()


if __name__ == "__main__":
    unittest.main()
