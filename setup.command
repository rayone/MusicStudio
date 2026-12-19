#!/usr/bin/env bash
#
# Headless 1-command bootstrap for MusicStudio on a fresh Apple Silicon Mac.
# Uses the repo's vendored `bin/uv` so no pre-installed Python is required.
#
# Examples:
#   ./setup.command                                    # auto-picks best model for this Mac's RAM
#   ./setup.command --engine acemusic --cover-art      # ACE Flash + CoverArtGen plugin
#   ./setup.command --engine auto --plugins all        # best model + SongBench + CoverArtGen
#   ./setup.command --dry-run                          # preview planned setup without changes
#
set -euo pipefail

cd "$(dirname "$0")"

exec ./bin/uv run --no-project --python 3.14.7 Resources/bootstrap.py "$@"
