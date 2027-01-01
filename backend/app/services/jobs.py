"""After-response jobs on AWS Lambda, where nothing may run after the response (the sandbox freezes).
With WORKER_FUNCTION set, a job is an async invoke of the worker function (same image, NESTORA_WORKER=1, no public URL)
carrying only ids; the worker rebuilds the rest from the saved house. Unset (Render, local, tests): callers keep their
in-process runners."""
import json
import os
from typing import Any, Dict


def remote() -> bool:
    return bool(os.environ.get("WORKER_FUNCTION"))


def send(job: str, **ids: Any) -> None:
    import boto3  # in the Lambda image only (Dockerfile)
    boto3.client("lambda").invoke(FunctionName=os.environ["WORKER_FUNCTION"], InvocationType="Event",
                                  Payload=json.dumps({"job": job, **ids}).encode())


def run(event: Dict[str, Any]) -> None:
    """Worker side: one job per async invoke."""
    from backend.app.services import orchestrator
    job, hid = event.get("job"), str(event.get("house_id", ""))
    if job == "solve":
        orchestrator.resume_solved(hid, int(event["seed"]))
    elif job == "structure":
        orchestrator.resume_structure(hid, str(event["run"]))
    elif job == "compare":
        orchestrator.compare_run(hid, event.get("seed"))
    else:
        raise ValueError(f"unknown job {job!r}")
