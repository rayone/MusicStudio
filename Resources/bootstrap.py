#!/usr/bin/env python3
"""Headless, idempotent bootstrapper for MusicStudio on a fresh Apple Silicon Mac.

Mirrors the macOS app's SetupManager + EngineInstaller + PluginHost+Install + ModelCatalog
using the repo's vendored `bin/uv` so an AI agent or CLI user can go from `git clone`
to generating music with one deterministic command (`./setup.command`).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from typing import Any


REPO_ROOT = Path(__file__).resolve().parent.parent
RESOURCES_DIR = REPO_ROOT / "Resources"
STUDIO_CLI = RESOURCES_DIR / "studio.py"
UV_BIN = REPO_ROOT / "bin" / "uv"
DEFAULT_CORE_PYTHON = "3.14.7"

ENGINE_ALIASES: dict[str, str] = {
    "ace": "acemusic",
    "acemusic": "acemusic",
    "ace-music": "acemusic",
    "minimax": "minimax-music3",
    "minimax3": "minimax-music3",
    "minimax_music3": "minimax-music3",
    "minimax-music3": "minimax-music3",
    "yue": "yue2",
    "yue2": "yue2",
}

PLUGIN_ALIASES: dict[str, str] = {
    "songbench": "songbench",
    "song-bench": "songbench",
    "song_bench": "songbench",
    "soundbench": "songbench",
    "coverartgen": "coverartgen",
    "coverart": "coverartgen",
    "cover-art": "coverartgen",
    "cover_art": "coverartgen",
    "cover": "coverartgen",
    "transcribe": "transcribe",
}


def _log(msg: str) -> None:
    print(f"[setup] {msg}", file=sys.stderr, flush=True)


def _run(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None, capture: bool = False) -> subprocess.CompletedProcess[str]:
    if capture:
        return subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True)
    return subprocess.run(cmd, cwd=cwd, env=env, text=True)


def physical_ram_gb() -> float:
    try:
        out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip()
        return round(int(out) / (1024 ** 3), 1)
    except Exception:
        return 16.0


def load_bundled_engines(bundle_dir: Path) -> dict[str, tuple[Path, dict[str, Any]]]:
    found: dict[str, tuple[Path, dict[str, Any]]] = {}
    if not bundle_dir.is_dir():
        return found
    for folder in sorted(bundle_dir.iterdir()):
        mp = folder / "plugin.json"
        if not mp.is_file():
            continue
        manifest = json.loads(mp.read_text(encoding="utf-8"))
        eid = manifest.get("id")
        if isinstance(eid, str) and eid:
            found[eid] = (folder, manifest)
    return found


def load_bundled_plugins(bundle_dir: Path) -> dict[str, tuple[Path, dict[str, Any]]]:
    found: dict[str, tuple[Path, dict[str, Any]]] = {}
    if not bundle_dir.is_dir():
        return found
    for folder in sorted(bundle_dir.iterdir()):
        mp = folder / "plugin.json"
        if not mp.is_file():
            continue
        manifest = json.loads(mp.read_text(encoding="utf-8"))
        pid = manifest.get("id")
        if isinstance(pid, str) and pid:
            found[pid] = (folder, manifest)
    return found


def auto_select_model(ram_gb: float, engines: dict[str, tuple[Path, dict[str, Any]]]) -> tuple[str, dict[str, Any]]:
    """Pick the best bundled engine + variant for this Mac's unified memory."""
    if ram_gb >= 48 and "acemusic" in engines:
        preferred = ("acemusic", "acemusic:ACE-Music-V1-Flash-bf16")
    elif ram_gb >= 32 and "minimax-music3" in engines:
        preferred = ("minimax-music3", "minimax_music3:MiniMax-Music3-mxfp8")
    elif ram_gb >= 24 and "yue2" in engines:
        preferred = ("yue2", "yue2:YuE2-3B-8bit")
    elif "minimax-music3" in engines:
        preferred = ("minimax-music3", "minimax_music3:MiniMax-Music3-4bit")
    else:
        eid = next(iter(engines))
        variants = engines[eid][1].get("engine", {}).get("variants") or []
        return eid, variants[0]

    eid, wanted_id = preferred
    variants = engines[eid][1].get("engine", {}).get("variants") or []
    for v in variants:
        if v.get("id") == wanted_id:
            return eid, v
    return eid, variants[0]


