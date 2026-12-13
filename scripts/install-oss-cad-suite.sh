#!/usr/bin/env bash
set -euo pipefail

OSS_CAD_DATE="${OSS_CAD_DATE:-20261009}"
OSS_CAD_SHA256="${OSS_CAD_SHA256:-20b7bd2d24e187aa87bbb3a0b70369a6aa352dac2048033eb2e68439a477ca0d}"

: "${RUNNER_TEMP:?RUNNER_TEMP must be set}"
: "${GITHUB_PATH:?GITHUB_PATH must be set}"

d="$RUNNER_TEMP/oss-cad"
mkdir -p "$d"
url="https://github.com/YosysHQ/oss-cad-suite-build/releases/download/${OSS_CAD_DATE:0:4}-${OSS_CAD_DATE:4:2}-${OSS_CAD_DATE:6:2}/oss-cad-suite-linux-x64-${OSS_CAD_DATE}.tgz"
curl -fsSL --retry 3 -o "$RUNNER_TEMP/oss-cad.tgz" "$url"
echo "${OSS_CAD_SHA256}  $RUNNER_TEMP/oss-cad.tgz" | sha256sum -c -
tar -xzf "$RUNNER_TEMP/oss-cad.tgz" -C "$d" --strip-components=1
echo "$d/bin" >> "$GITHUB_PATH"
echo "$d/lib" >> "$GITHUB_PATH"
