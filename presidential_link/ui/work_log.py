"""Readable work history for a single Collaboration request."""

from __future__ import annotations

from datetime import datetime


def format_work(work):
    lines = [f"{work['status'].replace('_', ' ').capitalize()} · {work['turns']} turns"]
    if work["unavailable"]:
        lines.extend(["", "Unavailable agents", *work["unavailable"].values()])
    if not work["runs"]:
        lines.extend(["", "No agent has started work yet."])
    for run in work["runs"]:
        status = run.get("provider_status") or run["status"]
        lines += [
            "",
            f"{run['agent']} · {run['device']} · {run['provider']}",
            status.replace("_", " ").capitalize(),
        ]
        if run.get("model"):
            lines.append(f"Requested model  {run['model']}")
        if run.get("session_id"):
            lines.append(f"Codex session ID  {run['session_id']}")
        if run.get("started"):
            start = datetime.fromtimestamp(run["started"]).strftime("%H:%M:%S")
            end = datetime.fromtimestamp(run["finished"]).strftime("%H:%M:%S") if run.get("finished") else ""
            lines.append(f"Started {start}" + (f" · Finished {end}" if end else ""))
        if run.get("scope"):
            lines.append(run["scope"])
        if run.get("branch"):
            lines.append(f"Branch  {run['branch']}")
        if run["activity"] is None:
            lines.append("This run has no recorded tool activity.")
        elif not run["activity"]:
            lines.append("No tool calls reported.")
        if run.get("omitted"):
            lines.append(f"{run['omitted']} earlier activities omitted.")
        for step in run["activity"] or []:
            status = step["status"].replace("_", " ")
            if step["kind"] == "command_execution":
                exit_status = f" · exit {step['exit_code']}" if "exit_code" in step else ""
                lines += ["", f"Command · {status}{exit_status}", step["command"]]
                if step.get("output"):
                    lines.append(step["output"])
            elif step["kind"] == "file_change":
                lines += ["", f"File changes · {status}"]
                lines.extend(f"  {file['kind']}  {file['path']}" for file in step["files"])
            elif step["kind"] == "mcp_tool_call":
                lines += ["", f"Tool · {status}", " · ".join(filter(None, (step["server"], step["tool"])))]
            elif step["kind"] == "web_search":
                lines += ["", f"Search · {status}", step["query"]]
            elif step["kind"] == "todo_list":
                lines += ["", "Task checklist"]
                lines.extend(("✓ " if item["completed"] else "○ ") + item["text"] for item in step["tasks"])
        if run.get("changed_files"):
            lines += ["", "Worktree changes", *(str(path) for path in run["changed_files"])]
        usage = run.get("usage")
        if isinstance(usage, dict):
            counters = [
                f"{key.replace('_', ' ')} {value:,}" for key, value in usage.items() if type(value) is int
            ]
            if counters:
                lines += ["", "Provider usage · " + " · ".join(counters)]
        if run.get("error"):
            lines += ["", "Run error", run["error"]]
        if run.get("diagnostics"):
            lines += ["", "Provider diagnostics", run["diagnostics"]]
    return "\n".join(lines)
