"""Personal-use priorities; effort is a relative estimate, never a quota promise."""

IMPROVEMENTS = [
    (
        "Pair mini and PC",
        "Low–medium",
        "None",
        "Physical setup pending",
        "Run host diagnostics, start hosts, compare fingerprints and pair.",
    ),
    (
        "Truthful device status",
        "Low",
        "None",
        "Implemented",
        "Local controller, pending hosts and paired peers have distinct states.",
    ),
    (
        "Physical desktop/input checks",
        "Medium–high",
        "None",
        "Physical checks pending",
        "Verify permissions, keyboard/IME, Retina, displays and reconnect on real devices.",
    ),
    (
        "Network and latency diagnostics",
        "Low–medium",
        "None",
        "Implemented; route tests pending",
        "Read-only Tailscale status and bounded TCP checks; not video latency.",
    ),
    (
        "Host lifecycle and reconnect",
        "Medium–high",
        "None",
        "Implemented; cross-device checks pending",
        "Saved settings, optional host survival after UI closes, managed restart/stop and existing bounded reconnect.",
    ),
    (
        "Agent usage controls",
        "Medium",
        "Reduces avoidable calls",
        "Implemented",
        "One concurrent contribution by default, explicit turns/timeouts and context limits; not a billing cap.",
    ),
    (
        "One real cross-device task",
        "Medium–high",
        "Moderate",
        "Live acceptance pending",
        "Implement, review and test with actual signed-in CLIs; fixture tests are insufficient.",
    ),
    (
        "Project mapping and revision handoffs",
        "Medium",
        "None for mapping; model use for interpretation",
        "Implemented",
        "Link clones by logical name and inspect revisions; no automatic Git synchronization.",
    ),
    (
        "Compact selective context",
        "Medium",
        "Can reduce input usage",
        "Implemented",
        "Bound addressed history while preserving the current assignment; no model summary call.",
    ),
    (
        "Advanced terminal recovery",
        "High",
        "None for shell; normal Codex usage",
        "Deferred expansion",
        "Existing reconnect survives controller loss, not host restart.",
    ),
    (
        "Transfer bandwidth limit",
        "Medium",
        "None",
        "Implemented",
        "Configurable aggregate pacing on the controller connection; existing verified resume retained.",
    ),
    (
        "Skill dependency checks",
        "Low–medium",
        "None",
        "Implemented",
        "Read declarative requirements; check tools/files without running skill scripts.",
    ),
    (
        "Gemini CLI diagnosis",
        "Low–high",
        "No Codex model needed for version check",
        "Remote diagnosis pending",
        "Existing tools doctor captures executable/version failures; needs mini access.",
    ),
    (
        "OS credential vault",
        "Medium–high",
        "None",
        "Deferred",
        "Current atomic user-restricted state remains; vault integration is not delivered.",
    ),
    (
        "Detected development ports",
        "Low–medium",
        "None",
        "Implemented",
        "List listening services and explicitly choose which port to forward.",
    ),
    (
        "Hardware video encoding",
        "Very high",
        "None",
        "Deferred",
        "Measure routes and actual desktop latency before native encoder work.",
    ),
    (
        "Audio / advanced clipboard",
        "High–very high",
        "None",
        "Deferred",
        "Only add when the coding workflow needs it.",
    ),
    (
        "Automatic GPU scheduling",
        "High",
        "Depends on dispatched work",
        "Deferred",
        "Select specialist workloads manually first.",
    ),
    (
        "Automatic folder sync",
        "High",
        "None inherently",
        "Deferred",
        "Use reviewed Git exchange and explicit transfers.",
    ),
    (
        "Expanded autonomous teams",
        "Very high",
        "Potentially high",
        "Deferred expansion",
        "Existing communication paths remain available; activate only useful participants.",
    ),
    (
        "UI perfection / public release",
        "Very high",
        "None inherently",
        "Out of scope",
        "No visual redesign, publishing or public infrastructure work.",
    ),
]


def markdown():
    lines = [
        "# Personal improvement leaderboard",
        "",
        "Implementation usage is relative Codex development effort, not a guaranteed Plus quota or cash estimate. During-use estimates exclude development. Opening this leaderboard makes no model calls.",
        "",
        "| Rank | Improvement | Codex to implement | Codex during use | Status |",
        "|---:|---|---|---|---|",
    ]
    lines += [
        f"| {i} | {name} | {effort} | {usage} | {status} |"
        for i, (name, effort, usage, status, _) in enumerate(IMPROVEMENTS, 1)
    ]
    return "\n".join(lines) + "\n"
