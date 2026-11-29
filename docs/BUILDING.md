# Building and releasing

MusicStudio has no Xcode project. `build.command` compiles every Swift file in `Sources/` with `swiftc` and assembles the `.app` bundle by hand, so the only prerequisite is the Swift compiler.

## Prerequisites

| Need | Why | Install |
|---|---|---|
| Apple Silicon Mac, macOS 14+ | MLX and the app's deployment target | — |
| Xcode Command Line Tools (Swift 6) | `swiftc`, `codesign`, `ditto` | `xcode-select --install` |
| Xcode (full) | Only for notarization (`notarytool`, `stapler`) | App Store |
| Developer ID certificate | Only for signed public releases | [developer.apple.com](https://developer.apple.com/account/resources/certificates) |

`bin/uv` (uv 0.12.9, arm64) is committed to the repo and copied into the bundle, so neither building nor first-run setup needs Homebrew or a system Python.

## Build commands

```bash
./build.command              # build MusicStudio.app (ad-hoc signed)
./run.command                # rebuild only if anything changed, then open the app
./build.command --release    # build + dist/MusicStudio-<version>.dmg + .sha256
```

`run.command` compares the modification time of every file in `Sources/`, `Resources/` and `build.command` against the built binary, and rebuilds only when something is newer.

### What `build.command` does

1. Compiles `Sources/**/*.swift` with `swiftc -parse-as-library -O` into a single arm64 binary.
2. Recreates `MusicStudio.app` from scratch, so stale files never linger.
3. Copies `Resources/` into `Contents/Resources/`, **excluding** `backups/` (local database backups contain personal history), `__pycache__/`, `*.pyc` and `.DS_Store`.
4. Writes `Info.plist` with the marketing version (`CFBundleShortVersionString`), an advancing integer build number (`CFBundleVersion`), the source revision (custom `SCMRevision` key: git short SHA, `-dirty` when the tree is uncommitted), bundle id `ai.opencode.mlx.musicstudio`, icon, minimum macOS 14 and the local-network usage string.
5. Copies `bin/uv` into `Contents/Resources/bin/uv`.
6. Signs the bundle (see below) and runs `codesign --verify --deep --strict`.
7. With `--release`, stages the app and an `/Applications` symlink into a compressed UDZO `.dmg` via `hdiutil`, signs/notarizes it if configured, and writes a SHA-256 checksum.

### Build-time variables

| Variable | Default | Effect |
|---|---|---|
| `VERSION` | `0.1.0` | Marketing version: `CFBundleShortVersionString` and the DMG name |
| `BUILD` | auto-incrementing counter in `.build-number` | `CFBundleVersion`, the build number. Apple requires 1–3 period-separated integers, so this is a plain integer that advances by one on every build. |
| `CODESIGN_IDENTITY` | *(unset → ad-hoc)* | Sign with this identity under the hardened runtime |
| `NOTARY_PROFILE` | *(unset)* | `notarytool` keychain profile. Notarizes and staples the release. Requires `CODESIGN_IDENTITY`. |

## Signing and notarization

**Ad-hoc (default).** `codesign --sign -`. The app runs on the machine that built it. On other Macs, Gatekeeper blocks it until the user right-clicks → **Open**, or runs `xattr -dr com.apple.quarantine MusicStudio.app`. v0.1.0 ships this way.

**Developer ID + notarization (recommended for public releases).**

```bash
# One-time: store notarization credentials in the keychain
xcrun notarytool store-credentials musicstudio-notary \
  --apple-id you@example.com --team-id TEAMID --password <app-specific-password>

# Signed, notarized, stapled release
CODESIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)" \
NOTARY_PROFILE=musicstudio-notary \
VERSION=0.1.1 \
./build.command --release
```

With a Developer ID, the script signs `bin/uv` first, then the app, both with `--options runtime --timestamp`. The app gets one entitlement:

| Entitlement | Why |
|---|---|
| `com.apple.security.cs.disable-library-validation` | Audio Unit plugins from other vendors load into the app's process. Without this, the hardened runtime refuses any plugin not signed by your team. |

The app is not sandboxed. It writes to `~/.MusicStudio`, launches Python subprocesses and loads user plugins, none of which the App Sandbox allows without significant redesign.

## Publishing a release on GitHub

```bash
# 1. Bump the version in build.command (VERSION default) and add a CHANGELOG section
# 2. Build the release artifacts
./build.command --release

# 3. Tag and push
git tag -a v0.1.1 -m "MusicStudio 0.1.1"
git push origin v0.1.1

# 4. Create the release with the zip and checksum attached
gh release create v0.1.1 dist/MusicStudio-0.1.1.dmg dist/MusicStudio-0.1.1.dmg.sha256 \
  --title "MusicStudio 0.1.1" --notes-file <(sed -n '/## \[0.1.1\]/,/## \[/p' CHANGELOG.md | sed '$d')
```

Release checklist:

- [ ] `CHANGELOG.md` has a section for the version, and the compare/tag link at the bottom.
- [ ] `./build.command --release` finishes with no errors and `codesign --verify` passes.
- [ ] On a clean user account (or after moving `~/.MusicStudio` aside), the app completes first-run setup, downloads a model and renders a song.
- [ ] Mounted from `dist/`, the app opens and runs.
- [ ] `seed_studio.db` contains no personal data: `sqlite3 Resources/seed_studio.db "select count(*) from generations; select count(*) from jobs;"` both return `0`.

## Changing what gets installed on first launch

| File | Installed with | Notes |
|---|---|---|
| `Resources/requirements.txt` | `uv pip install -r` | All Python dependencies, pinned to exact versions |
| `Resources/engine-requirements.txt` | `uv pip install --no-deps -r` | The YuE2 engine (`mlx-yue`, imported as `lyra`), pinned to a commit. Its runtime deps live in `requirements.txt` because upstream's own pins would downgrade the shared stack. |
| `Resources/songbench-reference-requirements.txt` | Separate venv `~/.MusicStudio/venvs/songbench-reference` | Only for SongBench evaluation (academic use only) |

To check a dependency change before shipping, reproduce the bootstrap in a throwaway environment:

```bash
T=$(mktemp -d)
bin/uv venv "$T/venv" --python 3.14.7
bin/uv pip install --python "$T/venv/bin/python" -r Resources/requirements.txt
bin/uv pip install --python "$T/venv/bin/python" --no-deps -r Resources/engine-requirements.txt
"$T/venv/bin/python" -c "import lyra, mlx_audio, pedalboard, librosa; print('ok')"
cp Resources/seed_studio.db "$T/studio.db"
MUSICSTUDIO_HOME="$T" "$T/venv/bin/python" Resources/studio.py --db "$T/studio.db" init
rm -rf "$T"
```

Existing users don't re-run setup automatically. After changing requirements, tell them to delete `~/.MusicStudio/venv` and relaunch, or run the same `uv pip install` commands against `~/.MusicStudio/venv/bin/python`.

## Regenerating the app icon

`Glowing Rainbow Waveform Ribbon.png` is the source artwork. The renderer trims the artwork's transparent margins, then centers the ribbon on an opaque Tokyo Night `#1a1b26` square (`Theme.bg`), scaled to fit 86% of the width and 62% of the height without distortion. macOS masks the square to its icon shape. Core Graphics renders all standard and Retina sizes, `iconutil` packs `Resources/AppIcon.icns`, and the 256-pixel rendering supplies the documentation thumbnail:

```bash
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
swift - "Glowing Rainbow Waveform Ribbon.png" "$work/MusicStudio.iconset" <<'SWIFT'
import CoreGraphics
import Foundation
import ImageIO

let arguments = CommandLine.arguments
let destination = URL(fileURLWithPath: arguments[2], isDirectory: true)
try FileManager.default.createDirectory(at: destination, withIntermediateDirectories: true)
let imageSource = CGImageSourceCreateWithURL(URL(fileURLWithPath: arguments[1]) as CFURL, nil)!
let artwork = CGImageSourceCreateImageAtIndex(imageSource, 0, nil)!
let colorSpace = CGColorSpace(name: CGColorSpace.sRGB)!
let bitmapInfo = CGImageAlphaInfo.premultipliedLast.rawValue

// Trim transparent margins so the ribbon can fill the tile.
let width = artwork.width, height = artwork.height
var pixels = [UInt8](repeating: 0, count: width * height * 4)
var minX = width, minY = height, maxX = -1, maxY = -1
pixels.withUnsafeMutableBytes { buffer in
    let context = CGContext(data: buffer.baseAddress, width: width, height: height, bitsPerComponent: 8,
                            bytesPerRow: width * 4, space: colorSpace, bitmapInfo: bitmapInfo)!
    context.draw(artwork, in: CGRect(x: 0, y: 0, width: width, height: height))
    for y in 0..<height {
        for x in 0..<width where buffer[(y * width + x) * 4 + 3] >= 12 {
            minX = min(minX, x); maxX = max(maxX, x)
            minY = min(minY, y); maxY = max(maxY, y)
        }
    }
}
let ribbon = artwork.cropping(to: CGRect(x: minX, y: minY, width: maxX - minX + 1, height: maxY - minY + 1))!

let background = CGColor(srgbRed: 0x1a / 255.0, green: 0x1b / 255.0, blue: 0x26 / 255.0, alpha: 1)
for size in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let side = size * scale
        let context = CGContext(data: nil, width: side, height: side, bitsPerComponent: 8,
                                bytesPerRow: 0, space: colorSpace, bitmapInfo: bitmapInfo)!
        context.setFillColor(background)
        context.fill(CGRect(x: 0, y: 0, width: side, height: side))
        context.interpolationQuality = .high
        let canvas = CGFloat(side)
        let factor = min(canvas * 0.86 / CGFloat(ribbon.width), canvas * 0.62 / CGFloat(ribbon.height))
        let drawWidth = CGFloat(ribbon.width) * factor, drawHeight = CGFloat(ribbon.height) * factor
        context.draw(ribbon, in: CGRect(x: (canvas - drawWidth) / 2, y: (canvas - drawHeight) / 2,
                                        width: drawWidth, height: drawHeight))
        let suffix = scale == 2 ? "@2x" : ""
        let url = destination.appendingPathComponent("icon_\(size)x\(size)\(suffix).png") as CFURL
        let output = CGImageDestinationCreateWithURL(url, "public.png" as CFString, 1, nil)!
        CGImageDestinationAddImage(output, context.makeImage()!, nil)
        precondition(CGImageDestinationFinalize(output))
    }
}
SWIFT
iconutil -c icns "$work/MusicStudio.iconset" -o Resources/AppIcon.icns
cp "$work/MusicStudio.iconset/icon_128x128@2x.png" docs/images/icon.png
```

## Continuous integration

`.github/workflows/build.yml` compiles the app on a macOS arm64 runner for every push and pull request. It checks that the Swift sources build and the bundle assembles. It doesn't install the Python engine or run models, because GitHub runners lack the RAM and GPU those need.

On CI the `.build-number` counter starts fresh each run (the runner has no prior state), so set `BUILD` explicitly — e.g. `BUILD=${{ github.run_number }}` — for a monotonic build number across CI builds. The `SCMRevision` key records the commit regardless; a shallow `actions/checkout` still yields the correct short SHA, marked `-dirty` only if CI modifies the tree before building.
