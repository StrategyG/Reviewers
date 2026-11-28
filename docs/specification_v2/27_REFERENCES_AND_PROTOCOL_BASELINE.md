# 27 — References & Protocol Baseline

## MCP normative reference

The implementation must check the official MCP specification and SDK documentation at the start of development and before upgrading the supported protocol version.

Design baseline selected for this specification: **MCP Specification `2026-07-28`**.

Official references:

1. [MCP Specification — 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28) — protocol overview, base protocol, capabilities and extensions.
2. [MCP Architecture — 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/architecture) — host/client/server roles and separation of responsibilities.
3. [MCP Server Tools — 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) — tool definitions, invocation and user-control guidance.
4. [MCP Server Resources — 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/server/resources) — resource exposure and reads.
5. [MCP Server Prompts — 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/server/prompts) — reusable prompt templates.
6. [MCP Transports — 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports) — transport requirements and options.
7. [MCP Authorization — 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization) — remote HTTP authorization considerations.

## Interpretation rules

- MCP defines standardized communication and capability exposure; it does not define the application's document domain model or require a particular LLM orchestration design.
- Host/client/server responsibility boundaries must be preserved.
- Use tools for actions, resources for read-oriented context, and prompts for reusable templates.
- Do not assume implicit protocol connection state is a durable project memory store.
- Optional capabilities/extensions must be negotiated and tested; core document operations must not require optional extensions.
- The selected SDK's actual feature support must be verified before implementing a capability.

This document is a technical reference list, not a replacement for the normative MCP specification.
