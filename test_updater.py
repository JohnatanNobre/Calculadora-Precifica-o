import hashlib
import json
import unittest
from io import BytesIO
from unittest.mock import patch

from updater import UpdateError, UpdateRelease, download_update, find_update


class UpdateClientTests(unittest.TestCase):
    def test_finds_newer_release_and_expected_assets(self) -> None:
        response_data = {
            "tag_name": "v1.2.0",
            "assets": [
                {
                    "name": "ForjaNobre3D-Setup-1.2.0.exe",
                    "browser_download_url": (
                        "https://github.com/JohnatanNobre/"
                        "Calculadora-Precifica-o/releases/download/v1.2.0/"
                        "ForjaNobre3D-Setup-1.2.0.exe"
                    ),
                    "size": 120,
                },
                {
                    "name": "ForjaNobre3D-Setup-1.2.0.exe.sha256",
                    "browser_download_url": (
                        "https://github.com/JohnatanNobre/"
                        "Calculadora-Precifica-o/releases/download/v1.2.0/"
                        "ForjaNobre3D-Setup-1.2.0.exe.sha256"
                    ),
                    "size": 90,
                },
            ],
        }
        with patch(
            "updater.urlopen",
            return_value=BytesIO(json.dumps(response_data).encode("utf-8")),
        ):
            release = find_update("1.1.0")

        self.assertIsNotNone(release)
        assert release is not None
        self.assertEqual(release.version, "1.2.0")
        self.assertEqual(release.installer_size, 120)

    def test_returns_no_update_for_same_version(self) -> None:
        with patch(
            "updater.urlopen",
            return_value=BytesIO(b'{"tag_name":"v1.0.0"}'),
        ) as open_url, patch("updater._create_ssl_context") as create_ssl_context:
            self.assertIsNone(find_update("1.0.0"))

        self.assertEqual(
            open_url.call_args.args[0].full_url,
            "https://api.github.com/repos/"
            "JohnatanNobre/Calculadora-Precifica-o/releases/latest",
        )
        self.assertIs(
            open_url.call_args.kwargs["context"],
            create_ssl_context.return_value,
        )

    def test_rejects_assets_from_non_github_origins(self) -> None:
        response_data = {
            "tag_name": "v1.1.0",
            "assets": [
                {
                    "name": "ForjaNobre3D-Setup-1.1.0.exe",
                    "browser_download_url": "https://example.com/installer.exe",
                    "size": 120,
                },
                {
                    "name": "ForjaNobre3D-Setup-1.1.0.exe.sha256",
                    "browser_download_url": (
                        "https://github.com/JohnatanNobre/"
                        "Calculadora-Precifica-o/releases/download/v1.1.0/"
                        "installer.exe.sha256"
                    ),
                    "size": 90,
                },
            ],
        }
        with patch(
            "updater.urlopen",
            return_value=BytesIO(json.dumps(response_data).encode("utf-8")),
        ):
            with self.assertRaisesRegex(UpdateError, "origem não confiável"):
                find_update("1.0.0")

    def test_downloads_only_installer_matching_published_checksum(self) -> None:
        installer = b"installer contents"
        checksum = hashlib.sha256(installer).hexdigest()
        release = UpdateRelease(
            version="1.1.0",
            version_tuple=(1, 1, 0),
            installer_url=(
                "https://github.com/JohnatanNobre/"
                "Calculadora-Precifica-o/releases/download/v1.1.0/"
                "ForjaNobre3D-Setup-1.1.0.exe"
            ),
            checksum_url=(
                "https://github.com/JohnatanNobre/"
                "Calculadora-Precifica-o/releases/download/v1.1.0/"
                "ForjaNobre3D-Setup-1.1.0.exe.sha256"
            ),
            installer_size=len(installer),
        )
        with patch(
            "updater.urlopen",
            side_effect=[
                BytesIO(f"{checksum} *installer.exe".encode("ascii")),
                BytesIO(installer),
            ],
        ) as open_url, patch("updater._create_ssl_context") as create_ssl_context:
            installer_path = download_update(release)

        try:
            self.assertEqual(installer_path.read_bytes(), installer)
            self.assertEqual(open_url.call_count, 2)
            self.assertTrue(
                all(
                    call.kwargs["context"] is create_ssl_context.return_value
                    for call in open_url.call_args_list
                )
            )
        finally:
            installer_path.unlink(missing_ok=True)

    def test_rejects_installer_with_mismatched_checksum(self) -> None:
        installer = b"modified installer"
        release = UpdateRelease(
            version="1.1.0",
            version_tuple=(1, 1, 0),
            installer_url=(
                "https://github.com/JohnatanNobre/"
                "Calculadora-Precifica-o/releases/download/v1.1.0/"
                "ForjaNobre3D-Setup-1.1.0.exe"
            ),
            checksum_url=(
                "https://github.com/JohnatanNobre/"
                "Calculadora-Precifica-o/releases/download/v1.1.0/"
                "ForjaNobre3D-Setup-1.1.0.exe.sha256"
            ),
            installer_size=len(installer),
        )
        with patch(
            "updater.urlopen",
            side_effect=[
                BytesIO(b"0" * 64),
                BytesIO(installer),
            ],
        ):
            with self.assertRaisesRegex(UpdateError, "integridade"):
                download_update(release)


if __name__ == "__main__":
    unittest.main()
