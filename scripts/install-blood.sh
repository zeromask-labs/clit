#!/bin/sh
# Install the pinned Blood toolchain for CI and release runners.
set -eu

BLOOD_VERSION=0.0.30
BLOOD_TAG="v$BLOOD_VERSION"

os=$(uname -s)
arch=$(uname -m)
case "$os/$arch" in
    Darwin/arm64)
        asset="blood-${BLOOD_VERSION}-macos-arm64.tar.gz"
        sha="302e8fa1c7cdf15822870f8c4577eb7fd1f4796f06beedba6f545f2ac55007ed"
        ;;
    Linux/x86_64|Linux/amd64)
        asset="blood-${BLOOD_VERSION}-linux-x86_64.tar.gz"
        sha="634709a5df3dcea0b6922ad6d48c426cfe92987f1457c4a13e678ab4915cf1ab"
        ;;
    Linux/aarch64|Linux/arm64)
        asset="blood-${BLOOD_VERSION}-linux-arm64.tar.gz"
        sha="db755c912a1de54152ba1cb7bebcc0cf7266356416df4f29e650df3bae96a387"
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
