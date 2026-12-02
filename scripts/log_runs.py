"""
Log finished Kaggle training runs to a local MLflow store, so runs can be compared side by side (`mlflow ui`).
Each run folder (as downloaded with `kaggle kernels output ... -p data/kaggle/<run>`) becomes one MLflow run in the
experiment named after the job: metrics.json flattened into metrics (nested keys joined with "."), lists and strings
kept as params, metrics.json and the kernel log attached as files. Model files are not copied (they are large).

  python scripts/log_runs.py data/kaggle/plans-v3 --job plan-models [--note "baseline repeat"]
  mlflow ui --backend-store-uri sqlite:///data/mlruns/mlflow.db        (then open http://localhost:5000)
"""
import argparse
import glob
import json
import os

import mlflow

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE = os.environ.get("NESTORA_MLRUNS", os.path.join(ROOT, "data", "mlruns"))


def flatten(d, prefix=""):
    """{'a': {'b': 1}} -> {'a.b': 1}; lists of numbers become a.0, a.1."""
    out = {}
    for k, v in (d.items() if isinstance(d, dict) else enumerate(d)):
        key = f"{prefix}{k}"
        if isinstance(v, (dict, list)):
            out.update(flatten(v, key + "."))
        else:
            out[key] = v
    return out


def log_run(folder: str, job: str, note: str = "") -> str:
    m = json.load(open(os.path.join(folder, "metrics.json"), encoding="utf-8"))
    os.makedirs(STORE, exist_ok=True)
    mlflow.set_tracking_uri("sqlite:///" + os.path.join(STORE, "mlflow.db").replace("\\", "/"))
    if not mlflow.get_experiment_by_name(job):
        mlflow.create_experiment(job, artifact_location=os.path.join(STORE, "artifacts", job).replace("\\", "/"))
    mlflow.set_experiment(job)
    with mlflow.start_run(run_name=os.path.basename(os.path.normpath(folder))) as run:
        flat = flatten(m)
        mlflow.log_metrics({k.replace(" ", "_"): float(v) for k, v in flat.items() if isinstance(v, (int, float)) and not isinstance(v, bool)})
        mlflow.log_params({k: str(v)[:250] for k, v in flat.items() if not isinstance(v, (int, float)) or isinstance(v, bool)})
        mlflow.set_tags({"folder": folder, "note": note})
        mlflow.log_artifact(os.path.join(folder, "metrics.json"))
        for logf in glob.glob(os.path.join(folder, "*.log")):
            mlflow.log_artifact(logf)
        return run.info.run_id


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("folders", nargs="+")
    ap.add_argument("--job", required=True)
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    for f in a.folders:
        print(f, "->", log_run(f, a.job, a.note))
