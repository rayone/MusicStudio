"""YuE2 music engine (docs/ENGINE_PLUGINS.md, capability music.generate).

Runs the YuE2 engine (lyra) in this plugin's own Python environment.

    plugin.py serve                    JSON-RPC session on stdin/stdout (what the host runs)
    plugin.py status                   is the engine installed
    plugin.py music.generate PARAMS    one song; PARAMS is a JSON file of music.generate params
"""
from __future__ import annotations

import argparse
from collections import deque
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

_SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(_SRC))
if not (_SRC / "plugin_rpc.py").is_file():  # running from the source tree, not an install
    sys.path.insert(0, str(_SRC.parents[2] / "plugins" / "sdk"))

import plugin_rpc as rpc  # noqa: E402
import music_lora  # noqa: E402

MANIFEST = json.loads((_SRC.parent / "plugin.json").read_text(encoding="utf-8"))
VERSION = MANIFEST["version"]
ENGINE = MANIFEST["engine"]
CONTROLS = {c["name"]: c for c in ENGINE["controls"]}
VAE_REPO = "m-a-p/YuE2-Vae"

# "[YuE2] Running Generating song: 511 tokens | ...", "[YuE2] Finished (generation limit reached) ..."
_PROGRESS = re.compile(r"\[YuE2\] (?P<state>\w+)[^:]*? (?P<what>Planning score|Generating song|"
                       r"Synthesizing audio|Decoding audio): (?P<rest>.*)")
_STAGES = {"Planning score": "plan", "Generating song": "tokens",
           "Synthesizing audio": "render", "Decoding audio": "decode"}
_ERROR_PREFIXES = ("ValueError:", "RuntimeError:", "FileNotFoundError:", "MemoryError:", "KeyError:")


def caption_to_style(caption: str) -> str:
    """YuE2 takes a one-line style tagline: keep the short values of a structured caption."""
    lines = [ln.strip() for ln in caption.splitlines() if ln.strip()]
    bits = []
    for ln in lines:
        lower = ln.lower()
        if lower.endswith(":") and ("metadata" in lower or "vocal" in lower or "arrangement" in lower):
            continue
        if ":" in ln:
            value = ln.partition(":")[2].strip()
            if value and len(value) < 80:
                bits.append(value)
        elif len(ln) < 80 and not ln.startswith("["):
            bits.append(ln)
    if bits:
        return ", ".join(bits[:6])
    return lines[0] if lines else "indie pop, acoustic guitar, warm vocal"


def particle_style(style: str, name: str, instrumental: bool) -> str:
    effect = name.removeprefix("Particle: ")
    tags = [tag.strip() for tag in style.split(",") if tag.strip()]
    if effect in ("Male", "Female"):
        if instrumental:
            return style
        opposite = "female" if effect == "Male" else "male"
        registers = "soprano|alto" if opposite == "female" else "tenor|baritone|bass"
        conflicting_voice = re.compile(rf"\b(?:{opposite}|(?:{registers})\s+(?:vocal|voice))\b", re.I)
        return ", ".join([f"{effect.lower()} lead vocal", *(tag for tag in tags if not conflicting_voice.search(tag))])
    # A genre slider should not compete with the old genre and instrumentation.
    # Retain the timing, key, language and voice rather than the old arrangement.
    context = re.compile(r"\bbpm\b|^[A-G][#♭b]?\s+(?:minor|major)$|\b(?:vocal|voice|choir|instrumental)\b", re.I)
    keep = [tag for tag in tags if context.search(tag)]
    if tags and re.fullmatch(r"[A-Za-z]+", tags[0]) and len(tags) > 1 and re.search(r"\bbpm\b", tags[1], re.I):
        keep.insert(0, tags[0])
    return ", ".join([effect, *keep])


def prepare_conversion(model_dir: Path) -> None:
    """Drop optional-precision entries whose files are absent: the engine validates the whole
    conversion manifest, and a stale 8-bit or 4-bit record must not block an intact bf16 model."""
    manifest_path = model_dir / "conversion.json"
    for stray in model_dir.rglob(".DS_Store"):
        stray.unlink(missing_ok=True)
    manifest = json.loads(manifest_path.read_text("utf-8"))
    precisions, files = manifest.get("precisions"), manifest.get("files")
    if not isinstance(precisions, dict) or not isinstance(files, dict):
        raise rpc.PluginError(rpc.BAD_INPUT, "The YuE2 conversion manifest is malformed")
    changed = False
    for precision in ("8bit", "4bit"):
        filename = f"ar-{precision}.safetensors"
        if precision in precisions and not (model_dir / filename).is_file():
            precisions.pop(precision, None)
            files.pop(filename, None)
            changed = True
    if changed:
        temporary = manifest_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", "utf-8")
        os.replace(temporary, manifest_path)


