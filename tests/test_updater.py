import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import updater


def release(version="99.0.0", content=b"installer"):
    return {
        "tag_name": f"v{version}",
        "assets": [{
            "name": updater.ASSET_NAME,
            "state": "uploaded",
            "size": len(content),
            "digest": "sha256:" + hashlib.sha256(content).hexdigest(),
            "browser_download_url": (
                f"https://github.com/{updater.REPOSITORY}/releases/download/"
                f"v{version}/{updater.ASSET_NAME}"
            ),
        }],
    }


def response(data=None, chunks=(), redirect=None):
    result = MagicMock()
    result.json.return_value = data
    result.is_redirect = redirect is not None
    result.headers = {"Location": redirect} if redirect else {}
    result.iter_content.return_value = iter(chunks)
    result.__enter__.return_value = result
    return result


class UpdaterTests(unittest.TestCase):
    def test_detects_newer_version_and_ignores_existing_or_older_version(self):
        for version in ("1.1.0", "1.0.0"):
            with self.subTest(version=version), \
                 patch("updater.requests.get", return_value=response(release(version))):
                self.assertIsNone(updater.latest_update())
        with patch("updater.requests.get", return_value=response(release())):
            update = updater.latest_update()
        self.assertEqual(update["version"], "99.0.0")
        self.assertEqual(update["size"], len(b"installer"))

    def test_rejects_missing_checksum_and_untrusted_asset(self):
        for field, value in (("digest", None), ("browser_download_url", "https://example.com/a")):
            data = release()
            data["assets"][0][field] = value
            with self.subTest(field=field), \
                 patch("updater.requests.get", return_value=response(data)):
                with self.assertRaises(ValueError):
                    updater.latest_update()

    def test_download_verifies_checksum_and_rejects_untrusted_redirect(self):
        with patch("updater.requests.get", return_value=response(release())):
            update = updater.latest_update()
        with tempfile.TemporaryDirectory() as directory:
            with patch("updater.requests.Session") as session:
                session.return_value.__enter__.return_value.get.return_value = response(
                    chunks=[b"installer"]
                )
                path = updater.download_update(update, directory)
            self.assertEqual(path.read_bytes(), b"installer")
            with patch("updater.requests.Session") as session:
                session.return_value.__enter__.return_value.get.return_value = response(
                    chunks=[b"tampered!"]
                )
                with self.assertRaisesRegex(ValueError, "integrity"):
                    updater.download_update(update, directory)
            self.assertEqual(path.read_bytes(), b"installer")
            self.assertEqual(list(Path(directory).iterdir()), [path])
            with patch("updater.requests.Session") as session:
                session.return_value.__enter__.return_value.get.return_value = response(
                    redirect="https://example.com/installer.exe"
                )
                with self.assertRaisesRegex(ValueError, "untrusted"):
                    updater.download_update(update, directory)
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_update_requires_user_confirmation_before_download(self):
        with patch("sys.frozen", True, create=True), \
             patch("updater.latest_update", return_value={"version": "99.0.0"}), \
             patch("updater.update_screen", side_effect=[None, ord("n")]), \
             patch("updater.download_update") as download:
            self.assertFalse(updater.check_for_updates("test"))
        download.assert_not_called()

    def test_approved_update_closes_scanner_only_after_installer_starts(self):
        update = {"version": "99.0.0"}
        path = Path("update.exe")
        with patch("sys.frozen", True, create=True), \
             patch("updater.latest_update", return_value=update), \
             patch("updater.update_screen", side_effect=[None, ord("y"), None, None]), \
             patch("updater.download_update", return_value=path), \
             patch("updater.launch_update") as launch:
            self.assertTrue(updater.check_for_updates("test"))
        launch.assert_called_once_with(path)

    def test_installer_is_started_unelevated_and_signals_approval(self):
        process = MagicMock()

        def start(args):
            signal = Path(args[-1].split("=", 1)[1])
            signal.write_bytes(b"approved")
            return process

        with patch("updater.subprocess.Popen", side_effect=start) as popen:
            updater.launch_update(Path("update.exe"))
        args = popen.call_args.args[0]
        self.assertEqual(args[:4], ["update.exe", "/SILENT", "/NORESTART", "/CLOSEAPPLICATIONS"])
        self.assertTrue(args[4].startswith("/BOOMTOWNUPDATE="))
        self.assertFalse(Path(args[4].split("=", 1)[1]).exists())

    def test_declined_approval_leaves_the_scanner_open(self):
        process = MagicMock()
        process.poll.return_value = 5
        with patch("updater.subprocess.Popen", return_value=process):
            with self.assertRaisesRegex(OSError, "approval was declined"):
                updater.launch_update(Path("update.exe"))

    def test_installer_approval_is_waited_for(self):
        process = MagicMock()
        process.poll.return_value = None
        signal_path = None

        def start(args):
            nonlocal signal_path
            signal_path = Path(args[-1].split("=", 1)[1])
            return process

        def approve(_):
            signal_path.write_bytes(b"approved")

        with patch("updater.subprocess.Popen", side_effect=start), \
             patch("updater.cv2.waitKey", side_effect=approve) as wait:
            updater.launch_update(Path("update.exe"))
        wait.assert_called_once()

    def test_failed_install_keeps_scanner_open_and_reports_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "update.exe"
            path.write_bytes(b"installer")
            with patch("sys.frozen", True, create=True), \
                 patch("updater.latest_update", return_value={"version": "99.0.0"}), \
                 patch("updater.update_screen", side_effect=[None, ord("y"), None, None, None]) as screen, \
                 patch("updater.download_update", return_value=path), \
                 patch("updater.launch_update", side_effect=OSError("approval denied")):
                self.assertFalse(updater.check_for_updates("test"))
            self.assertFalse(path.exists())
            self.assertIn("Update failed", screen.call_args.args[1][0])


if __name__ == "__main__":
    unittest.main()
