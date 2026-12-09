#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
# Check that a commit's AppImage is reproducible: build it twice, from two
# fresh clones at different paths, and compare the two byte for byte. The
# second build also runs with other settings than the first: another umask,
# time zone, language and home folder, and Python and pip settings pointing
# elsewhere (an index that doesn't exist, a module path), none of which may
# change a byte or reach the build.
#
#   packaging/appimage/verify-reproducible.sh [commit]    (default: HEAD)
#
# Anyone can run this against a published release to check that the
# AppImage offered for download is exactly what its source builds: the
# checksum printed at the end is the one to compare. Downloads are shared
# between the two builds (DAT_BUILD_CACHE) - they are checked by hash, so
# sharing them changes nothing. Both builds run on this machine, as this
# user, at about the same time: building on another machine and comparing
# the checksums is the check this can't make.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
COMMIT="$(git -C "$REPO" rev-parse "${1:-HEAD}")"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/dateacher-repro.XXXXXX")"
trap 'chmod -R u+w "$WORK" 2>/dev/null; rm -rf "$WORK"' EXIT
export DAT_BUILD_CACHE="${DAT_BUILD_CACHE:-$REPO/build/appimage/cache}"

build() {  # build <folder> [VAR=value...]: the build, with those settings
    local dir="$1"
    shift
    git clone --quiet --no-hardlinks "$REPO" "$dir"
    git -C "$dir" checkout --quiet "$COMMIT"
    echo "==> building $COMMIT in $dir" >&2
    # Its own dist/, whatever DIST says: the two builds must not share an output.
    env "$@" DIST="$dir/dist" "$dir/packaging/appimage/build.sh" > "$dir.log" 2>&1 || {
        echo "the build in $dir failed:" >&2
        tail -20 "$dir.log" >&2
        exit 1
    }
    find "$dir/dist" -name '*.AppImage'
}

first="$(build "$WORK/first")"
mkdir -p "$WORK/home" "$WORK/nothing"
second="$(umask 077
          build "$WORK/a/second/place" HOME="$WORK/home" TZ=Pacific/Auckland \
              LANG=hu_HU.UTF-8 PYTHONPATH="$WORK/nothing" \
              PIP_INDEX_URL=https://pip.invalid/simple PIP_NO_CACHE_DIR=1)"
sum_first="$(sha256sum < "$first" | cut -d' ' -f1)"
sum_second="$(sha256sum < "$second" | cut -d' ' -f1)"
echo
echo "$sum_first  first"
echo "$sum_second  second"
if [ "$sum_first" != "$sum_second" ]; then
    echo "NOT reproducible: the two builds differ" >&2
    if command -v unsquashfs >/dev/null; then
        # The squashfs starts after the runtime; unsquashfs finds it by offset.
        for build in first second; do
            file="$([ $build = first ] && echo "$first" || echo "$second")"
            offset="$(APPIMAGE_EXTRACT_AND_RUN=1 "$file" --appimage-offset)"
            unsquashfs -q -o "$offset" -d "$WORK/$build-files" "$file" >/dev/null
        done
        diff -rq "$WORK/first-files" "$WORK/second-files" >&2 || true
    fi
    exit 1
fi
echo "Reproducible: $(basename "$first") $sum_first"