def find_vae(model_dir: Path, models_dir: Path | None) -> Path:
    roots = [r for r in (models_dir, model_dir.parent.parent) if r is not None]
    candidates = [root / VAE_REPO for root in roots] + [root / "YuE2-Vae" for root in roots]
    for c in candidates:
        if (c / "config.json").is_file() and ((c / "model.safetensors").is_file() or (c / "vae.safetensors").is_file()):
            return c
    raise rpc.PluginError(rpc.NOT_SET_UP, f"The YuE2 decoder ({VAE_REPO}) is not downloaded")


def _settings(params: dict) -> dict:
    preset = params.get("preset", "default")
    if preset not in ENGINE["presets"]:
        raise rpc.PluginError(rpc.INVALID_PARAMS, f"Unknown preset '{preset}'")
    settings = {c["name"]: c["default"] for c in ENGINE["controls"] if "default" in c}
    settings.update(ENGINE["presets"][preset])
    options = params.get("options") or {}
    if not isinstance(options, dict):
        raise rpc.PluginError(rpc.INVALID_PARAMS, "options must be an object")
    for name, value in options.items():
        control = CONTROLS.get(name)
        if control is None:
            raise rpc.PluginError(rpc.INVALID_PARAMS, f"Unknown option '{name}'")
        if control and control["type"] == "number":
            if not isinstance(value, (int, float)) or not control["min"] <= value <= control["max"]:
                raise rpc.PluginError(rpc.INVALID_PARAMS, f"{name} must be {control['min']}–{control['max']}")
        if control and control["type"] == "choice" and value not in control["values"]:
            raise rpc.PluginError(rpc.INVALID_PARAMS, f"{name} must be one of {', '.join(control['values'])}")
        settings[name] = value
    if not isinstance(settings.get("steps"), int):
        raise rpc.PluginError(rpc.INVALID_PARAMS, "steps must be a whole number")
    settings["preset"] = preset
    return settings


