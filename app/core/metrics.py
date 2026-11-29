"""In-process Prometheus metrics (P5).

A tiny registry with no third-party dependency: counters and
histograms rendered in the Prometheus text exposition format
(``GET /metrics``). The format — not a client library — is what a
scraper reads, so a hand-rolled renderer is the whole contract.

Scope and limits, stated plainly:

- Counters live in this process only. With N MCP/API processes
  behind one URL each process reports its own numbers; a scraper
  sums them (the standard Prometheus deployment shape). Nothing
  here pretends to be a shared store.
- Labels are low-cardinality by construction: tool names (a fixed
  set of ~40), provider/model names (configured adapters only),
  statuses (``ok`` or a domain error code). No user ids, project
  ids, or free text ever become a label value.

Thread-safe: every mutation takes one lock (tool calls can run
concurrently across HTTP sessions; stdio is sequential).
"""

from __future__ import annotations

import threading

_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)


def _escape_label(value: str) -> str:
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
    )


def _labels(**pairs: str) -> str:
    # Caller order is kept (tool, then status; provider, model, then
    # status) — the rendered series read better that way, and the
    # order is fixed at each call site, so output is deterministic.
    return ",".join(f'{k}="{_escape_label(v)}"' for k, v in pairs.items())


class MetricsRegistry:
    """Counters + histograms for MCP tool calls and provider calls."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tool_calls: dict[tuple[str, str], int] = {}
        self._tool_durations: dict[str, list[float]] = {}
        self._provider_calls: dict[tuple[str, str, str], int] = {}
        self._provider_tokens: dict[tuple[str, str, str], int] = {}
        self._provider_durations: dict[str, list[float]] = {}

    def reset(self) -> None:
        """Clear every series. Tests only — never called in production."""
        with self._lock:
            self._tool_calls.clear()
            self._tool_durations.clear()
            self._provider_calls.clear()
            self._provider_tokens.clear()
            self._provider_durations.clear()

    # --- observation ---------------------------------------------------

    def observe_tool_call(self, tool: str, status: str, duration_seconds: float) -> None:
        with self._lock:
            key = (tool, status)
            self._tool_calls[key] = self._tool_calls.get(key, 0) + 1
            self._tool_durations.setdefault(tool, []).append(duration_seconds)

    def observe_provider_call(
        self, provider: str, model: str, status: str,
        duration_seconds: float, usage: dict | None = None,
    ) -> None:
        with self._lock:
            key = (provider, model, status)
            self._provider_calls[key] = self._provider_calls.get(key, 0) + 1
            self._provider_durations.setdefault(provider, []).append(duration_seconds)
            for kind in ("prompt_tokens", "completion_tokens", "total_tokens"):
                tokens = (usage or {}).get(kind)
                if isinstance(tokens, (int, float)) and tokens:
                    token_key = (provider, model, kind)
                    self._provider_tokens[token_key] = (
                        self._provider_tokens.get(token_key, 0) + int(tokens)
                    )

    # --- rendering -----------------------------------------------------

    @staticmethod
    def _histogram_lines(
        name: str, help_text: str, observations: dict[str, list[float]],
        *, label_key: str,
    ) -> list[str]:
        lines = [f"# HELP {name} {help_text}", f"# TYPE {name} histogram"]
        for label_value, values in sorted(observations.items()):
            label = _labels(**{label_key: label_value})
            for bucket in _BUCKETS:
                count = sum(1 for v in values if v <= bucket)
                lines.append(f'{name}_bucket{{{label},le="{bucket:g}"}} {count}')
            lines.append(f'{name}_bucket{{{label},le="+Inf"}} {len(values)}')
            lines.append(f'{name}_sum{{{label}}} {sum(values)!r}')
            lines.append(f'{name}_count{{{label}}} {len(values)}')
        return lines

    def render_prometheus(self) -> str:
        """Render every series in Prometheus text format."""
        with self._lock:
            tool_calls = dict(self._tool_calls)
            tool_durations = {k: list(v) for k, v in self._tool_durations.items()}
            provider_calls = dict(self._provider_calls)
            provider_tokens = dict(self._provider_tokens)
            provider_durations = {k: list(v) for k, v in self._provider_durations.items()}
        lines: list[str] = []
        lines.append("# HELP gde_mcp_tool_calls_total MCP tool calls by tool and outcome status.")
        lines.append("# TYPE gde_mcp_tool_calls_total counter")
        for (tool, status), count in sorted(tool_calls.items()):
            lines.append(
                f'gde_mcp_tool_calls_total{{{_labels(tool=tool, status=status)}}} {count}'
            )
        lines.extend(self._histogram_lines(
            "gde_mcp_tool_call_duration_seconds",
            "MCP tool call duration in seconds.",
            tool_durations,
            label_key="tool",
        ))
        lines.append("# HELP gde_provider_calls_total Provider generation calls by provider, model and outcome status.")
        lines.append("# TYPE gde_provider_calls_total counter")
        for (provider, model, status), count in sorted(provider_calls.items()):
            lines.append(
                f'gde_provider_calls_total{{{_labels(provider=provider, model=model, status=status)}}} {count}'
            )
        lines.append("# HELP gde_provider_tokens_total Provider tokens consumed by provider, model and kind.")
        lines.append("# TYPE gde_provider_tokens_total counter")
        for (provider, model, kind), count in sorted(provider_tokens.items()):
            lines.append(
                f'gde_provider_tokens_total{{{_labels(provider=provider, model=model, kind=kind)}}} {count}'
            )
        lines.extend(self._histogram_lines(
            "gde_provider_call_duration_seconds",
            "Provider generation call duration in seconds.",
            provider_durations,
            label_key="provider",
        ))
        return "\n".join(lines) + "\n"


# Process-wide singleton: the MCP server, the API app and the worker
# all observe into the same registry within one process.
metrics = MetricsRegistry()


def observe_tool_call(tool: str, status: str, duration_seconds: float) -> None:
    metrics.observe_tool_call(tool, status, duration_seconds)


def observe_provider_call(
    provider: str, model: str, status: str,
    duration_seconds: float, usage: dict | None = None,
) -> None:
    metrics.observe_provider_call(provider, model, status, duration_seconds, usage)


def render_prometheus() -> str:
    return metrics.render_prometheus()
