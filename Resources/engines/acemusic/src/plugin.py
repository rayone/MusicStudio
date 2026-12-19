"""ACE Music V1 Flash engine (docs/ENGINE_PLUGINS.md, capabilities music.generate and music.plan).

Runs the acemusic package in-process: its Pipeline starts the language-model and audio worker
processes (MLX on Apple silicon), streams one Session, and the engine writes the finished WAV.

    plugin.py serve                      JSON-RPC session on stdin/stdout
    plugin.py status                     is the acemusic package installed
    plugin.py music.generate PARAMS      one song; stdout holds the result JSON
    plugin.py music.plan PARAMS          the score only (ABC), no audio
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import sys
import tempfile

_SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(_SRC))
if not (_SRC / "plugin_rpc.py").is_file():  # running from the source tree, not an install
    sys.path.insert(0, str(_SRC.parents[2] / "plugins" / "sdk"))

from music_engine import MusicEngine, RenderContext, RenderResult  # noqa: E402
import plugin_rpc as rpc  # noqa: E402

TOKEN_RATE_HZ = 25  # music tokens per second of audio
# Language-model folder and MLX weight width for each variant precision. Only BF16 ships.
PRECISIONS = {"bf16": ("lm", 16)}
SAMPLING_STAGES = ("plan", "abc", "music")
SAMPLING_FIELDS = ("temperature", "top_k", "top_p", "penalty", "window")


def build_options(settings: dict, *, caption: str, lyrics: str, seed: int, duration: float,
                  score: str = "", music: bool = True) -> dict:
    """The acemusic request for one job, before `acemusic.options.validate_options`.

    Every manifest control maps onto one request field; "auto" and 0 leave a value to the plan.
    """
    request: dict = {
        "caption": caption,
        "lyrics": lyrics,
        "seed": int(seed),
        "music": music,
        "abc": settings.get("cot", "full") != "off" or not music,
        "steps": int(settings["steps"]),
        "cfg_scale": float(settings["guidance"]),
        "sampler": settings.get("sampler", "ab3"),
        "redo": int(settings.get("redo", "16")),
        "score_batch": int(settings.get("score_batch", "4")),
        "streaming": settings.get("render", "streamed") == "streamed",
        "fixed_window": True,
    }
    if settings.get("length", "target") == "target":
        request["duration"] = float(duration)
    else:
        request["max_duration"] = float(duration)
    bpm = float(settings.get("bpm") or 0)
    if bpm > 0:
        request["bpm"] = bpm
    for name in ("keyscale", "timesignature"):
        value = str(settings.get(name) or "auto")
        if value != "auto":
            request[name] = value
    if score.strip():
        request["score"] = score
    request["sampling"] = {
        stage: {field: settings[f"{stage}_{field}"] for field in SAMPLING_FIELDS if f"{stage}_{field}" in settings}
        for stage in SAMPLING_STAGES
    }
    return request


def worker_settings(settings: dict) -> dict:
    """Process-level choices: loop depth (environment), drafting and staging (worker flags)."""
    def draft(name: str) -> int | None:
        value = str(settings.get(name, "auto"))
        return None if value == "auto" else int(value)

    return {
        "loop_depth": str(settings.get("loop_depth", "2")),
        "draft_text": draft("draft_text"),
        "draft_music": draft("draft_music"),
        "staged": settings.get("memory", "overlap") == "staged",
    }


class AceMusicEngine(MusicEngine):
    prog_name = "acemusic-engine"
    required_module = "acemusic"
    missing_package = "acemusic"
    require_caption = True

    def check_model_files(self, model_dir: Path, models_dir: Path | None, settings: dict) -> None:
        folder = PRECISIONS[settings["precision"]][0]
        for name in (folder, "drafter", "dit", "decoder"):
            if not (model_dir / name / "config.json").is_file():
                raise rpc.PluginError(rpc.NOT_SET_UP, f"ACE Music {name}/ is not downloaded in {model_dir}")

    # --- running one session ---------------------------------------------------------------

    def _worker_args(self, model_dir: Path, settings: dict, process: dict) -> argparse.Namespace:
        from acemusic.backend import add_model_arguments

        parser = argparse.ArgumentParser()
        add_model_arguments(parser)
        args = parser.parse_args([])
        folder, bits = PRECISIONS[settings["precision"]]
        args.models = model_dir
        args.target = model_dir / folder
        args.bits = bits
        args.backend = "mlx"
        args.lm_backend = "mlx"
        args.draft_text = process["draft_text"]
        args.draft_music = process["draft_music"]
        return args

    def _run(self, ctx_model_dir: Path, settings: dict, request: dict, job: rpc.Job | None,
             expected_seconds: float | None):
        from acemusic.backend import worker_commands
        from acemusic.host.logging_setup import configure
        from acemusic.options import validate_options
        from acemusic.pipeline import Pipeline
        from acemusic.session import Session

        configure("engine")
        process = worker_settings(settings)
        os.environ["ACEMUSIC_LOOP_DEPTH"] = process["loop_depth"]
        try:
            options = validate_options(request)
        except ValueError as error:
            raise rpc.PluginError(rpc.INVALID_PARAMS, rpc.short_message(error)) from error
        total_tokens = int(expected_seconds * TOKEN_RATE_HZ) if expected_seconds else 0
        engine = self

        class ReportingSession(Session):
            """Forwards the session's events to the host as contract progress stages."""

            def emit(self, event: str, **fields):
                super().emit(event, **fields)
                if job is None:
                    return
                if job.cancelled:
                    self.request_cancel()
                    return
                try:
                    engine._report(job, event, fields, total_tokens)
                except rpc.PluginError:
                    self.request_cancel()

        root = Path(tempfile.mkdtemp(prefix="acemusic-engine-"))
        try:
            args = self._worker_args(ctx_model_dir, settings, process)
            session = ReportingSession(root, options)
            pipeline = Pipeline(worker_commands(args), session.directory / "logs", staged=process["staged"])
            try:
                pipeline.run(session)
            finally:
                pipeline.close()
            if job is not None:
                job.check()
            if session.status != "complete":
                error = next((e.get("message") for e in reversed(session.events) if e["event"] == "error"), "")
                raise rpc.PluginError(rpc.JOB_FAILED, f"ACE Music {session.status}: {error}"[:240])
            return session, root, options, process
        except BaseException:
            shutil.rmtree(root, ignore_errors=True)
            raise

    @staticmethod
    def _report(job: rpc.Job, event: str, fields: dict, total_tokens: int) -> None:
        if event == "lm_progress":
            stage, tokens = fields.get("stage"), int(fields.get("tokens") or 0)
            if stage == "music":
                if total_tokens:
                    job.progress("tokens", min(tokens / total_tokens, 1.0), f"{tokens}/{total_tokens} frames")
                else:
                    job.progress("tokens", None, f"{tokens} music tokens")
            else:
                job.progress("plan", None, f"{'score' if stage == 'abc' else 'plan'}: {tokens} tokens")
        elif event == "dit":
            job.progress("render", None, f"chunk {int(fields.get('end', 0)) // 768 + 1}")
        elif event == "decoder":
            job.progress("decode", None, f"{int(fields.get('end', 0)) / TOKEN_RATE_HZ:.0f} s decoded")

    @staticmethod
    def _summary(session) -> dict:
        events = session.events
        metadata = next((e.get("condition") or e.get("metadata") or {} for e in reversed(events)
                         if e["event"] == "metadata"), {})
        ends = [e for e in events if e["event"] == "stage_end"]
        score = (session.state or {}).get("abc") or next(
            (e["text"] for e in reversed(events) if e["event"] in ("abc_final", "abc")), "")
        return {
            "metadata": metadata,
            "score": score,
            "truncated": any(e.get("stage") == "music" and e.get("reason") == "length" for e in ends),
            "stages": {
                "plan": sum(e.get("seconds", 0.0) for e in ends if e.get("stage") in ("plan", "abc")),
                "tokens": sum(e.get("seconds", 0.0) for e in ends if e.get("stage") == "music"),
                "render": sum(e.get("seconds", 0.0) for e in events if e["event"] == "dit"),
                "decode": sum(e.get("seconds", 0.0) for e in events if e["event"] == "decoder"),
            },
        }

    def synthesize(self, ctx: RenderContext, job: rpc.Job | None) -> RenderResult:
        from acemusic.audio_output import committed_pcm, write_wav

        score = str(ctx.settings.get("abc") or "")
        request = build_options(ctx.settings, caption=ctx.caption, lyrics="" if ctx.instrumental else ctx.lyrics,
                                seed=ctx.seed, duration=ctx.duration, score=score)
        session, root, options, process = self._run(ctx.model_dir, ctx.settings, request, job, ctx.duration)
        try:
            audio = committed_pcm(session.pcm)
            if not len(audio):
                raise rpc.PluginError(rpc.JOB_FAILED, "ACE Music finished without audio")
            self.commit_wav(ctx.output_path, lambda partial: write_wav(audio, partial))
            summary = self._summary(session)
            sidecars: list[str] = []
            if summary["score"].strip():
                abc_out = ctx.output_path.with_suffix(".abc")
                abc_out.write_text(summary["score"].strip() + "\n", encoding="utf-8")
                sidecars.append(str(abc_out))
            plan = summary["metadata"]
            return RenderResult(
                duration_sec=len(audio) / 48000,
                sample_rate=48000,
                instrumental=ctx.instrumental,
                truncated=summary["truncated"],
                used_extra={
                    "precision": ctx.settings["precision"],
                    "style": ctx.caption,
                    "sampler": options["sampler"],
                    "cot": ctx.settings.get("cot"),
                    "loop_depth": int(process["loop_depth"]),
                    "streaming": options["streaming"],
                    "sampling": options["sampling"],
                    "plan": {k: plan.get(k) for k in ("bpm", "keyscale", "timesignature", "duration_seconds",
                                                       "vocal_language") if plan.get(k) is not None},
                    "max_duration_sec": ctx.duration,
                },
                stages=summary["stages"],
                sidecar_files=sidecars,
                model_info={"path": str(ctx.model_dir), "repo": "ACE-Music/ACE-Music-V1-Flash",
                            "attribution": "ACE Music (https://acemusic.ai)"},
            )
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def plan_score(self, params: dict, job: rpc.Job | None) -> dict:
        """Write the plan and the ABC score only (`music.plan/1`), with no audio."""
        import time

        ctx = self.validate_request({**params, "output_path": str(Path(tempfile.gettempdir()) / "acemusic-plan.wav")})
        started = time.monotonic()
        # A score-only request names no length: let the plan choose one, up to the cap.
        settings = ctx.settings if "max_duration_sec" in params else {**ctx.settings, "length": "auto"}
        request = build_options(settings, caption=ctx.caption, lyrics="" if ctx.instrumental else ctx.lyrics,
                                seed=ctx.seed, duration=ctx.duration, music=False)
        session, root, _options, _process = self._run(ctx.model_dir, settings, request, job, None)
        try:
            summary = self._summary(session)
            if not summary["score"].strip():
                raise rpc.PluginError(rpc.JOB_FAILED, "ACE Music finished planning without writing a score")
            return {
                "schema": "music.plan/1",
                "abc": summary["score"].strip() + "\n",
                "cot": "full",
                "seed": ctx.seed,
                "instrumental": ctx.instrumental,
                "truncated": False,
                "stages": {"plan": round(summary["stages"]["plan"], 2)},
                "used": {"precision": ctx.settings["precision"], "plan": summary["metadata"]},
                "elapsed_sec": round(time.monotonic() - started, 2),
            }
        finally:
            shutil.rmtree(root, ignore_errors=True)


ENGINE_INSTANCE = AceMusicEngine(_SRC.parent / "plugin.json")
generate = ENGINE_INSTANCE.generate
plan_score = ENGINE_INSTANCE.plan_score
status = ENGINE_INSTANCE.status
main = ENGINE_INSTANCE.main


if __name__ == "__main__":
    sys.exit(main())