def generate(params: dict, job: rpc.Job) -> dict:
    output = params.get("output_path")
    if not isinstance(output, str) or not output.lower().endswith(".wav"):
        raise rpc.PluginError(rpc.INVALID_PARAMS, "output_path must be a .wav path")
    output_path = Path(output).expanduser().resolve()
    model_dir = Path(str(params.get("model_dir") or "")).expanduser()
    if not (model_dir / "conversion.json").is_file():
        raise rpc.PluginError(rpc.NOT_SET_UP, "The YuE2 model folder is missing or not converted")
    models_dir = Path(params["models_dir"]).expanduser() if params.get("models_dir") else None
    seed = params.get("seed", 0)
    if not isinstance(seed, int) or seed < 0:
        raise rpc.PluginError(rpc.INVALID_PARAMS, "seed must be a whole number of 0 or more")
    settings = _settings(params)
    precision = settings["precision"]
    if not (model_dir / f"ar-{precision}.safetensors").is_file():
        raise rpc.PluginError(rpc.NOT_SET_UP, f"YuE2 {precision} weights are not downloaded")
    try:
        layouts = music_lora.request_layouts(params, "yue2")
    except FileNotFoundError as error:
        raise rpc.PluginError(rpc.NOT_SET_UP, rpc.short_message(error)) from error
    except (ValueError, OSError) as error:
        raise rpc.PluginError(rpc.INVALID_PARAMS, rpc.short_message(error)) from error
    provenance = music_lora.adapter_provenance(params, layouts)

    caption = str(params.get("caption") or "")
    lyrics = str(params.get("lyrics") or "").strip()
    instrumental = bool(params.get("instrumental")) or not lyrics
    lyrics = "[Instrumental]" if instrumental else lyrics
    style = caption_to_style(caption)
    particle = params.get("particle")
    active_particle = particle is not None and particle["strengths"]["ar"] > 0
    if active_particle:
        style = particle_style(style, particle["name"], instrumental)
    vae_dir = find_vae(model_dir, models_dir)
    prepare_conversion(model_dir)

    workdir = Path(tempfile.mkdtemp(prefix="yue2-engine-"))
    stage_dir = workdir / "out"
    request_file = workdir / "request.json"
    # The engine has no flag for its step count; it takes it from a request file.
    request_file.write_text(json.dumps({"generation_config": {"ode_steps": settings["steps"]}}))
    cmd = [sys.executable, "-m", "lyra.cli", "generate", "--request", str(request_file),
           "--model", str(model_dir), "--vae", str(vae_dir), "--precision", precision,
           "--mode", settings["cot"], "--style", style, "--lyrics", lyrics, "--seed", str(seed),
           "--cfg-scale", str(float(settings["guidance"])), "--output", str(stage_dir), "--offline"]
    if layouts:
        descriptor_file = workdir / "lora.json"
        descriptor_file.write_text(json.dumps({key: params[key] for key in layouts}), encoding="utf-8")
        cmd = [sys.executable, str(_SRC / "yue2_lora.py"), str(descriptor_file), *cmd[3:]]
    abc = settings.get("abc")
    # A reused ABC score locks the original melody and chords ahead of the adapter.
    # Keep the requested planning mode, but plan from the steered prompt instead.
    if abc and settings["cot"] != "off" and not active_particle:
        abc_file = workdir / "input.abc"
        abc_file.write_text(abc, encoding="utf-8")
        cmd += ["--abc", str(abc_file)]

    started = time.monotonic()
    tail: deque[str] = deque(maxlen=30)
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "TQDM_DISABLE": "1"}
    try:
        # text=True turns the engine's carriage-return progress bars into separate lines.
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, env=env)
        last = (None, -1.0)
        for raw in proc.stdout:
            line = raw.strip()
            if not line:
                continue
            tail.append(line)
            print(line, file=sys.stderr, flush=True)
            if job.cancelled:
                proc.terminate()
                proc.wait(timeout=10)
                job.check()
            m = _PROGRESS.search(line)
            if m:
                stage = _STAGES[m.group("what")]
                frac = re.search(r"(\d+)/(\d+)", m.group("rest"))
                fraction = int(frac.group(1)) / int(frac.group(2)) if frac and int(frac.group(2)) else None
                if stage != last[0] or (fraction is not None and fraction - last[1] >= 0.05):
                    job.progress(stage, fraction, m.group("rest").split("|")[0].strip())
                    last = (stage, fraction if fraction is not None else -1.0)
        proc.wait()
        if proc.returncode != 0:
            detail = next((ln for ln in reversed(tail) if ln.startswith(_ERROR_PREFIXES)),
                          tail[-1] if tail else f"exit {proc.returncode}")
            raise rpc.PluginError(rpc.JOB_FAILED, f"YuE2 failed: {detail}"[:240])

        result = json.loads((stage_dir / "result.json").read_text(encoding="utf-8"))
        if any((result.get("weights") or {}).get(key) != value for key, value in provenance.items()):
            raise rpc.PluginError(rpc.JOB_FAILED, "YuE2 did not apply the requested adapters")
        audio = stage_dir / "audio.flac"
        if not audio.is_file():
            audio = stage_dir / "audio.wav"
        if not audio.is_file():
            raise rpc.PluginError(rpc.JOB_FAILED, "YuE2 finished without writing audio")
        import soundfile as sf
        samples, sample_rate = sf.read(str(audio), dtype="float32", always_2d=True)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        partial = output_path.with_name(output_path.name + ".part")
        sf.write(str(partial), samples, sample_rate, subtype="PCM_16", format="WAV")
        os.replace(partial, output_path)
        sidecars = []
        score = stage_dir / "score.abc"
        if score.is_file():
            abc_out = output_path.with_suffix(".abc")
            shutil.copyfile(score, abc_out)
            sidecars.append(str(abc_out))

        timing = result.get("timing") or {}
        stages = {"plan": (timing.get("abc") or {}).get("seconds"),
                  "tokens": (timing.get("semantic") or {}).get("seconds"),
                  "render": timing.get("nar_seconds"), "decode": timing.get("vae_seconds")}
        return {
            "schema": "music.generate/1",
            "output_path": str(output_path),
            "duration_sec": round(len(samples) / sample_rate, 3),
            "sample_rate": int(sample_rate),
            "seed": seed,
            "preset": settings["preset"],
            "instrumental": instrumental,
            "truncated": bool((result.get("truncated") or {}).get("semantic")),
            "used": {"steps": settings["steps"], "guidance": float(settings["guidance"]), "cot": settings["cot"],
                     "precision": precision, "style": style, "lyrics": lyrics,
                     "max_duration_sec": ENGINE["max_duration_sec"], **provenance},
            "stages": {k: round(v, 2) for k, v in stages.items() if isinstance(v, (int, float))},
            "sidecar_files": sidecars,
            "model": {"path": str(model_dir), "decoder": str(vae_dir)},
            "elapsed_sec": round(time.monotonic() - started, 2),
        }
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def status(_params: dict, _job: rpc.Job) -> dict:
    ready = importlib.util.find_spec("lyra.cli") is not None
    return {"ready": ready, "missing": [] if ready else ["mlx-yue"],
            "message": "YuE2 engine is installed" if ready else "The YuE2 engine package is not installed"}


def main() -> int:
    proto = rpc.claim_stdout()  # before anything that might print
    parser = argparse.ArgumentParser(prog="yue2-engine")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve")
    sub.add_parser("status")
    p_gen = sub.add_parser("music.generate", help="one song (the music.generate capability)")
    p_gen.add_argument("params", help="JSON file holding the music.generate params")
    args = parser.parse_args()

    if args.command == "serve":
        info = {"id": MANIFEST["id"], "version": VERSION, "capabilities": ["music.generate"], "models": []}
        # Weights are managed by the host's model manager, so setup only reports readiness.
        handlers = {"music.generate": generate, "status": status, "setup": status}
        return rpc.Server(proto, info, handlers).run()
    if args.command == "status":
        state = status({}, None)
        proto.write(json.dumps(state) + "\n")
        return 0 if state["ready"] else 1
    params = json.loads(Path(args.params).read_text(encoding="utf-8"))
    return rpc.run_once(proto, generate, params)


if __name__ == "__main__":
    sys.exit(main())
