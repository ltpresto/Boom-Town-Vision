"""Build the Windows installer with PyInstaller and Inno Setup 6."""

import hashlib
import importlib.metadata
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import requests

from app_version import VERSION


ROOT = Path(__file__).resolve().parent
TESSERACT_URL = (
    "https://github.com/UB-Mannheim/tesseract/releases/download/v5.4.0.20240606/"
    "tesseract-ocr-w64-setup-5.4.0.20240606.exe"
)
TESSERACT_SHA256 = "c885fff6998e0608ba4bb8ab51436e1c6775c2bafc2559a19b423e18678b60c9"


def copy_dependency_notices():
    destination = ROOT / "dist" / "BoomTownVision" / "third-party-notices"
    for distribution in importlib.metadata.distributions():
        name = distribution.metadata["Name"]
        for item in distribution.files or ():
            parts = item.parts
            info_index = next(
                (index for index, part in enumerate(parts) if part.endswith(".dist-info")),
                None,
            )
            if info_index is None:
                continue
            relative = Path(*parts[info_index + 1:])
            if not relative.parts:
                continue
            filename = relative.name.lower()
            if not (relative.parts[0] == "licenses" or
                    filename.startswith(("license", "copying", "notice", "authors"))):
                continue
            target = destination / name / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(distribution.locate_file(item), target)
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if not python_license.is_file():
        raise RuntimeError(f"Python runtime license not found: {python_license}")
    (destination / "Python").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(python_license, destination / "Python" / "LICENSE.txt")


def main():
    candidates = [
        Path(os.environ["ProgramFiles(x86)"]) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    ]
    iscc = next((path for path in candidates if path.is_file()), None)
    if iscc is None:
        raise RuntimeError("Install Inno Setup 6 before building the installer.")

    build_dir = ROOT / "build"
    build_dir.mkdir(exist_ok=True)
    installer = build_dir / "tesseract-setup.exe"
    if not installer.exists():
        print("Downloading the official Tesseract installer...", flush=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=build_dir, delete=False) as output:
                temporary = Path(output.name)
                with requests.get(TESSERACT_URL, stream=True, timeout=(10, 120)) as response:
                    response.raise_for_status()
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        output.write(chunk)
            with temporary.open("rb") as source:
                digest = hashlib.file_digest(source, "sha256").hexdigest()
            if digest != TESSERACT_SHA256:
                raise RuntimeError("Downloaded Tesseract installer failed the checksum check.")
            temporary.replace(installer)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    with installer.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != TESSERACT_SHA256:
        raise RuntimeError(f"Tesseract installer checksum mismatch: {installer}")

    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir",
         "--name", "BoomTownVision",
         "--add-data", "riftbound.json;.", "--add-data", "models;models", "app_launcher.py"],
        cwd=ROOT, check=True,
    )
    copy_dependency_notices()
    subprocess.run([str(iscc), f"/DAppVersion={VERSION}", "installer.iss"], cwd=ROOT, check=True)
    print(f"Installer created: {ROOT / 'installer-output' / 'BoomTownVision-Setup.exe'}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, requests.RequestException, subprocess.CalledProcessError) as error:
        print(f"Build failed: {error}", file=sys.stderr)
        sys.exit(1)