def pick_variant_for_engine(manifest: dict[str, Any], ram_gb: float) -> dict[str, Any]:
    variants = manifest.get("engine", {}).get("variants") or []
    if not variants:
        raise ValueError(f"Engine '{manifest.get('id')}' declares no variants")
    fitting = [v for v in variants if float(v.get("recommended_min_ram_gb") or 0) <= ram_gb]
    if fitting:
        fitting.sort(key=lambda v: (bool(v.get("recommended")), float(v.get("recommended_min_ram_gb") or 0)), reverse=True)
        return fitting[0]
    return min(variants, key=lambda v: float(v.get("recommended_min_ram_gb") or 0))


def resolve_engine_targets(
    *,
    engine_spec: str,
    model_ids: list[str],
    ram_gb: float,
    engines: dict[str, tuple[Path, dict[str, Any]]],
) -> list[tuple[str, dict[str, Any]]]:
    """Return ordered list of `(engine_id, variant_dict)` pairs to install & download."""
    targets: list[tuple[str, dict[str, Any]]] = []
    seen_variants: set[str] = set()

    # Map every variant ID -> (engine_id, variant)
    by_variant_id: dict[str, tuple[str, dict[str, Any]]] = {}
    for eid, (_folder, manifest) in engines.items():
        for v in manifest.get("engine", {}).get("variants") or []:
            vid = str(v.get("id") or "")
            if vid:
                by_variant_id[vid] = (eid, v)

    for raw_mid in model_ids:
        mid = raw_mid.strip()
        if not mid:
            continue
        if mid not in by_variant_id:
            valid = ", ".join(sorted(by_variant_id.keys()))
            raise ValueError(f"Unknown model id '{mid}'. Available: {valid}")
        eid, v = by_variant_id[mid]
        if mid not in seen_variants:
            seen_variants.add(mid)
            targets.append((eid, v))

    if targets and (not engine_spec or engine_spec.strip().lower() == "auto"):
        return targets

    spec = (engine_spec or "auto").strip().lower()
    if spec == "none":
        return targets
    if spec == "auto":
        eid, v = auto_select_model(ram_gb, engines)
        if v["id"] not in seen_variants:
            targets.append((eid, v))
        return targets
    if spec == "all":
        for eid, (_folder, manifest) in engines.items():
            v = pick_variant_for_engine(manifest, ram_gb)
            if v["id"] not in seen_variants:
                seen_variants.add(v["id"])
                targets.append((eid, v))
        return targets

    for tok in [t.strip().lower() for t in spec.split(",") if t.strip()]:
        eid = ENGINE_ALIASES.get(tok, tok)
        if eid not in engines:
            valid = ", ".join(sorted(engines.keys()))
            raise ValueError(f"Unknown engine '{tok}'. Available: {valid}, auto, all, none")
        v = pick_variant_for_engine(engines[eid][1], ram_gb)
        if v["id"] not in seen_variants:
            seen_variants.add(v["id"])
            targets.append((eid, v))
    return targets


def resolve_plugin_targets(
    *,
    plugins_spec: str,
    songbench: bool,
    cover_art: bool,
    plugins: dict[str, tuple[Path, dict[str, Any]]],
) -> list[str]:
    tokens = [t.strip().lower() for t in (plugins_spec or "").split(",") if t.strip()]
    if songbench:
        tokens.append("songbench")
    if cover_art:
        tokens.append("coverartgen")
    if not tokens or tokens == ["none"] or tokens == ["off"]:
        return []
    selected: list[str] = []
    for tok in tokens:
        if tok in ("none", "off"):
            continue
        if tok == "all":
            for pid in ("songbench", "coverartgen"):
                if pid in plugins and pid not in selected:
                    selected.append(pid)
            continue
        pid = PLUGIN_ALIASES.get(tok, tok)
        if pid not in plugins:
            valid = ", ".join(sorted(plugins.keys()))
            raise ValueError(f"Unknown plugin '{tok}'. Available: {valid}, all, none")
        if pid not in selected:
            selected.append(pid)
    return selected


