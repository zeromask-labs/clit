#!/bin/sh
# Install the pinned Blood toolchain for CI and release runners.
set -eu

BLOOD_VERSION=0.0.29
BLOOD_TAG="v$BLOOD_VERSION"

os=$(uname -s)
arch=$(uname -m)
case "$os/$arch" in
    Darwin/arm64)
        asset="blood-${BLOOD_VERSION}-macos-arm64.tar.gz"
        sha="f9d08c66232ecf20ac9b57653e9556fd1f21e956e72cae2ba7cf829e303e7e86"
        ;;
    Linux/x86_64|Linux/amd64)
        asset="blood-${BLOOD_VERSION}-linux-x86_64.tar.gz"
        sha="9b79537d6096747979ea1d63d92a14aacd4a041ab8e1b4c6e8e74329ab421083"
        ;;
    Linux/aarch64|Linux/arm64)
        asset="blood-${BLOOD_VERSION}-linux-arm64.tar.gz"
        sha="7d89c373b932ae318c022644e7101fa9a2cd792ff293e76012c19abcc5b51025"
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
