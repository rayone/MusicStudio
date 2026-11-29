#!/usr/bin/env bash
#
# MusicStudio build script.
#
# Prerequisites:
#   - Xcode command-line tools (provides `swiftc`): xcode-select --install
#
# This compiles the SwiftUI app and assembles MusicStudio.app. The bundle ships a
# pinned `uv` binary (bin/uv, uv 0.12.9 arm64) plus the Python engine and seed catalog.
# On first launch the app uses that uv to create a Python 3.14.7 venv, `uv pip install`
# the deps in Resources/requirements.txt, and download model weights from HuggingFace
# via the Model Manager. First launch therefore requires network access.
#
# Usage:
#   ./build.command              Build MusicStudio.app (ad-hoc signed, local use)
#   ./build.command --release    Also package dist/MusicStudio-<version>.zip
#
# Release environment (optional):
#   VERSION=0.1.0                     Override the marketing version (CFBundleShortVersionString)
#   BUILD=42                          Override the build number (CFBundleVersion); must be
#                                     1–3 period-separated integers. Defaults to an
#                                     auto-incrementing counter in .build-number.
#   CODESIGN_IDENTITY="Developer ID Application: …"
#                                     Sign with hardened runtime instead of ad-hoc
#   NOTARY_PROFILE=<keychain-profile> Notarize + staple the zip (needs CODESIGN_IDENTITY;
#                                     create with `xcrun notarytool store-credentials`)

set -e

cd "$(dirname "$0")"

GREEN='\033[0;32m'
BLUE='\033[0;34m'
RED='\033[0;31m'
NC='\033[0m'

APP_NAME="MusicStudio.app"
BIN_NAME="MusicStudio"
VERSION="${VERSION:-0.1.3}"

# Build number (CFBundleVersion): a strictly increasing integer that advances on EVERY
# build. Apple requires CFBundleVersion to be 1–3 period-separated integers, so no SHA or
# dirty flag may appear here. The counter persists in .build-number (gitignored); export
# BUILD to override (e.g. CI may set it from the run number).
BUILD_COUNTER_FILE=".build-number"
if [ -z "${BUILD:-}" ]; then
    _prev=0
    if [ -f "$BUILD_COUNTER_FILE" ]; then
        _prev=$(tr -cd '0-9' < "$BUILD_COUNTER_FILE")
        [ -z "$_prev" ] && _prev=0
    fi
    BUILD=$((_prev + 1))
    printf '%s\n' "$BUILD" > "$BUILD_COUNTER_FILE"
fi

# Source provenance (CFBundleVersion cannot hold it): git short SHA plus a dirty flag when
# the working tree has uncommitted changes, or "nogit" outside a checkout. Stamped into the
# custom SCMRevision Info.plist key so a build is traceable to exact source.
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    _sha=$(git rev-parse --short HEAD 2>/dev/null || echo nogit)
    [ -n "$(git status --porcelain 2>/dev/null)" ] && _sha="${_sha}-dirty"
    SCM_REVISION="$_sha"
else
    SCM_REVISION="nogit"
fi
RELEASE=0
[ "${1:-}" = "--release" ] && RELEASE=1

if [ -n "${NOTARY_PROFILE:-}" ] && [ -z "${CODESIGN_IDENTITY:-}" ]; then
    echo -e "${RED}NOTARY_PROFILE requires CODESIGN_IDENTITY (ad-hoc builds cannot be notarized).${NC}"
    exit 1
fi

echo -e "${BLUE}==> Compiling MusicStudio ${VERSION} (build ${BUILD}, rev ${SCM_REVISION}) macOS App...${NC}"

# Find all Swift source files
SWIFT_FILES=$(find Sources -name "*.swift")

# Compile with optimization. A deployment target must be set: without -target, swiftc uses
# the toolchain's newest default (it produced minos 28.0), and the app refuses to open on
# older macOS. 14.0 is the oldest the sources compile for (SwiftUI onChange(of:initial:)).
# Must match LSMinimumSystemVersion below.
MIN_MACOS="14.0"
swiftc -parse-as-library -O -target "arm64-apple-macos${MIN_MACOS}" $SWIFT_FILES -o "$BIN_NAME"