def variant_weights_present(models_dir: Path, variant: dict[str, Any]) -> bool:
    folder = models_dir / str(variant["weights_path"])
    include = variant.get("include") or []
    for path in include:
        if str(path).endswith("/"):
            sub = folder / str(path).rstrip("/")
            if not (sub / "config.json").is_file():
                return False
    req = variant.get("required_file")
    if req:
        return (folder / str(req)).is_file()
    if not (folder / "config.json").is_file():
        return False
    idx_file = folder / "model.safetensors.index.json"
    if idx_file.is_file():
        try:
            wm = json.loads(idx_file.read_text(encoding="utf-8")).get("weight_map") or {}
            return bool(wm) and all((folder / f).is_file() for f in set(wm.values()))
        except Exception:
            return False
    return (folder / "model.safetensors").is_file()


def ensure_core_venv(home_dir: Path, uv_bin: Path, *, dry_run: bool) -> Path:
    venv_dir = home_dir / "venv"
    py_bin = venv_dir / "bin" / "python3"
    cfg = venv_dir / "pyvenv.cfg"
    needs_venv = True
    if py_bin.is_file() and cfg.is_file():
        txt = cfg.read_text(encoding="utf-8", errors="ignore")
        want_minor = ".".join(DEFAULT_CORE_PYTHON.split(".")[:2])
        if f"version_info = {want_minor}" in txt:
            needs_venv = False

    if dry_run:
        _log(f"[dry-run] core venv {venv_dir} ({'create + install' if needs_venv else 'verify packages'})")
        return py_bin

    home_dir.mkdir(parents=True, exist_ok=True)
    if needs_venv:
        _log(f"Creating core Python {DEFAULT_CORE_PYTHON} environment at {venv_dir}...")
        if venv_dir.exists():
            shutil.rmtree(venv_dir)
        res = _run([str(uv_bin), "venv", "--python", DEFAULT_CORE_PYTHON, str(venv_dir)])
        if res.returncode != 0:
            raise RuntimeError(f"Failed to create core venv (exit {res.returncode})")

    _log("Ensuring core packages from Resources/requirements.txt...")
    res = _run([str(uv_bin), "pip", "install", "--python", str(py_bin), "-r", str(RESOURCES_DIR / "requirements.txt")])
    if res.returncode != 0:
        raise RuntimeError(f"Failed to install core packages (exit {res.returncode})")
    return py_bin


def ensure_database(py_bin: Path, home_dir: Path, *, dry_run: bool) -> Path:
    db_path = home_dir / "studio.db"
    if dry_run:
        _log(f"[dry-run] studio.py init -> {db_path}")
        return db_path
    _log(f"Initializing MusicStudio database at {db_path}...")
    env = {**os.environ, "MUSICSTUDIO_HOME": str(home_dir), "MUSICSTUDIO_DB": str(db_path)}
    res = _run([str(py_bin), str(STUDIO_CLI), "--db", str(db_path), "init"], env=env)
    if res.returncode != 0:
        raise RuntimeError(f"studio.py init failed (exit {res.returncode})")
    return db_path


