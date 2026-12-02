"""
LLM tracing to Langfuse (free cloud tier or self-hosted), through its public ingestion API: one trace per LLM call with
model, timing, token use, errors and which fields came back; plus scores such as how many extracted fields the user kept.
Off unless LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set (LANGFUSE_HOST defaults to the EU cloud).
Privacy: the user's words and the model's answer are NOT sent unless LANGFUSE_LOG_CONTENT=1 (for development only).
ponytail: fire-and-forget on one worker thread; events are dropped if Langfuse is down, never retried.
"""
import logging
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import httpx

log = logging.getLogger(__name__)
_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="langfuse")


def _cfg():
    pk, sk = os.environ.get("LANGFUSE_PUBLIC_KEY"), os.environ.get("LANGFUSE_SECRET_KEY")
    if not (pk and sk):
        return None
    return os.environ.get("LANGFUSE_HOST", "https://cloud.langfuse.com").rstrip("/"), pk, sk


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def _send(cfg, batch) -> None:
    host, pk, sk = cfg
    try:
        httpx.post(f"{host}/api/public/ingestion", auth=(pk, sk), json={"batch": batch}, timeout=10).raise_for_status()
    except Exception:  # tracing must never break a request
        log.debug("langfuse send failed", exc_info=True)


def _event(kind: str, body: Dict[str, Any], t: float) -> Dict[str, Any]:
    return {"id": uuid.uuid4().hex, "timestamp": _iso(t), "type": kind, "body": body}


def llm_call(name: str, model: str, start: float, end: float, usage: Optional[Dict[str, Any]], ok: bool,
             error: str = "", fields: Optional[list] = None, prompt: str = "", answer: Any = None) -> Optional[str]:
    """Record one LLM call. Returns the trace id (for a later score), or None when tracing is off."""
    cfg = _cfg()
    if not cfg:
        return None
    content = os.environ.get("LANGFUSE_LOG_CONTENT") == "1"
    tid = uuid.uuid4().hex
    gen = {"id": uuid.uuid4().hex, "traceId": tid, "name": name, "model": model, "startTime": _iso(start), "endTime": _iso(end),
           "level": "DEFAULT" if ok else "ERROR", "statusMessage": error[:300] or None,
           "metadata": {"fields_returned": fields or [], "latency_s": round(end - start, 2)}}
    if usage:
        gen["usage"] = {"input": usage.get("prompt_tokens"), "output": usage.get("completion_tokens"), "unit": "TOKENS"}
    if content:
        gen["input"], gen["output"] = prompt, answer
    batch = [_event("trace-create", {"id": tid, "name": name, "tags": ["nestora", name]}, start), _event("generation-create", gen, end)]
    _POOL.submit(_send, cfg, batch)
    return tid


def score(name: str, value: float, comment: str = "", trace_id: Optional[str] = None) -> None:
    """A number about LLM quality, e.g. the share of extracted fields the user kept when saving the brief."""
    cfg = _cfg()
    if not cfg:
        return
    import time
    now = time.time()
    batch = []
    if not trace_id:
        trace_id = uuid.uuid4().hex
        batch.append(_event("trace-create", {"id": trace_id, "name": name, "tags": ["nestora", "score"]}, now))
    batch.append(_event("score-create", {"id": uuid.uuid4().hex, "traceId": trace_id, "name": name, "value": value, "comment": comment[:300] or None}, now))
    _POOL.submit(_send, cfg, batch)
