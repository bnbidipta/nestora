"""Langfuse tracing: off without keys; event shapes; the user's words are not sent unless explicitly enabled."""
import time

from backend.app.services import telemetry


def _capture(monkeypatch):
    sent = []
    monkeypatch.setattr(telemetry, "_send", lambda cfg, batch: sent.append(batch))

    class Now:  # run the submitted send at once
        def submit(self, fn, *a):
            fn(*a)
    monkeypatch.setattr(telemetry, "_POOL", Now())
    return sent


def test_off_without_keys(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    sent = _capture(monkeypatch)
    assert telemetry.llm_call("extract_brief", "m", 0, 1, None, True) is None
    telemetry.score("extraction_kept", 1.0)
    assert sent == []


def test_trace_without_content_by_default(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk"); monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk")
    monkeypatch.delenv("LANGFUSE_LOG_CONTENT", raising=False)
    sent = _capture(monkeypatch)
    t = time.time()
    tid = telemetry.llm_call("extract_brief", "gpt-oss", t, t + 1.5, {"prompt_tokens": 10, "completion_tokens": 5}, True,
                             fields=["kids"], prompt="my mother has knee pain", answer={"fields": {"kids": 1}})
    (trace, gen), = sent
    assert trace["type"] == "trace-create" and gen["type"] == "generation-create" and gen["body"]["traceId"] == tid
    assert gen["body"]["usage"] == {"input": 10, "output": 5, "unit": "TOKENS"}
    assert gen["body"]["metadata"]["fields_returned"] == ["kids"]
    assert "input" not in gen["body"] and "knee" not in str(sent)
    monkeypatch.setenv("LANGFUSE_LOG_CONTENT", "1")
    telemetry.llm_call("extract_brief", "gpt-oss", t, t + 1, None, False, error="timeout", prompt="hello")
    assert sent[-1][1]["body"]["input"] == "hello" and sent[-1][1]["body"]["level"] == "ERROR"
    telemetry.score("extraction_kept", 0.75, "changed: kids")
    assert sent[-1][-1]["type"] == "score-create" and sent[-1][-1]["body"]["value"] == 0.75