def install_engine(
    *,
    source: Path,
    manifest: dict[str, Any],
    engines_dir: Path,
    sdk_dir: Path,
    uv_bin: Path,
    dry_run: bool,
) -> Path:
    eid = manifest["id"]
    ver = str(manifest["version"])
    py_ver = str(manifest.get("python") or DEFAULT_CORE_PYTHON)
    final_dir = engines_dir / eid / ver
    if (final_dir / ".installed").is_file() and (final_dir / "venv" / "bin" / "python3").is_file():
        _log(f"Engine '{eid}' v{ver} already installed.")
        return final_dir
    if dry_run:
        _log(f"[dry-run] install engine {eid} v{ver} (Python {py_ver}) -> {final_dir}")
        return final_dir

    parent = engines_dir / eid
    staging = parent / f".install-{ver}"
    if staging.exists():
        shutil.rmtree(staging)
    parent.mkdir(parents=True, exist_ok=True)
    _log(f"Installing engine '{manifest.get('name', eid)}' v{ver} (Python {py_ver})...")
    try:
        shutil.copytree(source, staging, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
        for fname in ("plugin_rpc.py", "music_engine.py", "music_lora.py"):
            src_sdk = sdk_dir / fname
            if src_sdk.is_file():
                shutil.copy2(src_sdk, staging / "src" / fname)

        venv = staging / "venv"
        py = venv / "bin" / "python3"
        res = _run([str(uv_bin), "venv", "--python", py_ver, str(venv)])
        if res.returncode != 0:
            raise RuntimeError(f"uv venv failed for engine {eid}")

        res = _run([str(uv_bin), "pip", "install", "--python", str(py), "-r", str(staging / "requirements.txt")])
        if res.returncode != 0:
            raise RuntimeError(f"pip install requirements.txt failed for engine {eid}")

        eng_req = staging / "engine-requirements.txt"
        if eng_req.is_file():
            res = _run([str(uv_bin), "pip", "install", "--python", str(py), "--no-deps", "-r", str(eng_req)])
            if res.returncode != 0:
                raise RuntimeError(f"pip install engine-requirements.txt failed for engine {eid}")

        status_res = _run([str(py), str(staging / "src" / "plugin.py"), "status"], cwd=staging)
        if status_res.returncode != 0:
            raise RuntimeError(f"engine {eid} status check failed")

        (staging / ".installed").write_text("", encoding="utf-8")
        if final_dir.exists():
            shutil.rmtree(final_dir)
        staging.rename(final_dir)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise
    return final_dir


def download_weights(
    *,
    py_bin: Path,
    models_dir: Path,
    manifest: dict[str, Any],
    variant: dict[str, Any],
    dry_run: bool,
) -> Path:
    dest = models_dir / str(variant["weights_path"])
    repo_id = str(variant["repo_id"])
    include = variant.get("include")
    allow_patterns: list[str] | None = None
    if isinstance(include, list) and include:
        allow_patterns = [f"{p}*" if str(p).endswith("/") else str(p) for p in include]

    # Companion repos declared on manifest["models"] that are not alternate variants
    # (e.g., m-a-p/YuE2-Vae for YuE2; excludes sibling quantizations like MiniMax-Music3-bf16).
    variant_repos = {str(v.get("repo_id") or "") for v in (manifest.get("engine", {}).get("variants") or [])}
    companions: list[tuple[str, str | None, Path]] = []
    for m in manifest.get("models") or []:
        m_repo = str(m.get("repo") or "")
        if m_repo and m_repo != repo_id and m_repo not in variant_repos:
            companions.append((m_repo, m.get("revision"), models_dir / m_repo))

    if variant_weights_present(models_dir, variant) and all((c_dir / "config.json").is_file() for _, _, c_dir in companions):
        _log(f"Weights for '{variant['id']}' already present at {dest}.")
        return dest

    if dry_run:
        _log(f"[dry-run] download {repo_id} -> {dest} (patterns={allow_patterns or 'all'})")
        for c_repo, c_rev, c_dir in companions:
            _log(f"[dry-run] download companion {c_repo}@{c_rev or 'main'} -> {c_dir}")
        return dest

    models_dir.mkdir(parents=True, exist_ok=True)
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGINGFACE_HUB_TOKEN") or None

    def _fetch(repo: str, local_dir: Path, patterns: list[str] | None, revision: str | None = None) -> None:
        _log(f"Downloading {repo} -> {local_dir}...")
        code = (
            "import json, sys; from huggingface_hub import snapshot_download; "
            "cfg = json.loads(sys.argv[1]); "
            "snapshot_download(**cfg)"
        )
        cfg: dict[str, Any] = {"repo_id": repo, "local_dir": str(local_dir)}
        if patterns:
            cfg["allow_patterns"] = patterns
        if revision:
            cfg["revision"] = revision
        if token:
            cfg["token"] = token
        res = _run([str(py_bin), "-c", code, json.dumps(cfg)])
        if res.returncode != 0:
            raise RuntimeError(f"Failed downloading {repo} (exit {res.returncode})")

    if not variant_weights_present(models_dir, variant):
        _fetch(repo_id, dest, allow_patterns)
    for c_repo, c_rev, c_dir in companions:
        if not (c_dir / "config.json").is_file():
            _fetch(c_repo, c_dir, None, c_rev)
    return dest


def install_plugin(
    *,
    source: Path,
    manifest: dict[str, Any],
    plugins_dir: Path,
    sdk_dir: Path,
    uv_bin: Path,
    dry_run: bool,
) -> Path:
    pid = manifest["id"]
    ver = str(manifest["version"])
    py_ver = str(manifest.get("python") or DEFAULT_CORE_PYTHON)
    final_dir = plugins_dir / pid / ver
    if (final_dir / ".installed").is_file() and (final_dir / "venv" / "bin" / "python3").is_file():
        _log(f"Plugin '{pid}' v{ver} already installed.")
        return final_dir
    if dry_run:
        _log(f"[dry-run] install plugin {pid} v{ver} (Python {py_ver}) + run setup -> {final_dir}")
        return final_dir

    if pid == "songbench":
        _log("Note: SongBench weights are licensed for academic / non-commercial use only (see NOTICE.md).")

    parent = plugins_dir / pid
    staging = parent / f".install-{ver}"
    if staging.exists():
        shutil.rmtree(staging)
    parent.mkdir(parents=True, exist_ok=True)
    _log(f"Installing plugin '{manifest.get('name', pid)}' v{ver} (Python {py_ver})...")
    try:
        shutil.copytree(source, staging, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
        shutil.copy2(sdk_dir / "plugin_rpc.py", staging / "src" / "plugin_rpc.py")
        venv = staging / "venv"
        py = venv / "bin" / "python3"

        res = _run([str(uv_bin), "venv", "--python", py_ver, str(venv)])
        if res.returncode != 0:
            raise RuntimeError(f"uv venv failed for plugin {pid}")
        res = _run([str(uv_bin), "pip", "install", "--python", str(py), "-r", str(staging / "requirements.txt")])
        if res.returncode != 0:
            raise RuntimeError(f"pip install failed for plugin {pid}")

        if final_dir.exists():
            shutil.rmtree(final_dir)
        staging.rename(final_dir)

        setup_cmd = manifest.get("setup") or ["venv/bin/python3", "src/plugin.py", "setup"]
        cmd = [str(final_dir / setup_cmd[0]), *setup_cmd[1:]]
        env = {
            **os.environ,
            "PLUGIN_HOME": str(final_dir),
            "PLUGIN_DATA": str(parent / "data"),
            "PYTHONUNBUFFERED": "1",
        }
        _log(f"Running {pid} weight setup (this downloads pinned plugin weights into {parent / 'data'})...")
        res = _run(cmd, cwd=final_dir, env=env)
        if res.returncode != 0:
            raise RuntimeError(f"{pid} setup failed (exit {res.returncode})")

        (final_dir / ".installed").write_text("", encoding="utf-8")
    except Exception:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise
    return final_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="setup.command",
        description="Headless 1-command bootstrap for MusicStudio on Apple Silicon Macs",
    )
    parser.add_argument(
        "--engine",
        default="auto",
        help="Engine(s) to install: auto (default, picks best for RAM), all, none, or comma-separated ids (acemusic, minimax-music3, yue2)",
    )
    parser.add_argument(
        "--model",
        action="append",
        default=[],
        help="Explicit model variant id(s) to install & download (repeatable, e.g. acemusic:ACE-Music-V1-Flash-bf16)",
    )
    parser.add_argument(
        "--plugins",
        default="none",
        help="Post-processing plugins to install: none (default), all, or comma-separated ids (songbench,coverartgen)",
    )
    parser.add_argument("--songbench", action="store_true", help="Shorthand to install SongBench plugin (academic/non-commercial)")
    parser.add_argument("--cover-art", action="store_true", help="Shorthand to install CoverArtGen plugin")
    parser.add_argument("--skip-weights", action="store_true", help="Install Python environments & engines without downloading model weights")
    parser.add_argument("--build-app", action="store_true", help="Also compile and install /Applications/MusicStudio.app via ./build.command")
    parser.add_argument("--dry-run", action="store_true", help="Show planned setup steps and exit without modifying disk")
    parser.add_argument("--home", type=Path, default=None, help="Override MusicStudio data root (default: ~/.MusicStudio)")
    args = parser.parse_args(argv)

    if platform.system() != "Darwin" or platform.machine() != "arm64":
        _log(f"Warning: MusicStudio MLX engines require Apple Silicon macOS (detected {platform.system()} {platform.machine()}).")

    if not UV_BIN.is_file():
        raise SystemExit(f"Bundled uv binary not found at {UV_BIN}")

    home_dir = (args.home or Path(os.environ.get("MUSICSTUDIO_HOME", Path.home() / ".MusicStudio"))).expanduser().resolve()
    models_dir = Path(os.environ.get("MUSICSTUDIO_MODELS_DIR", home_dir / "models")).expanduser().resolve()
    engines_dir = Path(os.environ.get("MUSICSTUDIO_ENGINES_DIR", home_dir / "engines")).expanduser().resolve()
    plugins_dir = Path(os.environ.get("MUSICSTUDIO_PLUGINS_DIR", home_dir / "plugins")).expanduser().resolve()
    sdk_dir = RESOURCES_DIR / "plugins" / "sdk"

    ram_gb = physical_ram_gb()
    bundled_engines = load_bundled_engines(RESOURCES_DIR / "engines")
    bundled_plugins = load_bundled_plugins(RESOURCES_DIR / "plugins")

    engine_targets = resolve_engine_targets(
        engine_spec=args.engine,
        model_ids=args.model,
        ram_gb=ram_gb,
        engines=bundled_engines,
    )
    plugin_targets = resolve_plugin_targets(
        plugins_spec=args.plugins,
        songbench=bool(args.songbench),
        cover_art=bool(args.cover_art),
        plugins=bundled_plugins,
    )

    _log(f"Detected {ram_gb:.0f} GB unified memory | home={home_dir}")
    py_bin = ensure_core_venv(home_dir, UV_BIN, dry_run=args.dry_run)
    db_path = ensure_database(py_bin, home_dir, dry_run=args.dry_run)

    installed_engines: list[str] = []
    selected_models: list[str] = []
    for eid, variant in engine_targets:
        source, manifest = bundled_engines[eid]
        if eid not in installed_engines:
            install_engine(
                source=source,
                manifest=manifest,
                engines_dir=engines_dir,
                sdk_dir=sdk_dir,
                uv_bin=UV_BIN,
                dry_run=args.dry_run,
            )
            installed_engines.append(eid)
        if not args.skip_weights:
            download_weights(
                py_bin=py_bin,
                models_dir=models_dir,
                manifest=manifest,
                variant=variant,
                dry_run=args.dry_run,
            )
        selected_models.append(str(variant["id"]))

    installed_plugins: list[str] = []
    for pid in plugin_targets:
        source, manifest = bundled_plugins[pid]
        install_plugin(
            source=source,
            manifest=manifest,
            plugins_dir=plugins_dir,
            sdk_dir=sdk_dir,
            uv_bin=UV_BIN,
            dry_run=args.dry_run,
        )
        installed_plugins.append(pid)

    # Refresh model availability in SQLite after downloads
    if not args.dry_run:
        env = {
            **os.environ,
            "MUSICSTUDIO_HOME": str(home_dir),
            "MUSICSTUDIO_DB": str(db_path),
            "MUSICSTUDIO_MODELS_DIR": str(models_dir),
            "MUSICSTUDIO_ENGINES_DIR": str(engines_dir),
            "MUSICSTUDIO_PLUGINS_DIR": str(plugins_dir),
        }
        _run([str(py_bin), str(STUDIO_CLI), "--db", str(db_path), "models"], env=env, capture=True)

    if args.build_app and not args.dry_run:
        _log("Building and deploying /Applications/MusicStudio.app...")
        res = _run(["bash", str(REPO_ROOT / "build.command")], cwd=REPO_ROOT)
        if res.returncode != 0:
            raise RuntimeError(f"build.command failed (exit {res.returncode})")

    primary_model = selected_models[0] if selected_models else ""
    plug_flag = f" --plugins {','.join(installed_plugins)}" if installed_plugins else ""
    summary = {
        "status": "dry_run" if args.dry_run else "ready",
        "ram_gb": ram_gb,
        "home": str(home_dir),
        "python": str(py_bin),
        "studio_cli": str(STUDIO_CLI),
        "engines": installed_engines,
        "models": selected_models,
        "plugins": installed_plugins,
        "example_generate": (
            f'"{py_bin}" "{STUDIO_CLI}" generate --model {primary_model} '
            f'--title "Test Track" --caption "Atmospheric electronic, 120 BPM, F minor" '
            f'--duration 60{plug_flag}'
            if primary_model else ""
        ),
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, RuntimeError) as err:
        print(f"setup error: {err}", file=sys.stderr)
        sys.exit(1)
