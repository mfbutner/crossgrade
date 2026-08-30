#!/usr/bin/env bash
# Build the uploadable autograder zip.
#
# The Gradescope spec requires setup.sh and run_autograder to sit at the ROOT of
# the archive, not inside a containing folder, and run_autograder must be
# executable. We name each file explicitly and store it under its bare basename,
# so a containing directory can never sneak in.
#
# Uses `zip` when available, otherwise Python's zipfile (which is why the mode
# bits are set explicitly -- Python does not copy them from disk by default).
set -euo pipefail

cd "$(dirname "$0")"

OUT=gs-extra-data-probe.zip
FILES=(run_autograder setup.sh results.json)

rm -f "$OUT"
chmod +x run_autograder setup.sh

if command -v zip >/dev/null 2>&1; then
    zip -X "$OUT" "${FILES[@]}"
else
    python3 - "$OUT" "${FILES[@]}" <<'PY'
import os, stat, sys, zipfile

out, names = sys.argv[1], sys.argv[2:]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for name in names:
        info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
        mode = stat.S_IMODE(os.stat(name).st_mode)
        info.external_attr = (mode | stat.S_IFREG) << 16
        info.create_system = 3  # Unix, so the mode bits are honored on extract
        info.compress_type = zipfile.ZIP_DEFLATED
        with open(name, "rb") as f:
            z.writestr(info, f.read())
    print(f"created {out}")
PY
fi

echo
echo "--- archive listing ---"
if command -v unzip >/dev/null 2>&1; then
    unzip -l "$OUT"
else
    busybox unzip -l "$OUT"
fi
