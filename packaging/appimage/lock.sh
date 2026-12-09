#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
# Write requirements.txt (what the AppImage carries, every file by hash) from
# uv.lock, so the AppImage ships exactly the versions the tests run against.
#   packaging/appimage/lock.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE/../.."
uv lock --check
{
    echo "# SPDX-FileCopyrightText: 2026 Digital Archon"
    echo "# SPDX-License-Identifier: GPL-3.0-or-later"
    echo "#"
    echo "# Generated from uv.lock by lock.sh: don't edit. pip installs these by hash"
    echo "# (--require-hashes) or not at all."
    uv export --frozen --no-dev --no-emit-project --no-header --format requirements-txt
} > "$HERE/requirements.txt"
echo "wrote $HERE/requirements.txt"
