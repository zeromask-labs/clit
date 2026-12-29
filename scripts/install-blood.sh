#!/bin/sh
# Install the pinned Blood toolchain for CI and release runners.
set -eu

BLOOD_VERSION=0.0.26
BLOOD_TAG="v$BLOOD_VERSION"

os=$(uname -s)
arch=$(uname -m)
case "$os/$arch" in
    Darwin/arm64)
        asset="blood-${BLOOD_VERSION}-macos-arm64.tar.gz"
        sha="d057a989731a975d68da322a5cee546b72dff5a0553ae9a7df0bf3cdbe2bf028"
        ;;
    Linux/x86_64|Linux/amd64)
        asset="blood-${BLOOD_VERSION}-linux-x86_64.tar.gz"
        sha="48d8559540831112ae35d5699db990eec5176566eee8e3ac29505fd34e62c1e6"
        ;;
    Linux/aarch64|Linux/arm64)
        asset="blood-${BLOOD_VERSION}-linux-arm64.tar.gz"
        sha="5dfb7513c951b806aa32caf6c2bfedefd07e509571634624f5f27062ad219870"
        ;;
    *)
        echo "Unsupported host for Blood $BLOOD_VERSION: $os/$arch" >&2
        exit 1
        ;;
esac

dest="${BLOOD_HOME:-$HOME/.blood}/toolchains/$BLOOD_TAG"
if [ ! -x "$dest/blood" ]; then
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    url="https://github.com/anomalyco/blood/releases/download/$BLOOD_TAG/$asset"
    curl -fsSL "$url" -o "$tmp/$asset"
    if command -v sha256sum >/dev/null 2>&1; then
        actual=$(sha256sum "$tmp/$asset" | awk '{print $1}')
    else
        actual=$(shasum -a 256 "$tmp/$asset" | awk '{print $1}')
    fi
    if [ "$actual" != "$sha" ]; then
        echo "Blood checksum mismatch for $asset: got $actual, expected $sha" >&2
        exit 1
    fi
    mkdir -p "$dest"
    tar -xzf "$tmp/$asset" -C "$dest"
    chmod +x "$dest/blood"
fi

if [ ! -s "$dest/std-store/sysroot.k2" ]; then
    echo "Missing Blood standard library in $dest" >&2
    exit 1
fi
version=$(BLOOD_TOOLCHAIN=local "$dest/blood" --version)
case "$version" in
    "blood $BLOOD_VERSION"|"blood $BLOOD_VERSION "*) printf '%s\n' "$version" ;;
    *) echo "Expected Blood $BLOOD_VERSION in $dest, got $version" >&2; exit 1 ;;
esac
if [ -n "${GITHUB_PATH:-}" ]; then
    printf '%s\n' "$dest" >> "$GITHUB_PATH"
fi
