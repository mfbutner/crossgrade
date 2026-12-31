#!/usr/bin/env bash
# Run Crossgrade on this example, then put its results in a zip to upload to Gradescope.
set -euo pipefail
cd "$(dirname "$0")"
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
cp -r submission "$root/submission"
CROSSGRADE_GRADESCOPE_ROOT="$root" uv run python -m crossgrade > /dev/null
python3 - "$root/results/results.json" <<'PY'
import sys
import zipfile

with zipfile.ZipFile("gs-diff-example.zip", "w", zipfile.ZIP_DEFLATED) as archive:
    for name, path in (("run_autograder", "run_autograder"), ("setup.sh", "setup.sh"),
                       ("results.json", sys.argv[1])):
        # They must be at the top of the zip, and the scripts executable.
        info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
        info.create_system = 3
        info.external_attr = 0o100755 << 16
        with open(path, "rb") as file:
            archive.writestr(info, file.read())
PY
echo "Wrote $PWD/gs-diff-example.zip"
