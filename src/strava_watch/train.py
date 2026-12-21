"""Train and export the lightweight tabular pace-decay ONNX model.

Reproducible: fixed seed, synthetic marathon telemetry, sklearn MLP, skl2onnx.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Optional, Tuple

import numpy as np

from .features import FEATURE_NAMES, N_FEATURES, OUTPUT_NAMES, physics_labels

DEFAULT_SEED = 42
DEFAULT_SAMPLES = 8000


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def default_model_path() -> Path:
    return repo_root() / "models" / "pace_decay.onnx"


def generate_dataset(
    n_samples: int = DEFAULT_SAMPLES, seed: int = DEFAULT_SEED
) -> Tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    distance = rng.uniform(0.5, 42.0, size=n_samples)
    elevation = rng.uniform(0.0, 180.0, size=n_samples)
    heart_rate = rng.uniform(130.0, 190.0, size=n_samples)
    wbgt = rng.uniform(8.0, 32.0, size=n_samples)
    remaining = np.maximum(0.0, 42.195 - distance)
    progress = np.clip(distance / 42.195, 0.0, 1.0)
    heat = np.maximum(0.0, wbgt - 16.0)
    hr_load = np.maximum(0.0, heart_rate - 150.0) * progress
    features = np.stack(
        [distance, elevation, heart_rate, wbgt, remaining, progress, heat, hr_load],
        axis=1,
    ).astype(np.float32)
    labels = np.array(
        [
            physics_labels(d, e, h, w)
            for d, e, h, w in zip(distance, elevation, heart_rate, wbgt)
        ],
        dtype=np.float32,
    )
    return features, labels


def build_pipeline(seed: int = DEFAULT_SEED):
    from sklearn.neural_network import MLPRegressor
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    return Pipeline(
        [
            ("scaler", StandardScaler()),
            (
                "mlp",
                MLPRegressor(
                    hidden_layer_sizes=(32, 16),
                    activation="relu",
                    solver="adam",
                    max_iter=400,
                    random_state=seed,
                    early_stopping=True,
                    n_iter_no_change=12,
                ),
            ),
        ]
    )


def train_and_export(
    model_path: Optional[Path] = None,
    n_samples: int = DEFAULT_SAMPLES,
    seed: int = DEFAULT_SEED,
) -> Path:
    from skl2onnx import convert_sklearn
    from skl2onnx.common.data_types import FloatTensorType

    path = Path(model_path) if model_path is not None else default_model_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    x, y = generate_dataset(n_samples=n_samples, seed=seed)
    pipeline = build_pipeline(seed=seed)
    pipeline.fit(x, y)

    onnx_model = convert_sklearn(
        pipeline,
        initial_types=[("features", FloatTensorType([None, N_FEATURES]))],
        target_opset=17,
    )
    path.write_bytes(onnx_model.SerializeToString())

    meta = {
        "seed": seed,
        "n_samples": n_samples,
        "feature_names": list(FEATURE_NAMES),
        "output_names": list(OUTPUT_NAMES),
        "framework": "sklearn.MLPRegressor",
        "opset": 17,
    }
    path.with_suffix(".json").write_text(json.dumps(meta, indent=2) + "\n")
    return path


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Train and export pace_decay.onnx")
    parser.add_argument("--out", type=Path, default=default_model_path())
    parser.add_argument("--samples", type=int, default=DEFAULT_SAMPLES)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args(argv)
    path = train_and_export(args.out, n_samples=args.samples, seed=args.seed)
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
