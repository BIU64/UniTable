#!/usr/bin/env python3
"""Build a standalone, no-Python-required UniTable package using PyInstaller.

Usage (build time only; runtime UniTable remains zero-dependency):
    python3 -m pip install pyinstaller
    python3 scripts/build_standalone.py --smoke-test
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import platform
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent


def read_project_version() -> str:
    pyproject = ROOT_DIR / "pyproject.toml"
    if pyproject.is_file():
        m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject.read_text(encoding="utf-8"), re.MULTILINE)
        if m:
            return m.group(1).strip()
    return "0.0.0"


def detect_platform_tag() -> str:
    sys_name = sys.platform.lower()
    machine = platform.machine().lower()
    if sys_name == "darwin":
        arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
        return f"macos-{arch}"
    if sys_name == "win32":
        arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
        return f"windows-{arch}"
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    return f"linux-{arch}"


def build_first_run_notice(version: str, platform_tag: str) -> str:
    return (
        f"UniTable Standalone Package (v{version} - {platform_tag})\n"
        "=========================================================\n\n"
        "No Python installation is required.\n"
        "Your local data is stored in: ~/UniTableData (Windows: %USERPROFILE%\\UniTableData)\n\n"
        "How to Start:\n"
        "- Windows: Double-click UniTable.exe.\n"
        "- macOS:   Double-click Start-UniTable.command (or run ./UniTable in Terminal).\n"
        "- Linux:   Run ./start-unitable.sh (or ./UniTable).\n\n"
        "UniTable opens http://127.0.0.1:8768 automatically in your default browser.\n"
        "Keep the console window open while using UniTable; close it or press Ctrl+C to stop.\n\n"
        "First-Time Launch Notice (Unsigned Community Build):\n"
        "This community build is not yet signed with a paid Apple or Windows code-signing\n"
        "certificate, so your OS may show a one-time security warning on the first launch:\n\n"
        "- macOS:\n"
        "  If macOS blocks the extracted folder with 'cannot be verified' or 'unidentified developer':\n"
        "  Open Terminal in this folder and run:\n"
        "      xattr -dr com.apple.quarantine .\n"
        "  Then double-click Start-UniTable.command again.\n\n"
        "- Windows:\n"
        "  If Windows SmartScreen shows 'Windows protected your PC':\n"
        "  Click 'More info' -> 'Run anyway'.\n\n"
        "Project & Source Code:\n"
        "  https://github.com/BIU64/UniTable\n"
    )


def write_platform_launchers(bundle_dir: pathlib.Path, version: str, platform_tag: str) -> None:
    (bundle_dir / "FIRST_RUN.txt").write_text(build_first_run_notice(version, platform_tag), encoding="utf-8")
    for legal_name in ("LICENSE", "NOTICE"):
        legal_src = ROOT_DIR / legal_name
        if legal_src.is_file():
            shutil.copy2(legal_src, bundle_dir / legal_name)

    if sys.platform == "darwin":
        cmd = bundle_dir / "Start-UniTable.command"
        cmd.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            'SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"\n'
            'exec "$SCRIPT_DIR/UniTable" "$@"\n',
            encoding="utf-8",
        )
        os.chmod(cmd, 0o755)
    elif sys.platform.startswith("linux"):
        sh = bundle_dir / "start-unitable.sh"
        sh.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            'SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"\n'
            'exec "$SCRIPT_DIR/UniTable" "$@"\n',
            encoding="utf-8",
        )
        os.chmod(sh, 0o755)


def smoke_test_bundle(executable: pathlib.Path) -> None:
    """Launch the built standalone executable on an ephemeral port and verify HTTP + bootstrap health."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    with tempfile.TemporaryDirectory(prefix="unitable_smoke_") as td:
        data_dir = pathlib.Path(td) / "data"
        proc = subprocess.Popen(
            [
                str(executable),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--data-dir",
                str(data_dir),
                "--skip-boot-scan",
                "--no-open",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.time() + 30.0
        last_err = ""
        try:
            while time.time() < deadline:
                if proc.poll() is not None:
                    out = proc.stdout.read() if proc.stdout else ""
                    raise RuntimeError(f"Standalone binary exited early with code {proc.returncode}:\n{out}")
                try:
                    with opener.open(f"http://127.0.0.1:{port}/api/bootstrap", timeout=2.0) as resp:
                        if resp.status == 200:
                            payload = json.loads(resp.read().decode("utf-8"))
                            if payload.get("ok") is True and isinstance(payload.get("softwares"), list):
                                break
                except Exception as exc:
                    last_err = str(exc)
                time.sleep(0.4)
            else:
                raise RuntimeError(f"Timed out waiting for standalone server on port {port}: {last_err}")

            # Verify static web shell and stylesheet are bundled and served cleanly
            for asset in ("/", "/styles.css", "/app.js", "/i18n.js"):
                with opener.open(f"http://127.0.0.1:{port}{asset}", timeout=5.0) as resp:
                    body = resp.read()
                    if resp.status != 200 or len(body) < 100:
                        raise RuntimeError(f"Asset {asset} failed smoke check (status={resp.status}, bytes={len(body)})")
            print(f"[build] Smoke test passed cleanly on http://127.0.0.1:{port}")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()


def create_zip_archive(bundle_dir: pathlib.Path, archive_path: pathlib.Path) -> pathlib.Path:
    """Create a zip archive rooted at `<bundle_dir.name>/...`, preserving POSIX executable bits."""
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    if archive_path.exists():
        archive_path.unlink()
    base_parent = bundle_dir.parent
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(bundle_dir.rglob("*")):
            rel = item.relative_to(base_parent).as_posix()
            if item.is_dir():
                continue
            st = item.stat()
            zi = zipfile.ZipInfo(rel, date_time=time.localtime(st.st_mtime)[:6])
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = (stat.S_IFREG | stat.S_IMODE(st.st_mode)) << 16
            with item.open("rb") as fh:
                zf.writestr(zi, fh.read())
    return archive_path


def write_sha256_file(archive_path: pathlib.Path) -> pathlib.Path:
    h = hashlib.sha256()
    with archive_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    digest = h.hexdigest()
    sha_path = pathlib.Path(f"{archive_path}.sha256")
    sha_path.write_text(f"{digest}  {archive_path.name}\n", encoding="utf-8")
    print(f"[build] SHA256: {digest}  {archive_path.name}")
    return sha_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone UniTable release package")
    parser.add_argument("--version", default="", help="Override package version tag (e.g. 1.1.0 or v1.1.0)")
    parser.add_argument("--output-dir", default=str(ROOT_DIR / "dist"), help="Directory for built bundle and zip")
    parser.add_argument("--smoke-test", action="store_true", help="Boot the built binary and verify HTTP endpoints")
    args = parser.parse_args(argv)

    raw_ver = (args.version or read_project_version()).strip().lstrip("v")
    version = raw_ver or "0.0.0"
    platform_tag = detect_platform_tag()
    dist_dir = pathlib.Path(args.output_dir).expanduser().resolve()
    work_dir = ROOT_DIR / "build" / "pyinstaller"
    spec_dir = ROOT_DIR / "build" / "spec"
    work_dir.mkdir(parents=True, exist_ok=True)
    spec_dir.mkdir(parents=True, exist_ok=True)
    dist_dir.mkdir(parents=True, exist_ok=True)

    bundle_dir = dist_dir / "UniTable"
    if bundle_dir.exists():
        shutil.rmtree(bundle_dir)

    sep = ";" if sys.platform == "win32" else ":"
    pyi_cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--console",
        "--contents-directory",
        "_internal",
        "--name",
        "UniTable",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(spec_dir),
        "--add-data",
        f"{ROOT_DIR / 'web'}{sep}web",
        "--add-data",
        f"{ROOT_DIR / 'unitable' / 'data' / 'model_eval_baseline.json'}{sep}unitable/data",
        "--collect-submodules",
        "unitable",
        str(ROOT_DIR / "server.py"),
    ]
    print(f"[build] Running PyInstaller for UniTable v{version} ({platform_tag})...")
    subprocess.run(pyi_cmd, cwd=str(ROOT_DIR), check=True)

    exe_name = "UniTable.exe" if sys.platform == "win32" else "UniTable"
    executable = bundle_dir / exe_name
    if not executable.is_file():
        raise FileNotFoundError(f"Expected built executable not found: {executable}")

    write_platform_launchers(bundle_dir, version, platform_tag)

    if args.smoke_test:
        smoke_test_bundle(executable)

    archive_name = f"UniTable-v{version}-{platform_tag}.zip"
    archive_path = dist_dir / archive_name
    create_zip_archive(bundle_dir, archive_path)
    write_sha256_file(archive_path)
    size_mb = archive_path.stat().st_size / (1024 * 1024)
    print(f"[build] Created standalone package: {archive_path} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
