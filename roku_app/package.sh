#!/usr/bin/env bash
# Builds the sideloadable Roku ZIP from the runtime files only.
set -euo pipefail
cd "$(dirname "$0")"

ZIP="Spotify-Clone-Roku.zip"
RUN_CHECKS=0
if [ "${1:-}" = "--check" ]; then
    RUN_CHECKS=1
fi

echo "== Validating Roku project =="
python3 tests/validate.py

if command -v npx >/dev/null 2>&1; then
    echo "== Running BrightScript helper tests =="
    bash tests/run_logic_tests.sh
else
    echo "WARN: npx not found; skipped BrightScript helper tests"
fi

echo "== Building $ZIP =="
rm -f "$ZIP"

python3 - "$ZIP" <<'PY'
import os
import sys
import zipfile

zip_path = sys.argv[1]
root = os.getcwd()

runtime_files = ["manifest"]
for folder in ("source", "components", "images"):
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames):
            if name.startswith(".") or name.endswith((".tmp", "~", ".bak", ".DS_Store")):
                continue
            rel = os.path.join(dirpath, name).replace(os.sep, "/")
            runtime_files.append(rel)

runtime_files = sorted(set(runtime_files), key=lambda p: (p != "manifest", p))
directories = ["components/", "images/", "source/"]
stamp = (1980, 1, 1, 0, 0, 0)

with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
    for directory in directories:
        info = zipfile.ZipInfo(directory, date_time=stamp)
        info.compress_type = zipfile.ZIP_STORED
        info.external_attr = (0o40755 << 16) | 0x10
        archive.writestr(info, b"")
    for rel in runtime_files:
        info = zipfile.ZipInfo(rel, date_time=stamp)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o100644 << 16
        with open(os.path.join(root, rel), "rb") as handle:
            archive.writestr(info, handle.read())

with zipfile.ZipFile(zip_path) as archive:
    names = archive.namelist()
    if "manifest" not in names:
        raise SystemExit("ERROR: manifest is not at the ZIP root")
    bad = []
    for name in names:
        if name.startswith("roku_app/") or name.startswith("/") or ".." in name.split("/"):
            bad.append(name)
        if name.startswith("tests/") or name in ("README.md", "package.sh") or name.endswith(".zip"):
            bad.append(name)
    if bad:
        raise SystemExit("ERROR: development files in ZIP: %r" % bad)
    required = {
        "manifest", "source/main.brs", "components/MainScene.xml", "components/MainScene.brs",
        "components/MainSceneLogic.brs", "components/MediaItem.xml", "components/MediaItem.brs",
        "components/ApiTask.xml", "components/ApiTask.brs", "images/icon.png",
    }
    missing = sorted(required - set(names))
    if missing:
        raise SystemExit("ERROR: ZIP is missing runtime files: %r" % missing)
    corrupt = archive.testzip()
    if corrupt is not None:
        raise SystemExit("ERROR: corrupt ZIP entry: " + corrupt)
    print("ZIP manifest at root: yes")
    print("ZIP entries:")
    for name in names:
        info = archive.getinfo(name)
        print("  %-34s %8d bytes" % (name, info.file_size))
PY

echo "== ZIP built: $PWD/$ZIP =="

if [ "$RUN_CHECKS" = "1" ]; then
    echo "== Running backend Roku checks (temporary server) =="
    python3 tests/backend_roku_test.py
    if [ -n "${MUSIFY_CONTRACT_URL:-}" ]; then
        echo "== Running read-only API contract checks =="
        python3 tests/contract_test.py --server-url "$MUSIFY_CONTRACT_URL"
    else
        echo "NOTE: set MUSIFY_CONTRACT_URL=http://127.0.0.1:8123 to run contract checks too"
    fi
fi
