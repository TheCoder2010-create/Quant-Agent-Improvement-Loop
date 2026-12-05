"""HALO-compatible local trace export for SDK or Codex-backed runs."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from typing import Any, Iterable, Mapping

EXPORT_SCHEMA_VERSION = 1
OBSERVATION_KIND_BY_TYPE = {
    "agent": "AGENT", "generation": "LLM", "response": "LLM", "function": "TOOL",
    "mcp_tools": "TOOL", "handoff": "CHAIN", "guardrail": "GUARDRAIL",
}


@dataclass(frozen=True)
class HaloExportContext:
    project_id: str
    service_name: str
    service_version: str | None = None
    deployment_environment: str | None = None
    extra_resource_attributes: Mapping[str, Any] | None = None


class HaloJsonlTraceProcessor:
    """Write one HALO/OpenTelemetry-style JSON object per completed span."""

    def __init__(self, path: Path, *, ctx: HaloExportContext):
        self._path = path
        self._ctx = ctx
        self._lock = threading.Lock()
        self._handle = path.open("a", encoding="utf-8")
        self._trace_meta: dict[str, tuple[str | None, str | None, dict[str, Any]]] = {}

    def on_trace_start(self, trace: Any) -> None:
        data = trace.export() or {}
        trace_id = _strip_prefix(data.get("id"), "trace_") or ""
        metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
        self._trace_meta[trace_id] = (data.get("workflow_name"), data.get("group_id"), metadata)

    def on_trace_end(self, trace: Any) -> None:
        data = trace.export() or {}
        self._trace_meta.pop(_strip_prefix(data.get("id"), "trace_") or "", None)

    def on_span_start(self, span: Any) -> None:
        return None

    def on_span_end(self, span: Any) -> None:
        exported = span.export() or {}
        trace_id = _strip_prefix(exported.get("trace_id"), "trace_") or ""
        workflow, group_id, metadata = self._trace_meta.get(trace_id, (None, None, {}))
        line = span_to_halo_jsonl_line(span, ctx=self._ctx, workflow_name=workflow, group_id=group_id, trace_metadata=metadata)
        with self._lock:
            self._handle.write(json.dumps(line, separators=(",", ":"), ensure_ascii=False, default=str) + "\n")

    def write_synthetic_span(self, *, trace_id: str, span_id: str, name: str, observation_kind: str, attributes: Mapping[str, Any]) -> None:
        line = synthetic_span(trace_id=trace_id, span_id=span_id, name=name, observation_kind=observation_kind, attributes=dict(attributes), ctx=self._ctx)
        with self._lock:
            self._handle.write(json.dumps(line, separators=(",", ":"), ensure_ascii=False, default=str) + "\n")

    def shutdown(self) -> None:
        with self._lock:
            self._handle.flush()
            self._handle.close()

    def force_flush(self) -> None:
        with self._lock:
            self._handle.flush()


def setup_halo_tracing(path: str | Path, *, project_id: str, service_name: str = "quant-research-analyst", service_version: str | None = None, deployment_environment: str | None = None, extra_resource_attributes: Mapping[str, Any] | None = None) -> HaloJsonlTraceProcessor:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    return HaloJsonlTraceProcessor(target, ctx=HaloExportContext(project_id, service_name, service_version, deployment_environment, extra_resource_attributes))


def span_to_halo_jsonl_line(span: Any, *, ctx: HaloExportContext, workflow_name: str | None = None, group_id: str | None = None, trace_metadata: Mapping[str, Any] | None = None) -> dict[str, Any]:
    raw = span.export() or {}
    data = raw.get("span_data") or {}
    span_type = str(data.get("type") or "custom")
    attrs, projection = _attributes_for_span_type(span_type, data)
    if workflow_name: attrs["agent.workflow.name"] = workflow_name
    if group_id: attrs["agent.workflow.group_id"] = group_id
    for key, value in (trace_metadata or {}).items(): attrs[f"agent.trace_metadata.{key}"] = value if _json_safe(value) else _json(value)
    attrs.update({"inference.export.schema_version": EXPORT_SCHEMA_VERSION, "inference.project_id": ctx.project_id, "inference.observation_kind": OBSERVATION_KIND_BY_TYPE.get(span_type, "SPAN"), "inference.llm.provider": projection.get("llm_provider"), "inference.llm.model_name": projection.get("llm_model_name"), "inference.llm.input_tokens": projection.get("input_tokens"), "inference.llm.output_tokens": projection.get("output_tokens"), "inference.agent_name": projection.get("agent_name") or ""})
    resource = {"service.name": ctx.service_name}
    if ctx.service_version: resource["service.version"] = ctx.service_version
    if ctx.deployment_environment: resource["deployment.environment"] = ctx.deployment_environment
    resource.update(ctx.extra_resource_attributes or {})
    error = raw.get("error")
    return {"trace_id": _strip_prefix(raw.get("trace_id"), "trace_") or "", "span_id": _strip_prefix(raw.get("id"), "span_") or "", "parent_span_id": _strip_prefix(raw.get("parent_id"), "span_") or "", "trace_state": "", "name": _span_name(span_type, data), "kind": "SPAN_KIND_CLIENT" if span_type in {"generation", "response"} else "SPAN_KIND_INTERNAL", "start_time": _to_otlp_timestamp(raw.get("started_at")), "end_time": _to_otlp_timestamp(raw.get("ended_at")), "status": {"code": "STATUS_CODE_ERROR" if error else "STATUS_CODE_OK", "message": str((error or {}).get("message") or "")}, "resource": {"attributes": resource}, "scope": {"name": "quant-agent-runtime", "version": _sdk_version()}, "attributes": {key: value for key, value in attrs.items() if value is not None}}


def _attributes_for_span_type(span_type: str, data: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    if span_type in {"generation", "response"}:
        usage = data.get("usage") or {}
        return _drop_none({"openinference.span.kind": "LLM", "llm.provider": "openai", "llm.model_name": data.get("model"), "llm.input_messages": _json(data.get("input") or []), "llm.output_messages": _json(data.get("output") or []), "llm.token_count.prompt": _int(usage.get("input_tokens") or usage.get("prompt_tokens")), "llm.token_count.completion": _int(usage.get("output_tokens") or usage.get("completion_tokens"))}), {"llm_provider": "openai", "llm_model_name": data.get("model"), "input_tokens": _int(usage.get("input_tokens")), "output_tokens": _int(usage.get("output_tokens"))}
    if span_type == "agent": return _drop_none({"openinference.span.kind": "AGENT", "agent.name": data.get("name"), "agent.tools": _json(data.get("tools"))}), {"agent_name": data.get("name")}
    if span_type == "function": return _drop_none({"openinference.span.kind": "TOOL", "tool.name": data.get("name"), "input.value": data.get("input"), "output.value": data.get("output")}), {}
    return _drop_none({"openinference.span.kind": "CHAIN", "sdk.span.type": span_type, "sdk.span.name": data.get("name"), "sdk.data": _json(data.get("data"))}), {}


def synthetic_span(*, trace_id: str, span_id: str, name: str, observation_kind: str, attributes: dict[str, Any], ctx: HaloExportContext) -> dict[str, Any]:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f000Z")
    attrs = {"openinference.span.kind": observation_kind, "inference.export.schema_version": EXPORT_SCHEMA_VERSION, "inference.project_id": ctx.project_id, "inference.observation_kind": observation_kind, **attributes}
    return {"trace_id": _strip_prefix(trace_id, "trace_"), "span_id": _strip_prefix(span_id, "span_"), "parent_span_id": "", "trace_state": "", "name": name, "kind": "SPAN_KIND_INTERNAL", "start_time": now, "end_time": now, "status": {"code": "STATUS_CODE_OK", "message": ""}, "resource": {"attributes": {"service.name": ctx.service_name}}, "scope": {"name": "quant-agent-runtime", "version": "1"}, "attributes": attrs}


def _strip_prefix(value: Any, prefix: str) -> str | None:
    if not value: return None
    text = str(value)
    return text[len(prefix):] if text.startswith(prefix) else text


def _to_otlp_timestamp(value: str | None) -> str:
    if not value: return ""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    return parsed.strftime("%Y-%m-%dT%H:%M:%S.") + f"{parsed.microsecond:06d}000Z"


def _span_name(span_type: str, data: Mapping[str, Any]) -> str: return f"{span_type}.{data.get('name')}" if data.get("name") else span_type
def _json(value: Any) -> str | None: return None if value is None else json.dumps(value, default=str, separators=(",", ":"))
def _json_safe(value: Any) -> bool: return isinstance(value, (str, int, float, bool)) or value is None
def _int(value: Any) -> int | None:
    try: return None if value is None else int(value)
    except (TypeError, ValueError): return None
def _drop_none(values: Mapping[str, Any]) -> dict[str, Any]: return {key: value for key, value in values.items() if value is not None}
def _sdk_version() -> str:
    try: return version("openai-agents")
    except Exception: return "codex-direct"
