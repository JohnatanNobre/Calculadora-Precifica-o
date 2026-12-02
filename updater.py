from __future__ import annotations

import hashlib
import json
import os
import re
import ssl
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


REPOSITORY = "JohnatanNobre/Calculadora-Precifica-o"
LATEST_RELEASE_URL = (
    f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
)
MAX_INSTALLER_SIZE = 500 * 1024 * 1024
MAX_CHECKSUM_SIZE = 1024


class UpdateError(RuntimeError):
    pass


def _create_ssl_context() -> ssl.SSLContext:
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


@dataclass(frozen=True)
class UpdateRelease:
    version: str
    version_tuple: tuple[int, int, int]
    installer_url: str
    checksum_url: str
    installer_size: int


def _parse_version(version: object) -> tuple[str, tuple[int, int, int]]:
    if not isinstance(version, str):
        raise UpdateError("A versão publicada não é válida.")
    match = re.fullmatch(r"v?(\d{1,9})\.(\d{1,9})\.(\d{1,9})", version.strip())
    if match is None:
        raise UpdateError(
            "A versão deve seguir o formato vMAJOR.MINOR.PATCH."
        )
    normalized = ".".join(match.groups())
    return normalized, tuple(int(part) for part in match.groups())


def _github_asset_url(asset: object) -> str:
    if not isinstance(asset, dict):
        raise UpdateError("Os arquivos da atualização estão inválidos.")
    url = asset.get("browser_download_url")
    if not isinstance(url, str):
        raise UpdateError("A URL de download da atualização está inválida.")
    try:
        parsed_url = urlparse(url)
    except ValueError as error:
        raise UpdateError("A URL de download da atualização está inválida.") from error
    if (
        parsed_url.scheme != "https"
        or parsed_url.hostname != "github.com"
        or not parsed_url.path.startswith(f"/{REPOSITORY}/releases/download/")
    ):
        raise UpdateError("A atualização veio de uma origem não confiável.")
    return url


def _request_bytes(url: str, max_size: int) -> bytes:
    request = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "ForjaNobre3D-Updater",
        },
    )
    try:
        with urlopen(
            request,
            timeout=20,
            context=_create_ssl_context(),
        ) as response:
            content = response.read(max_size + 1)
    except (OSError, URLError, TimeoutError) as error:
        raise UpdateError(f"Não foi possível acessar {url}: {error}") from error
    if len(content) > max_size:
        raise UpdateError("O arquivo recebido excede o tamanho permitido.")
    return content


def find_update(current_version: str) -> UpdateRelease | None:
    _, current_version_tuple = _parse_version(current_version)
    response = _request_bytes(LATEST_RELEASE_URL, 1024 * 1024)
    try:
        release_data = json.loads(response)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise UpdateError("A resposta do servidor de atualizações é inválida.") from error
    if not isinstance(release_data, dict):
        raise UpdateError("Os dados da atualização estão inválidos.")

    version, version_tuple = _parse_version(release_data.get("tag_name"))
    if version_tuple <= current_version_tuple:
        return None

    assets = release_data.get("assets")
    if not isinstance(assets, list):
        raise UpdateError("A release não contém uma lista de arquivos.")
    installer_name = f"ForjaNobre3D-Setup-{version}.exe"
    installer_asset = next(
        (
            asset
            for asset in assets
            if isinstance(asset, dict) and asset.get("name") == installer_name
        ),
        None,
    )
    checksum_asset = next(
        (
            asset
            for asset in assets
            if isinstance(asset, dict)
            and asset.get("name") == f"{installer_name}.sha256"
        ),
        None,
    )
    if installer_asset is None or checksum_asset is None:
        raise UpdateError("A release não contém o instalador e seu checksum.")

    installer_size = installer_asset.get("size")
    checksum_size = checksum_asset.get("size")
    if (
        not isinstance(installer_size, int)
        or isinstance(installer_size, bool)
        or installer_size <= 0
        or installer_size > MAX_INSTALLER_SIZE
        or not isinstance(checksum_size, int)
        or isinstance(checksum_size, bool)
        or checksum_size <= 0
        or checksum_size > MAX_CHECKSUM_SIZE
    ):
        raise UpdateError("O tamanho dos arquivos publicados é inválido.")

    return UpdateRelease(
        version=version,
        version_tuple=version_tuple,
        installer_url=_github_asset_url(installer_asset),
        checksum_url=_github_asset_url(checksum_asset),
        installer_size=installer_size,
    )


def download_update(release: UpdateRelease) -> Path:
    checksum_content = _request_bytes(release.checksum_url, MAX_CHECKSUM_SIZE)
    try:
        expected_hash = checksum_content.decode("ascii").strip().split()[0]
    except (UnicodeDecodeError, IndexError) as error:
        raise UpdateError("O checksum publicado está inválido.") from error
    if re.fullmatch(r"[a-fA-F0-9]{64}", expected_hash) is None:
        raise UpdateError("O checksum publicado está inválido.")

    request = Request(
        release.installer_url,
        headers={"User-Agent": "ForjaNobre3D-Updater"},
    )
    file_descriptor, temporary_path = tempfile.mkstemp(
        prefix=f"ForjaNobre3D-{release.version}-",
        suffix=".exe",
    )
    installer_path = Path(temporary_path)
    complete = False
    try:
        digest = hashlib.sha256()
        downloaded_size = 0
        try:
            with os.fdopen(file_descriptor, "wb") as installer_file:
                with urlopen(
                    request,
                    timeout=30,
                    context=_create_ssl_context(),
                ) as response:
                    while chunk := response.read(1024 * 1024):
                        downloaded_size += len(chunk)
                        if downloaded_size > release.installer_size:
                            raise UpdateError(
                                "O instalador baixado excede o tamanho publicado."
                            )
                        installer_file.write(chunk)
                        digest.update(chunk)
        except (OSError, URLError, TimeoutError) as error:
            raise UpdateError(f"Não foi possível baixar a atualização: {error}") from error
        if downloaded_size != release.installer_size:
            raise UpdateError("O tamanho do instalador baixado não corresponde.")
        if digest.hexdigest().casefold() != expected_hash.casefold():
            raise UpdateError("A verificação de integridade do instalador falhou.")
        complete = True
        return installer_path
    finally:
        if not complete:
            installer_path.unlink(missing_ok=True)
