"""Train and export a lightweight quantized tabular pace-decay ONNX model.

The network is a small MLP over engineered marathon features. Labels come from
the synthetic pace-decay physics in `physics.py` so training is reproducible
without external datasets.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Tuple

import numpy as np
from sklearn.neural_network import MLPRegressor

from .config import default_model_path, repo_root
from .features import FEATURE_DIM, FEATURE_NAMES, MARATHON_KM
from .physics import TRAIN_HEAT_PER_C, remaining_pace_sec_per_km

SEED = 20260927
N_SAMPLES = 20000


def generate_training_table(
    n_samples: int = N_SAMPLES, seed: int = SEED
) -> Tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    distance = rng.uniform(0.0, MARATHON_KM, size=n_samples)
    base_pace = rng.uniform(210.0, 420.0, size=n_samples)
    frac = np.clip(distance / MARATHON_KM, 0.0, 1.0)
    heart_rate = np.clip(138.0 + (360.0 - base_pace) * 0.18 + frac * 12.0 + rng.normal(0, 4, n_samples), 110, 200)
    wbgt = rng.uniform(8.0, 30.0, size=n_samples)
    elevation = rng.uniform(0.0, 180.0, size=n_samples)

    labels = remaining_pace_sec_per_km(
        distance, base_pace, heart_rate, wbgt, elevation, heat_per_degree=TRAIN_HEAT_PER_C
    )
    # Observed rolling pace already includes fatigue, heat, and cardiac effects
    # so the network does not double-count those factors at inference time.
    rolling = labels * rng.normal(1.0, 0.02, size=n_samples)
    features = np.column_stack(
        [
            frac,
            1.0 - frac,
            rolling / 300.0,
            heart_rate / 180.0,
            wbgt / 30.0,
            elevation / 100.0,
            np.power(frac, 1.35),
            np.maximum(0.0, wbgt - 16.0) / 10.0,
        ]
    ).astype(np.float32)
    return features, labels.astype(np.float32)


def train_mlp(features: np.ndarray, labels: np.ndarray, seed: int = SEED) -> MLPRegressor:
    model = MLPRegressor(
        hidden_layer_sizes=(32, 16),
        activation="relu",
        solver="adam",
        max_iter=800,
        random_state=seed,
        early_stopping=True,
        n_iter_no_change=30,
        learning_rate_init=0.008,
    )
    model.fit(features, labels)
    return model


def export_mlp_onnx(model: MLPRegressor, path: Path) -> None:
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    nodes = []
    initializers = []
    prev = "features"
    for i, (weight, bias) in enumerate(zip(model.coefs_, model.intercepts_)):
        w_name = f"W{i}"
        b_name = f"b{i}"
        initializers.append(numpy_helper.from_array(weight.astype(np.float32), w_name))
        initializers.append(numpy_helper.from_array(np.asarray(bias, dtype=np.float32), b_name))
        gemm_out = f"gemm{i}"
        nodes.append(helper.make_node("Gemm", [prev, w_name, b_name], [gemm_out]))
        if i < len(model.coefs_) - 1:
            relu_out = f"relu{i}"
            nodes.append(helper.make_node("Relu", [gemm_out], [relu_out]))
            prev = relu_out
        else:
            prev = gemm_out

    graph = helper.make_graph(
        nodes,
        "pace_decay",
        [helper.make_tensor_value_info("features", TensorProto.FLOAT, [1, FEATURE_DIM])],
        [helper.make_tensor_value_info(prev, TensorProto.FLOAT, [1, 1])],
        initializers,
    )
    onnx_model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    onnx_model.ir_version = 8
    onnx.checker.check_model(onnx_model)
    path.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(onnx_model, path)


def quantize_model(fp32_path: Path, quantized_path: Path) -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic

    quantize_dynamic(
        model_input=str(fp32_path),
        model_output=str(quantized_path),
        weight_type=QuantType.QInt8,
    )


def write_metadata(path: Path, extra: dict) -> None:
    meta = {
        "feature_names": list(FEATURE_NAMES),
        "feature_dim": FEATURE_DIM,
        "seed": SEED,
        "heat_baseline_c": 16.0,
        "train_heat_per_c": TRAIN_HEAT_PER_C,
        **extra,
    }
    path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


def train_and_export(output_path: Path | None = None, n_samples: int = N_SAMPLES) -> Path:
    output_path = Path(output_path) if output_path else default_model_path()
    features, labels = generate_training_table(n_samples=n_samples)
    model = train_mlp(features, labels)
    fp32_path = output_path.with_suffix(".fp32.onnx")
    export_mlp_onnx(model, fp32_path)
    try:
        quantize_model(fp32_path, output_path)
        quantized = True
    except Exception:
        output_path.write_bytes(fp32_path.read_bytes())
        quantized = False
    preds = model.predict(features)
    mae = float(np.mean(np.abs(preds - labels)))
    write_metadata(
        output_path.with_suffix(".json"),
        {"quantized": quantized, "train_mae_sec_per_km": round(mae, 4), "n_samples": n_samples},
    )
    if fp32_path.exists() and fp32_path != output_path:
        fp32_path.unlink()
    return output_path


def ensure_model(path: Path | None = None) -> Path:
    path = Path(path) if path else default_model_path()
    if path.exists():
        return path
    return train_and_export(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Train and export the pace-decay ONNX model")
    parser.add_argument("--output", type=Path, default=default_model_path())
    parser.add_argument("--samples", type=int, default=N_SAMPLES)
    args = parser.parse_args(argv)
    out = train_and_export(args.output, n_samples=args.samples)
    print(f"wrote {out}")
    meta = out.with_suffix(".json")
    if meta.exists():
        print(meta.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