# Build App Bundle structure. Remove any prior bundle first so read-only vendored
# files (bin/uv is mode r-x) never block an overwriting copy on rebuild.
rm -rf "$APP_NAME"
mkdir -p "$APP_NAME/Contents/MacOS"
mkdir -p "$APP_NAME/Contents/Resources"

mv "$BIN_NAME" "$APP_NAME/Contents/MacOS/$BIN_NAME"

# Copy engine, catalog, seed DB, embeddings, and requirements into the bundle.
# Excluded: local DB backups (personal data), Python bytecode caches, Finder metadata.
rsync -a --exclude 'backups/' --exclude '__pycache__/' --exclude '*.pyc' --exclude '.DS_Store' \
    Resources/ "$APP_NAME/Contents/Resources/"

cat << EOF > "$APP_NAME/Contents/Info.plist"
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key>
    <string>MusicStudio</string>
    <key>CFBundleIdentifier</key>
    <string>ai.opencode.mlx.musicstudio</string>
    <key>CFBundleName</key>
    <string>MusicStudio</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>${VERSION}</string>
    <key>CFBundleVersion</key>
    <string>${BUILD}</string>
    <key>SCMRevision</key>
    <string>${SCM_REVISION}</string>
    <key>LSApplicationCategoryType</key>
    <string>public.app-category.music</string>
    <key>NSHumanReadableCopyright</key>
    <string>Copyright © 2026 MusicStudio</string>
    <key>NSLocalNetworkUsageDescription</key>
    <string>MusicStudio connects to the Songwriter API you configure and discovers AirPlay, DLNA, HEOS, and Google Cast audio receivers on your local network to stream playback to them.</string>
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSAllowsArbitraryLoads</key>
        <true/>
        <key>NSAllowsLocalNetworking</key>
        <true/>
    </dict>
    <key>LSMinimumSystemVersion</key>
    <string>${MIN_MACOS}</string>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
EOF

# Ship the pinned uv binary so first-run setup needs no system package manager.
mkdir -p "$APP_NAME/Contents/Resources/bin"
cp bin/uv "$APP_NAME/Contents/Resources/bin/uv"
chmod +x "$APP_NAME/Contents/Resources/bin/uv"

# Ensure the double-click runner is executable.
chmod +x run.command 2>/dev/null || true

# Code signing. Ad-hoc by default; with a Developer ID, sign under the hardened runtime.
# Library validation is disabled so in-process Audio Unit / VST3 plugins from other
# vendors can load (AudioUnitHost).
if [ -n "${CODESIGN_IDENTITY:-}" ]; then
    echo -e "${BLUE}==> Signing with ${CODESIGN_IDENTITY} (hardened runtime)...${NC}"
    ENTITLEMENTS="$(mktemp -t musicstudio-entitlements).plist"
    cat << EOF > "$ENTITLEMENTS"
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>com.apple.security.cs.disable-library-validation</key>
    <true/>
</dict>
</plist>
EOF
    codesign --force --options runtime --timestamp --sign "$CODESIGN_IDENTITY" \
        "$APP_NAME/Contents/Resources/bin/uv"
    codesign --force --options runtime --timestamp --entitlements "$ENTITLEMENTS" \
        --sign "$CODESIGN_IDENTITY" "$APP_NAME"
    rm -f "$ENTITLEMENTS"
else
    codesign --force --deep --sign - "$APP_NAME"
fi
codesign --verify --deep --strict "$APP_NAME"

echo -e "${GREEN}==> Build complete: ${APP_NAME} (v${VERSION} build ${BUILD}, rev ${SCM_REVISION})${NC}"

# Every build is installed into /Applications, so the app you open is always the one just
# built. DEPLOY=0 skips it (the release workflow sets it). A running copy is quit first and
# reopened afterwards. A busy app (a song generating or a plugin job running) is never
# quit: the build is kept in the repo folder and the script exits non-zero.
if [ "${DEPLOY:-1}" -ne 1 ]; then
    echo -e "${BLUE}==> DEPLOY=${DEPLOY}: not installed into /Applications${NC}"
