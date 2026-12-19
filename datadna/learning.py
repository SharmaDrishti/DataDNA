"""Clean-only training, held-out failure evaluation and versioned inference."""
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
from time import perf_counter

import joblib
import numpy as np
import pandas as pd
import torch
from scipy.stats import ks_2samp
from sklearn.ensemble import IsolationForest
from sklearn.metrics import (
    average_precision_score, confusion_matrix, precision_recall_curve,
    precision_recall_fscore_support,
)
from torch import nn

from datadna.contracts import Failure
from datadna.detection import FEATURES, feature_vector, rules
from datadna.failures import inject_payload, snapshots

MODEL_VERSION = "commerce-features-v1"


def artifacts():
    path = Path(os.getenv("ARTIFACT_DIR", "artifacts"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def network():
    width = len(FEATURES)
    return nn.Sequential(nn.Linear(width, 16), nn.ReLU(), nn.Linear(16, 4), nn.ReLU(),
                         nn.Linear(4, 16), nn.ReLU(), nn.Linear(16, width))


def vectorize(rows):
    return pd.DataFrame([feature_vector(row) for row in rows], columns=FEATURES).to_numpy(dtype=np.float64)


def normalize(matrix, center, spread):
    return (matrix - center) / spread


def reconstruction(model, values):
    with torch.inference_mode():
        inputs = torch.tensor(values, dtype=torch.float32)
        return np.square((model(inputs) - inputs).numpy())


def fit(clean, seed):
    torch.manual_seed(seed)
    torch.set_num_threads(1)
    center = np.median(clean, axis=0)
    mad = np.median(np.abs(clean - center), axis=0) * 1.4826
    std = clean.std(axis=0)
    spread = np.where(mad > 1e-8, mad, np.where(std > 1e-8, std, 1))
    normalized = normalize(clean, center, spread)
    isolation = IsolationForest(n_estimators=100, random_state=seed, n_jobs=1).fit(normalized)
    autoencoder = network()
    optimizer = torch.optim.Adam(autoencoder.parameters(), lr=.004)
    train = torch.tensor(normalized, dtype=torch.float32)
    for _ in range(24):
        for indices in torch.randperm(len(train)).split(96):
            sample = train[indices]
            loss = nn.functional.mse_loss(autoencoder(sample), sample)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
    return dict(center=center, spread=spread, mean=clean.mean(axis=0),
                std=np.where(std > 1e-8, std, 1), isolation=isolation, autoencoder=autoencoder.eval())


def raw_scores(model, matrix):
    standard = normalize(matrix, model["mean"], model["std"])
    robust = normalize(matrix, model["center"], model["spread"])
    residual = reconstruction(model["autoencoder"], robust)
    return {
        "z_score": np.max(np.abs(standard), axis=1),
        "robust_z": np.max(np.abs(robust), axis=1),
        "isolation_forest": -model["isolation"].score_samples(robust),
        "autoencoder": residual.mean(axis=1),
    }, residual


def evaluate_scores(truth, scores, threshold, categories):
    predicted = scores >= threshold
    tn, fp, fn, tp = confusion_matrix(truth, predicted, labels=[0, 1]).ravel().tolist()
    precision, recall, f1, _ = precision_recall_fscore_support(truth, predicted, average="binary", zero_division=0)
    curve_p, curve_r, _ = precision_recall_curve(truth, scores)
    indices = np.unique(np.linspace(0, len(curve_p) - 1, min(70, len(curve_p)), dtype=int))
    return {"precision": precision, "recall": recall, "f1": f1,
            "pr_auc_average_precision": average_precision_score(truth, scores),
            "false_positive_rate": fp / max(1, fp + tn), "threshold": float(threshold),
            "confusion": {"tn": tn, "fp": fp, "fn": fn, "tp": tp},
            "curve": [{"recall": float(curve_r[i]), "precision": float(curve_p[i])} for i in indices],
            "category_recall": {f.value: float(predicted[categories == f.value].mean()) for f in Failure}}


def evaluate(connection, dataset_id, evaluation_id, seed, ids):
    rng = np.random.default_rng(seed)
    chosen = rng.permutation(ids)[: min(2200, len(ids))]
    samples = {row["order_id"]: row for row in snapshots(connection, dataset_id, chosen.tolist())}
    clean = [samples[identifier] for identifier in chosen]
    train_end, calibration_end = len(clean) * 6 // 10, len(clean) * 8 // 10
    train, calibration, test = clean[:train_end], clean[train_end:calibration_end], clean[calibration_end:]
    begin = perf_counter()
    model = fit(vectorize(train), seed)
    train_ms = (perf_counter() - begin) * 1000
    calibration_scores, _ = raw_scores(model, vectorize(calibration))
    thresholds = {name: float(np.quantile(scores, .98)) + 1e-8 for name, scores in calibration_scores.items()}
    corrupted, tags = [], []
    for i, failure in enumerate(Failure):
        rows = test[i::len(Failure)]
        corrupted.extend(inject_payload(row, failure, "high") for row in rows)
        tags.extend([failure.value] * len(rows))
    truth = np.array([0] * len(test) + [1] * len(corrupted))
    categories = np.array(["clean"] * len(test) + tags)
    held_out = test + corrupted
    begin = perf_counter()
    matrices = vectorize(held_out)
    scores, _ = raw_scores(model, matrices)
    scores["rules"] = np.array([len(rules(row, values)) for row, values in zip(held_out, matrices, strict=True)])
    thresholds["rules"] = 1
    elapsed = (perf_counter() - begin) * 1000
    drift_rows = [inject_payload(row, Failure.drift, "high") for row in test]
    drift_sample = vectorize(drift_rows)
    stats = drift_test(matrices[:len(test)], drift_sample)
    model["thresholds"] = thresholds
    version = artifacts() / evaluation_id
    version.mkdir(exist_ok=True)
    torch.save(model.pop("autoencoder").state_dict(), version / "autoencoder.pt")
    joblib.dump(model, version / "calibration.joblib")
    (version / "metadata.json").write_text(json.dumps({
        "version": MODEL_VERSION, "artifact_id": evaluation_id, "dataset_id": dataset_id, "seed": seed,
        "features": FEATURES, "training_rows": len(train), "calibration_rows": len(calibration),
        "thresholds": thresholds,
    }, indent=2) + "\n")
    pointer = version.parent / f".{evaluation_id}.tmp"
    pointer.write_text(evaluation_id)
    pointer.replace(version.parent / "latest.txt")
    return dict(version=MODEL_VERSION, artifact_id=evaluation_id, seed=seed, training_rows=len(train),
                calibration_rows=len(calibration), clean_test_rows=len(test), injected_test_rows=len(corrupted),
                training_ms=round(train_ms, 2), detection_ms=round(elapsed, 2),
                inference_ms_per_record=round(elapsed / len(held_out), 5), drift=stats,
                models={name: evaluate_scores(truth, values, thresholds[name], categories)
                        for name, values in scores.items()})


@lru_cache(maxsize=3)
def load_model(version):
    path = artifacts() / version
    model = joblib.load(path / "calibration.joblib")
    autoencoder = network()
    autoencoder.load_state_dict(torch.load(path / "autoencoder.pt", map_location="cpu", weights_only=True))
    model["autoencoder"] = autoencoder.eval()
    return model


def score_available(matrix):
    pointer = artifacts() / "latest.txt"
    if not pointer.exists():
        return [None] * len(matrix)
    version = pointer.read_text().strip()
    model = load_model(version)
    sample = np.asarray(matrix)
    scores, residual = raw_scores(model, sample)
    deviations = np.abs(normalize(sample, model["center"], model["spread"]))
    results = []
    for index, deltas in enumerate(deviations):
        contributors = np.argsort(deltas)[-3:][::-1]
        flags = [name for name, values in scores.items() if values[index] >= model["thresholds"][name]]
        results.append({
            "artifact_id": version, "outlier": len(flags) >= 2, "flags": flags,
            "scores": {name: round(float(values[index]), 4) for name, values in scores.items()},
            "contributors": [
                {"feature": FEATURES[i], "robust_deviation": round(float(deltas[i]), 3),
                 "reconstruction_error": round(float(residual[index, i]), 4)} for i in contributors
            ],
        })
    return results


def drift_test(before, after):
    statistics = []
    for i, name in enumerate(FEATURES):
        deviations = ks_2samp(before[:, i], after[:, i], method="asymp")
        statistics.append({"feature": name, "statistic": float(deviations.statistic),
                           "p_value": float(deviations.pvalue),
                           "significant": bool(deviations.pvalue < .05 / len(FEATURES))})
    return statistics


def digest_rows(rows):
    digest = hashlib.sha256()
    for row in rows:
        digest.update(json.dumps(row, sort_keys=True, separators=(",", ":")).encode())
        digest.update(b"\n")
    return digest.hexdigest()
