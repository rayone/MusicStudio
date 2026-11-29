"""Inspect and apply supported MusicStudio music LoRA safetensors.

Inspection has no MLX dependency. Loading factors and modifying modules happens only
in an engine process after the entire target set has been checked.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import re


@dataclass(frozen=True)
class Projection:
    stage: str
    layer: int
    block: str
    projection: str
    a: str
    b: str
    alpha: str | None
    rank: int
    start: int
    end: int
    trained_scale: float


@dataclass(frozen=True)
class AdapterLayout:
    family: str
    projections: tuple[Projection, ...]
    routed: bool = False

    @property
    def stages(self):
        return tuple(stage for stage in ("ar", "nar") if any(p.stage == stage for p in self.projections))


_SUFFIX = re.compile(r"^(.*)\.(lora_A(?:\.weight)?|lora_B(?:\.weight)?|lora_down\.weight|lora_up\.weight|alpha)$")
_YUE = re.compile(r"^(?:(text_encoders|diffusion_model)\.)?(?:model\.)?layers\.(\d+)\.(self_attn|mlp|nar_self_attn|nar_mlp)\.(q_proj|k_proj|v_proj|o_proj|qkv_proj|gate_proj|up_proj|down_proj|gate_up_proj)$")
_MINIMAX = re.compile(r"^text_encoders\.model\.layers\.(\d+)\.self_attn\.(q_proj|k_proj|v_proj|o_proj)$")


_ROUTED_FORMAT = "conceptmod-yue2-routed-particle-ar-v1"
_ROUTED_MLPS = {"router": (8, 16, 16, 16, 4), "net": (12, 48, 48, 48, 8)}


def _inspect_routed(handle, record):
    expected = {"particles": (128, 4)}
    targets, projections = [], []
    for layer in range(28):
        for projection, width in (("q_proj", 2048), ("k_proj", 1024), ("v_proj", 1024), ("o_proj", 2048)):
            target = f"model.layers.{layer}.self_attn.{projection}"
            targets.append(target)
            prefix = "adapters." + target.replace(".", "-")
            a, b, alpha = (f"{prefix}.{suffix}" for suffix in ("lora_down.weight", "lora_up.weight", "alpha"))
            expected.update({a: (8, 2048), b: (width, 8), alpha: ()})
            for branch, sizes in _ROUTED_MLPS.items():
                for index, (width_in, width_out) in enumerate(zip(sizes, sizes[1:])):
                    key = f"{prefix}.bridge.{branch}.{index * 2}"
                    expected[key + ".weight"] = (width_out, width_in)
                    expected[key + ".bias"] = (width_out,)
            projections.append(Projection("ar", layer, "self_attn", projection, a, b, alpha, 8, 0, width, 1.0))
    fields = {"rank": 8, "alpha": 8, "particles": 128, "particle_dim": 4, "bridge_width": 48,
              "router_width": 16, "targets": targets, "architecture": {
                  "head_dim": 128, "hidden_size": 2048, "intermediate_size": 6144,
                  "num_attention_heads": 16, "num_hidden_layers": 28,
                  "num_key_value_heads": 8, "vocab_size": 184704,
              }}
    if record.get("dummy") or any(record.get(k) != v for k, v in fields.items()):
        raise ValueError("Incompatible YuE2 routed Particle Effects metadata")
    if set(handle.keys()) != expected.keys():
        raise ValueError("Incomplete or unsupported YuE2 routed Particle Effects tensors")
    for key, shape in expected.items():
        tensor = handle.get_slice(key)
        if tuple(tensor.get_shape()) != shape or tensor.get_dtype() != "F32":
            raise ValueError(f"Invalid routed Particle Effects tensor: {key}")
    return AdapterLayout("yue2", tuple(projections), routed=True)


def inspect_adapter(path: Path, family: str) -> AdapterLayout:
    """Validate keys, pairs and model dimensions without loading factor tensors."""
    from safetensors import safe_open

    if family not in ("yue2", "minimax_music3"):
        raise ValueError(f"Unsupported LoRA family: {family}")
    groups = {}
    with safe_open(str(path), framework="numpy") as f:
        metadata = f.metadata() or {}
        if family == "yue2" and "particles" in f.keys():
            try:
                record = json.loads(metadata.get("conceptmod", "{}"))
            except (TypeError, ValueError) as error:
                raise ValueError("Invalid routed Particle Effects metadata") from error
            if not isinstance(record, dict) or record.get("format") != _ROUTED_FORMAT:
                raise ValueError("Unsupported YuE2 Particle Effects format")
            return _inspect_routed(f, record)
        try:
            trained_scale = float(metadata.get("lora_scale", "1")) if family == "yue2" else 1.0
        except (ValueError, TypeError):
            raise ValueError("Invalid LoRA scale") from None
        if not math.isfinite(trained_scale):
            raise ValueError("Invalid LoRA scale")
        for key in f.keys():
            match = _SUFFIX.fullmatch(key)
            if not match:
                raise ValueError(f"Unsupported LoRA tensor: {key}")
            prefix, suffix = match.groups()
            role = "alpha" if suffix == "alpha" else ("a" if suffix.startswith(("lora_A", "lora_down")) else "b")
            if family == "minimax_music3":
                parsed = _MINIMAX.fullmatch(prefix)
                if not parsed or suffix not in ("lora_A.weight", "lora_B.weight", "alpha"):
                    raise ValueError(f"Unsupported LoRA tensor: {key}")
                layer, projection = parsed.groups()
                stage, block = "ar", "self_attn"
                if int(layer) >= 36:
                    raise ValueError(f"Unsupported LoRA tensor: {key}")
            else:
                parsed = _YUE.fullmatch(prefix)
                if not parsed:
                    raise ValueError(f"Unsupported LoRA tensor: {key}")
                source, layer, block, projection = parsed.groups()
                if int(layer) >= 28 or (source == "text_encoders" and block.startswith("nar_")):
                    raise ValueError(f"Unsupported LoRA tensor: {key}")
                stage = "nar" if source == "diffusion_model" or block.startswith("nar_") else "ar"
                if stage == "nar" and not block.startswith("nar_"):
                    block = "nar_" + block
            if ("attn" in block) != (projection in ("q_proj", "k_proj", "v_proj", "o_proj", "qkv_proj")):
                raise ValueError(f"Unsupported LoRA tensor: {key}")
            shape = tuple(f.get_slice(key).get_shape())
            dtype = f.get_slice(key).get_dtype()
            if dtype not in ("BF16", "F16", "F32"):
                raise ValueError(f"Unsupported LoRA tensor dtype: {key}")
            group = groups.setdefault((stage, int(layer), block, projection, prefix), {})
            if role in group:
                raise ValueError(f"Duplicate LoRA tensor: {key}")
            group[role] = (key, shape)
        result, destinations = [], set()
        for (stage, layer, block, projection, prefix), parts in groups.items():
            if "a" not in parts or "b" not in parts:
                raise ValueError(f"Incomplete LoRA pair: {prefix}")
            a, ashape = parts["a"]
            b, bshape = parts["b"]
            if len(ashape) != 2 or len(bshape) != 2 or ashape[0] <= 0 or bshape[1] != ashape[0]:
                raise ValueError(f"Invalid LoRA pair shape: {prefix}")
            if "alpha" in parts and parts["alpha"][1] not in ((), (1,)):
                raise ValueError(f"Invalid LoRA alpha shape: {prefix}")
            hidden = 2048 if family == "yue2" else 4096
            kv = 1024
            ffn = 6144
            dims = {"q_proj": (hidden, hidden), "k_proj": (hidden, kv), "v_proj": (hidden, kv),
                    "o_proj": (hidden, hidden), "qkv_proj": (hidden, hidden + 2 * kv),
                    "gate_proj": (hidden, ffn), "up_proj": (hidden, ffn),
                    "down_proj": (ffn, hidden), "gate_up_proj": (hidden, 2 * ffn)}
            in_dim, out_dim = dims[projection]
            if ashape[1] != in_dim or bshape[0] != out_dim:
                raise ValueError(f"Invalid LoRA projection shape: {prefix}")
            slices = ([('q_proj', 0, hidden), ('k_proj', hidden, hidden + kv), ('v_proj', hidden + kv, hidden + 2 * kv)]
                      if projection == 'qkv_proj' else [('gate_proj', 0, ffn), ('up_proj', ffn, 2 * ffn)]
                      if projection == 'gate_up_proj' else [(projection, 0, out_dim)])
            for target, start, end in slices:
                destination = (stage, layer, block, target)
                if destination in destinations:
                    raise ValueError(f"Duplicate LoRA destination: {prefix}")
                destinations.add(destination)
                result.append(Projection(stage, layer, block, target, a, b,
                                         parts.get('alpha', (None,))[0], ashape[0], start, end, trained_scale))
        if not result:
            raise ValueError("LoRA contains no supported projections")
        return AdapterLayout(family, tuple(result))



def validate_descriptor(descriptor, family, *, particle=False):
    """Validate a host descriptor before an engine loads a model."""
    import hashlib
    if not isinstance(descriptor, dict):
        raise ValueError("Invalid LoRA descriptor")
    identifier, digest = descriptor.get("id"), descriptor.get("sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) or identifier != f"{family}:{digest}":
        raise ValueError("Invalid LoRA identity")
    if not isinstance(descriptor.get("name"), str) or not descriptor["name"]:
        raise ValueError("Invalid LoRA name")
    path = descriptor.get("path")
    if not isinstance(path, str) or not Path(path).is_file():
        raise FileNotFoundError("LoRA weights are missing")
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    if h.hexdigest() != digest:
        raise ValueError("LoRA weights failed integrity check")
    layout = inspect_adapter(Path(path), family)
    strengths = descriptor.get("strengths")
    if not isinstance(strengths, dict) or set(strengths) != set(layout.stages):
        raise ValueError("Invalid LoRA stages")
    if particle and layout.stages != ("ar",):
        raise ValueError("Particle Effects must target planning & tokens only")
    maximum = 1 if particle else 2
    for value in strengths.values():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= maximum:
            raise ValueError("Invalid adapter strength")
    if not particle and not any(strengths.values()):
        raise ValueError("LoRA strengths cannot all be zero")
    if set(descriptor) - {"id", "name", "sha256", "path", "strengths", "source"}:
        raise ValueError("Invalid LoRA descriptor fields")
    return layout


def request_layouts(params, family):
    return {key: validate_descriptor(params[key], family, particle=key == "particle")
            for key in ("lora", "particle") if params.get(key) is not None}


def adapter_provenance(params, layouts):
    return {key: {k: v for k, v in params[key].items() if k != "path"} for key in layouts}


def bind_stage(model, layout: AdapterLayout, tensors: dict, stage: str, strength: float):
    return bind_adapters(model, ((layout, tensors, strength),), stage)


def routed_delta(x, down, up, cloud, router, bridge):
    """Native YuE2 Particle Effects residual before strength and output cast."""
    import mlx.core as mx
    import mlx.nn as nn

    def mlp(features, weights):
        for i, (weight, bias) in enumerate(weights):
            features = mx.addmm(bias, features, weight.T)
            if i < len(weights) - 1:
                features = nn.leaky_relu(features, negative_slope=0.2)
        return features

    features = x.astype(mx.float32) @ down.T
    query = mlp(features, router)
    context = mx.softmax((query @ cloud.T) * 0.5, axis=-1) @ cloud
    return mlp(mx.concatenate((features, context), axis=-1), bridge) @ up.T


def bind_adapters(model, adapters, stage):
    """Atomically replace the projections of one stage; return originals for restoration."""
    import mlx.core as mx
    import mlx.nn as nn

    from collections import defaultdict

    class LoRALinear(nn.Module):
        def __init__(self, base, branches):
            super().__init__()
            self.base = base
            self.branches = branches

        def __call__(self, x):
            result = self.base(x)
            for a, b, scale, routing in self.branches:
                if routing is None:
                    result = result + (((x @ a.T) @ b.T) * scale).astype(result.dtype)
                else:
                    result = result + routed_delta(x, a, b, *routing).astype(result.dtype) * scale
            return result

    targets = defaultdict(list)
    for layout, tensors, strength in adapters:
        if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not 0 <= strength <= 2:
            raise ValueError("Invalid LoRA strength")
        if stage not in layout.stages:
            raise ValueError(f"Unsupported LoRA stage: {stage}")
        if strength:
            if layout.routed:
                checks = [mx.all(mx.isfinite(tensor)) for tensor in tensors.values()]
                checks.extend(tensors[p.alpha] == 8 for p in layout.projections)
                if not bool(mx.all(mx.stack(checks)).item()):
                    raise ValueError("Invalid routed Particle Effects values")
            for p in layout.projections:
                if p.stage == stage:
                    targets[p.layer, p.block, p.projection].append((p, tensors, strength, layout.routed))

    replacements = []
    for (layer, block, projection), entries in targets.items():
        parent = getattr(model.model.layers[layer], block)
        original = getattr(parent, projection)
        if not isinstance(original, (nn.Linear, nn.QuantizedLinear)):
            raise ValueError(f"Unsupported LoRA target: {block}.{projection}")
        branches = []
        out_dim = original.weight.shape[0]
        in_dim = (original.scales.shape[-1] * original.group_size
                  if isinstance(original, nn.QuantizedLinear) else original.weight.shape[-1])
        for p, tensors, strength, routed in entries:
            a = tensors[p.a]
            b = tensors[p.b]
            if p.start or p.end != b.shape[0]:
                b = b[p.start:p.end]
            if (in_dim, out_dim) != (a.shape[1], b.shape[0]):
                raise ValueError(f"LoRA target shape mismatch: {block}.{projection}")
            if routed:
                prefix = p.a.removesuffix(".lora_down.weight")
                mlps = [tuple((tensors[f"{prefix}.bridge.{branch}.{i}.weight"],
                               tensors[f"{prefix}.bridge.{branch}.{i}.bias"]) for i in (0, 2, 4, 6))
                        for branch in _ROUTED_MLPS]
                branches.append((a, b, strength, (tensors["particles"], *mlps)))
            else:
                if not bool(mx.all(mx.isfinite(a)).item()) or not bool(mx.all(mx.isfinite(b)).item()):
                    raise ValueError("Nonfinite LoRA factors")
                scale = (strength * float(tensors[p.alpha].item()) / p.rank if p.alpha
                         else strength * p.trained_scale)
                if not math.isfinite(scale):
                    raise ValueError("Nonfinite LoRA scale")
                branches.append((a, b, scale, None))
        replacements.append((parent, projection, original, LoRALinear(original, branches)))
    for parent, name, _, wrapper in replacements:
        setattr(parent, name, wrapper)
    return [(parent, name, original) for parent, name, original, _ in replacements]
