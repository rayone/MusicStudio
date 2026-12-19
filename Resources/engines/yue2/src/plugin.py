"""YuE2 music engine (docs/ENGINE_PLUGINS.md, capabilities music.generate and music.plan).

Shares `MusicEngine` (`music_engine.py`) with all other music engines for request/control/LoRA
validation, atomic WAV output, result formatting, and JSON-RPC/CLI serving, diverging only for
YuE2's tagline formatting, VAE/conversion manifest preparation, symbolic score-only planning,
and `lyra` execution.
"""
from __future__ import annotations

from collections import deque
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

from music_engine import MusicEngine, RenderContext, RenderResult  # noqa: E402
import music_lora  # noqa: E402
import plugin_rpc as rpc  # noqa: E402

VAE_REPO = "m-a-p/YuE2-Vae"
# Cap the ABC planner: 1200 stopped near 90 s and 4000 overran the 360 s render limit; 3200 targets ~4-5 min.
ABC_MAX_TOKENS = {"full": 3200, "melody": 2200}
# Semantic frames run at 48000 / 1920 = 25 Hz.
PREVIEW_LIMIT_FRAMES = {"60s": 1500, "120s": 3000, "180s": 4500}

_PROGRESS = re.compile(
    r"\[YuE2\] (?P<state>\w+)[^:]*? (?P<what>Planning score|Generating song|"
    r"Synthesizing audio|Decoding audio): (?P<rest>.*)"
)
_STAGES = {
    "Planning score": "plan",
    "Generating song": "tokens",
    "Synthesizing audio": "render",
    "Decoding audio": "decode",
}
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


def generation_text(caption: str, lyrics: str, instrumental: bool, time_wish_sec: float) -> tuple[str, str, bool]:
    lyrics = lyrics.strip()
    instrumental = instrumental or lyrics.lower() in ("", "[instrumental]")
    style = caption_to_style(caption)
    if instrumental and time_wish_sec > 0:
        # A tag conditions planning and rendering without cutting off the model's ending.
        style += f", about {time_wish_sec:g} seconds long"
    return style, "[Instrumental]" if instrumental else lyrics, instrumental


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


def _run_lyra(cmd: list[str], job: rpc.Job | None) -> None:
    tail: deque[str] = deque(maxlen=30)
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "TQDM_DISABLE": "1"}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, env=env)
    last = (None, -1.0)
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.strip()
        if not line:
            continue
        tail.append(line)
        print(line, file=sys.stderr, flush=True)
        if job is not None and job.cancelled:
            proc.terminate()
            proc.wait(timeout=10)
            job.check()
        m = _PROGRESS.search(line)
        if m and job is not None:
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