fi
if [ "${DEPLOY:-1}" -eq 1 ]; then
    DEST="/Applications/${APP_NAME}"
    BUSY_DB="${MUSICSTUDIO_HOME:-$HOME/.MusicStudio}/studio.db"
    RUNNING_JOBS=0
    if [ -f "$BUSY_DB" ] && command -v sqlite3 >/dev/null; then
        RUNNING_JOBS=$(sqlite3 "$BUSY_DB" "SELECT count(*) FROM jobs WHERE status='running'" 2>/dev/null || echo 0)
    fi
    if pgrep -f "studio.py.*worker" >/dev/null || pgrep -f "src/plugin.py serve" >/dev/null || [ "${RUNNING_JOBS:-0}" -gt 0 ]; then
        echo -e "${RED}==> MusicStudio is busy (a song or plugin job is running); build not deployed. ${APP_NAME} in this folder is up to date.${NC}"
        exit 1
    fi
    WAS_RUNNING=0
    if pgrep -f "${DEST}/Contents/MacOS/" >/dev/null; then
        WAS_RUNNING=1
        echo -e "${BLUE}==> Quitting the running copy in /Applications...${NC}"
        osascript -e "tell application \"${DEST}\" to quit" >/dev/null 2>&1 || true
        for _ in $(seq 1 40); do
            pgrep -f "${DEST}/Contents/MacOS/" >/dev/null || break
            sleep 0.5
        done
        if pgrep -f "${DEST}/Contents/MacOS/" >/dev/null; then
            echo -e "${RED}==> MusicStudio did not quit; ${DEST} was not replaced.${NC}"
            exit 1
        fi
    fi
    STAGED="/Applications/.${APP_NAME}.deploying"
    BACKUP_DIR="${MUSICSTUDIO_HOME:-$HOME/.MusicStudio}/app-backup"
    rm -rf "$STAGED"
    ditto "$APP_NAME" "$STAGED"
    # Keep exactly one previous copy, overwritten by each deploy, so a failed move never
    # leaves /Applications empty and old builds do not pile up.
    mkdir -p "$BACKUP_DIR"
    if [ -d "$DEST" ]; then
        rm -rf "$BACKUP_DIR/${APP_NAME}"
        mv "$DEST" "$BACKUP_DIR/${APP_NAME}"
    fi
    if ! mv "$STAGED" "$DEST"; then
        [ -d "$BACKUP_DIR/${APP_NAME}" ] && mv "$BACKUP_DIR/${APP_NAME}" "$DEST"
        echo -e "${RED}==> Could not install into /Applications; the previous copy was put back.${NC}"
        exit 1
    fi
    codesign --verify --deep --strict "$DEST"
    echo -e "${GREEN}==> Deployed: ${DEST} (v${VERSION} build ${BUILD})${NC}"
    if [ "$WAS_RUNNING" -eq 1 ]; then
        open "$DEST"
    fi
fi

if [ "$RELEASE" -eq 1 ]; then
    mkdir -p dist
    DMG="dist/MusicStudio-${VERSION}.dmg"
    rm -f "$DMG" "$DMG.sha256"

    echo -e "${BLUE}==> Creating DMG image: ${DMG}...${NC}"
    STAGE_DIR="$(mktemp -d -t musicstudio-dmg-stage)"
    cp -R "$APP_NAME" "$STAGE_DIR/"
    ln -s /Applications "$STAGE_DIR/Applications"

    hdiutil create -volname "MusicStudio" -srcfolder "$STAGE_DIR" -ov -format UDZO "$DMG"
    rm -rf "$STAGE_DIR"

    if [ -n "${CODESIGN_IDENTITY:-}" ]; then
        codesign --force --sign "$CODESIGN_IDENTITY" "$DMG"
    fi

    if [ -n "${NOTARY_PROFILE:-}" ]; then
        echo -e "${BLUE}==> Notarizing ${DMG}...${NC}"
        xcrun notarytool submit "$DMG" --keychain-profile "$NOTARY_PROFILE" --wait
        xcrun stapler staple "$DMG"
    fi

    # Bare filename so `shasum -c` works from the download folder.
    (cd dist && shasum -a 256 "MusicStudio-${VERSION}.dmg" > "MusicStudio-${VERSION}.dmg.sha256")
    echo -e "${GREEN}==> Release package: ${DMG}${NC}"
    cat "dist/MusicStudio-${VERSION}.dmg.sha256"
fi

echo -e "${BLUE}    Run it: open /Applications/${APP_NAME}${NC}"
echo -e "${BLUE}    First launch sets up Python. Download models in Settings > Models & Weights.${NC}"
