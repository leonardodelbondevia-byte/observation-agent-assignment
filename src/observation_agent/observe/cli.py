"""Commands that Claude Code runs during /observe.

    python -m observation_agent.observe plan       # batches for the whole corpus; keeps finished work
    python -m observation_agent.observe next -n 10 # the agent to start now, and the task text for each
    python -m observation_agent.observe collect    # check the answers; keep, or refuse and offer again
    python -m observation_agent.observe retry ID   # offer failed work again
    python -m observation_agent.observe status     # the current stage and what is left
    python -m observation_agent.observe publish    # only a complete run; writes output/observe/
    python -m observation_agent.observe verify     # check what is published; writes nothing

Repeat next, agents, collect until next reports the stage "publish". No
command starts an agent or calls a model.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from observation_agent.analysis.opportunities import OpportunityError
from observation_agent.observe.batches import BatchError
from observation_agent.observe.flow import Flow, Paths
from observation_agent.observe.publish import PublishError, publish, verify
from observation_agent.observe.store import StoreError


def cmd_plan(flow: Flow, args) -> tuple[int, dict]:
    return 0, flow.make_plan()


def cmd_next(flow: Flow, args) -> tuple[int, dict]:
    result = flow.next_tasks(args.number)
    return (1 if result.get("failed") and not result["tasks"] else 0), result


def cmd_collect(flow: Flow, args) -> tuple[int, dict]:
    result = flow.collect(dict(pair.split("=", 1) for pair in args.agent if "=" in pair))
    return (1 if result["refused"] else 0), result


def cmd_retry(flow: Flow, args) -> tuple[int, dict]:
    for key in args.ids:
        flow.store.batch_file(key)       # validates the id
        flow.store.log("retry_allowed", key)
    return cmd_status(flow, args)


def cmd_status(flow: Flow, args) -> tuple[int, dict]:
    stage = flow.stage()
    return 0, {"stage": stage.name, "items": len(stage.items),
               "left": sum(flow.store.result(i.key) is None for i in stage.items)}


def cmd_publish(flow: Flow, args) -> tuple[int, dict]:
    return 0, publish(flow)


def cmd_verify(flow: Flow, args) -> tuple[int, dict]:
    result = verify(flow)
    return (0 if result["status"] == "verified" else 1), result


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="observation-observe", description=__doc__.split("\n")[0])
    top.add_argument("--root", type=Path, default=Path("."))
    top.add_argument("--state", type=Path, default=None, help="another state folder, for a trial")
    commands = top.add_subparsers(dest="command", required=True)
    for name, run in (("plan", cmd_plan), ("next", cmd_next), ("collect", cmd_collect), ("retry", cmd_retry),
                      ("status", cmd_status), ("publish", cmd_publish), ("verify", cmd_verify)):
        command = commands.add_parser(name)
        command.set_defaults(run=run)
        if name == "next":
            command.add_argument("-n", "--number", type=int, default=10)
        elif name == "collect":
            command.add_argument("--agent", action="append", default=[], metavar="ID=AGENT_ID",
                                 help="which subagent answered, for the ledger")
        elif name == "retry":
            command.add_argument("ids", nargs="+")
    return top


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        code, result = args.run(Flow(Paths(args.root, args.state)), args)
    except (StoreError, BatchError, PublishError) as error:
        print(f"stopped: {error}", file=sys.stderr)
        return 1
    except OpportunityError:        # its message can quote a message
        print("stopped: a source check failed", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return code