class YuE2Engine(MusicEngine):
    prog_name = "yue2-engine"
    required_module = "lyra.cli"
    missing_package = "mlx-yue"
    resolve_model_dir = False

    def check_model_files(self, model_dir: Path, models_dir: Path | None, settings: dict) -> None:
        if not (model_dir / "conversion.json").is_file():
            raise rpc.PluginError(rpc.NOT_SET_UP, "The YuE2 model folder is missing or not converted")
        precision = settings["precision"]
        if not (model_dir / f"ar-{precision}.safetensors").is_file():
            raise rpc.PluginError(rpc.NOT_SET_UP, f"YuE2 {precision} weights are not downloaded")

    def synthesize(self, ctx: RenderContext, job: rpc.Job | None) -> RenderResult:
        precision = ctx.settings["precision"]
        ode_method = ctx.settings.get("ode_method", "midpoint")
        preview_limit = ctx.settings.get("preview_limit", "full")
        abc = (ctx.settings.get("abc") or "").strip()
        cot = ctx.settings["cot"]
        if abc and cot == "off":
            cot = "melody"

        style, lyrics, instrumental = generation_text(
            ctx.caption, ctx.lyrics, ctx.instrumental, ctx.settings.get("time_wish_sec", 0)
        )
        vae_dir = find_vae(ctx.model_dir, ctx.models_dir)
        prepare_conversion(ctx.model_dir)

        workdir = Path(tempfile.mkdtemp(prefix="yue2-engine-"))
        try:
            stage_dir = workdir / "out"
            request_payload: dict = {
                "generation_config": {
                    "ode_steps": ctx.settings["steps"],
                    "ode_method": ode_method,
                }
            }
            if cot in ABC_MAX_TOKENS and not abc:
                request_payload["abc_sampling"] = {"max_tokens": ABC_MAX_TOKENS[cot]}
            if preview_limit in PREVIEW_LIMIT_FRAMES:
                request_payload["semantic_sampling"] = {"max_tokens": PREVIEW_LIMIT_FRAMES[preview_limit]}

            request_file = workdir / "request.json"
            request_file.write_text(json.dumps(request_payload), encoding="utf-8")

            descriptor_file = workdir / "lora.json"
            descriptor_file.write_text(
                json.dumps({key: ctx.params[key] for key in ctx.layouts}),
                encoding="utf-8",
            )
            cmd = [
                sys.executable, str(_SRC / "yue2_lora.py"), str(descriptor_file),
                "generate", "--request", str(request_file),
                "--model", str(ctx.model_dir), "--vae", str(vae_dir), "--precision", precision,
                "--mode", cot, "--style", style, "--lyrics", lyrics, "--seed", str(ctx.seed),
                "--cfg-scale", str(float(ctx.settings["guidance"])), "--output", str(stage_dir), "--offline",
            ]
            if abc:
                abc_file = workdir / "input.abc"
                abc_file.write_text(abc, encoding="utf-8")
                cmd += ["--abc", str(abc_file)]

            _run_lyra(cmd, job)

            result = json.loads((stage_dir / "result.json").read_text(encoding="utf-8"))
            if any((result.get("weights") or {}).get(key) != value for key, value in ctx.provenance.items()):
                raise rpc.PluginError(rpc.JOB_FAILED, "YuE2 did not apply the requested adapters")
            audio = stage_dir / "audio.flac"
            if not audio.is_file():
                audio = stage_dir / "audio.wav"
            if not audio.is_file():
                raise rpc.PluginError(rpc.JOB_FAILED, "YuE2 finished without writing audio")

            import soundfile as sf
            samples, sample_rate = sf.read(str(audio), dtype="float32", always_2d=True)
            self.commit_wav(
                ctx.output_path,
                lambda partial: sf.write(str(partial), samples, sample_rate, subtype="PCM_24", format="WAV"),
            )

            sidecars: list[str] = []
            score = stage_dir / "score.abc"
            if score.is_file():
                abc_out = ctx.output_path.with_suffix(".abc")
                shutil.copyfile(score, abc_out)
                sidecars.append(str(abc_out))

            timing = result.get("timing") or {}
            stages = {
                "plan": (timing.get("abc") or {}).get("seconds"),
                "tokens": (timing.get("semantic") or {}).get("seconds"),
                "render": timing.get("nar_seconds"),
                "decode": timing.get("vae_seconds"),
            }
            return RenderResult(
                duration_sec=len(samples) / sample_rate,
                sample_rate=int(sample_rate),
                instrumental=instrumental,
                truncated=bool((result.get("truncated") or {}).get("semantic")),
                used_extra={
                    "cot": cot,
                    "ode_method": ode_method,
                    "preview_limit": preview_limit,
                    "precision": precision,
                    "style": style,
                    "lyrics": lyrics,
                    "max_duration_sec": self.engine_spec["max_duration_sec"],
                },
                stages=stages,
                sidecar_files=sidecars,
                model_info={"path": str(ctx.model_dir), "decoder": str(vae_dir)},
            )
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def plan_score(self, params: dict, job: rpc.Job | None) -> dict:
        """Compose only the symbolic ABC score (`music.plan/1`), skipping audio rendering."""
        raw_model_dir = Path(str(params.get("model_dir") or "")).expanduser()
        model_dir = raw_model_dir.resolve() if self.resolve_model_dir else raw_model_dir
        models_dir = Path(params["models_dir"]).expanduser() if params.get("models_dir") else None

        seed = params.get("seed", 0)
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise rpc.PluginError(rpc.INVALID_PARAMS, "seed must be a whole number of 0 or more")

        settings = self.resolve_settings(params)
        cot = settings["cot"] if settings["cot"] != "off" else "melody"
        precision = settings["precision"]

        caption = str(params.get("caption") or "").strip()
        raw_lyrics = str(params.get("lyrics") or "").strip()
        instrumental = bool(params.get("instrumental")) or raw_lyrics.lower() in ("", "[instrumental]")
        style, lyrics, instrumental = generation_text(
            caption, raw_lyrics, instrumental, settings.get("time_wish_sec", 0)
        )

        self.check_model_files(model_dir, models_dir, settings)
        vae_dir = find_vae(model_dir, models_dir)
        prepare_conversion(model_dir)

        try:
            layouts = music_lora.request_layouts(params, self.family)
        except FileNotFoundError as error:
            raise rpc.PluginError(rpc.NOT_SET_UP, rpc.short_message(error)) from error
        except (ValueError, OSError) as error:
            raise rpc.PluginError(rpc.INVALID_PARAMS, rpc.short_message(error)) from error
        provenance = music_lora.adapter_provenance(params, layouts)

        started = time.monotonic()
        workdir = Path(tempfile.mkdtemp(prefix="yue2-plan-"))
        try:
            stage_dir = workdir / "out"
            request_file = workdir / "request.json"
            request_file.write_text(
                json.dumps({"abc_sampling": {"max_tokens": ABC_MAX_TOKENS[cot]}}),
                encoding="utf-8",
            )
            descriptor_file = workdir / "lora.json"
            descriptor_file.write_text(
                json.dumps({key: params[key] for key in layouts}),
                encoding="utf-8",
            )
            cmd = [
                sys.executable, str(_SRC / "yue2_lora.py"), str(descriptor_file),
                "plan", "--request", str(request_file),
                "--model", str(model_dir), "--vae", str(vae_dir), "--precision", precision,
                "--mode", cot, "--style", style, "--lyrics", lyrics, "--seed", str(seed),
                "--cfg-scale", str(float(settings["guidance"])), "--output", str(stage_dir), "--offline",
            ]
            _run_lyra(cmd, job)

            score_file = stage_dir / "score.abc"
            plan_file = stage_dir / "plan.json"
            if not score_file.is_file():
                raise rpc.PluginError(rpc.JOB_FAILED, "YuE2 finished planning without writing an ABC score")
            abc_text = score_file.read_text(encoding="utf-8")
            plan_meta = json.loads(plan_file.read_text(encoding="utf-8")) if plan_file.is_file() else {}
            elapsed = round(time.monotonic() - started, 2)
            plan_sec = (plan_meta.get("timing") or {}).get("seconds")
            return {
                "schema": "music.plan/1",
                "abc": abc_text,
                "cot": cot,
                "seed": seed,
                "instrumental": instrumental,
                "truncated": bool(plan_meta.get("truncated")),
                "stages": {"plan": round(float(plan_sec if isinstance(plan_sec, (int, float)) else elapsed), 2)},
                "used": {
                    "cot": cot,
                    "guidance": settings["guidance"],
                    "precision": precision,
                    "style": style,
                    "lyrics": lyrics,
                    **provenance,
                },
                "elapsed_sec": elapsed,
            }
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


ENGINE_INSTANCE = YuE2Engine(_SRC.parent / "plugin.json")
generate = ENGINE_INSTANCE.generate
plan_score = ENGINE_INSTANCE.plan_score
status = ENGINE_INSTANCE.status
main = ENGINE_INSTANCE.main


if __name__ == "__main__":
    sys.exit(main())
