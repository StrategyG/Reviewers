"""CLI for the R4.4 control-plane driver.

    GDE_MCP_USER_EMAIL=admin@example.com .venv/bin/python -m app.control_plane \\
        run --create-project "Widget API docs" --brief-file brief.json \\
        --state-file /tmp/driver-state.json

The run stops at the first human gate (DRAFT plan, or submitted
reviews awaiting a decision) and prints the run result as JSON on
stdout. Resume after the human clears the gate::

    .venv/bin/python -m app.control_plane run --state-file /tmp/driver-state.json

Exit codes: 0 = clean stop at a human gate (AWAITING_PLAN_APPROVAL or
AWAITING_HUMAN_REVIEW); 1 = needs human attention
(NEEDS_HUMAN_REVISION, BLOCKED, FAILED); 2 = CLI usage error.
The driver never approves, decides a review, waives, or releases
anything — see docs/CONTROL_PLANE.md.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.control_plane import (
    DriverConfig,
    DriverStatus,
    StdioMcpClient,
    run_driver,
)

CLEAN_STATES = {
    DriverStatus.AWAITING_PLAN_APPROVAL,
    DriverStatus.AWAITING_HUMAN_REVIEW,
}


def _load_json(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _load_state(path: str) -> dict:
    try:
        data = _load_json(path)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _build_config(args: argparse.Namespace) -> DriverConfig:
    state: dict = {}
    if args.state_file:
        state = _load_state(args.state_file)
    brief = None
    if args.brief_file:
        brief = _load_json(args.brief_file)
        if not isinstance(brief, dict):
            raise ValueError("--brief-file must contain a JSON object")
    return DriverConfig(
        project_id=args.project_id or state.get("project_id"),
        project_name=args.create_project or "Control-plane run",
        brief=brief,
        plan_id=args.plan_id or state.get("plan_id"),
        reviewer_email=args.reviewer_email,
        engine=args.engine,
        max_revision_rounds=args.max_revision_rounds,
        max_generation_calls=args.max_generation_calls,
        poll_interval_seconds=args.poll_interval_seconds,
        poll_timeout_seconds=args.poll_timeout_seconds,
        state_file=args.state_file,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="R4.4 control-plane driver (MCP only).")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run (or resume) the driver")
    run.add_argument("--project-id",
                     help="existing project UUID (else --create-project)")
    run.add_argument("--create-project",
                     help="create a project with this name")
    run.add_argument("--brief-file",
                     help="JSON file with update_brief fields")
    run.add_argument("--plan-id", help="resume an approved plan")
    run.add_argument("--reviewer-email",
                     help="reviewer member email (default: project OWNER)")
    run.add_argument("--engine", default="template",
                     choices=["template", "provider"],
                     help="generation engine (default: template)")
    run.add_argument("--max-revision-rounds", type=int, default=3)
    run.add_argument("--max-generation-calls", type=int, default=25)
    run.add_argument("--poll-interval-seconds", type=float, default=2.0)
    run.add_argument("--poll-timeout-seconds", type=float, default=300.0)
    run.add_argument("--state-file",
                     help="resumable driver state (JSON)")
    run.add_argument("--print-state-file", action="store_true",
                     help="also print the state-file path on stderr")
    args = parser.parse_args(argv)

    try:
        config = _build_config(args)
    except ValueError as exc:
        print(f"control-plane: {exc}", file=sys.stderr)
        return 2
    if config.project_id is None and args.create_project is None \
            and not (args.state_file and _load_state(args.state_file).get(
                "project_id")):
        print("control-plane: give --project-id, --create-project, or a "
              "state file holding a project_id", file=sys.stderr)
        return 2

    try:
        with StdioMcpClient() as client:
            result = run_driver(client, config)
    except Exception as exc:  # noqa: BLE001 - CLI reports, exit 1
        print(f"control-plane: driver transport failed: {exc}",
              file=sys.stderr)
        return 1

    print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    if args.state_file and args.print_state_file:
        print(f"state: {args.state_file}", file=sys.stderr)
    return 0 if result.status in CLEAN_STATES else 1


if __name__ == "__main__":
    raise SystemExit(main())
