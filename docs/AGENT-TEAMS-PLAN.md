# Confirmed plan: teams of agents across devices

Confirmed with the user on November 17, 2026.

## Product requirement and current status

Each device hosts a group of coding agents. Agents inside a group collaborate, groups collaborate with other groups, and selected individuals can communicate across groups. Every device has a primary responsibility, and every agent has a defined job matched to its demonstrated capabilities.

The v0.3 implementation now includes the software hierarchy: device-group membership, task representatives, group/individual routing, capability and reviewed-evidence matching, durable ordered inbox/outbox receipts, scoped jobs, individual/group controls, reviewed Git patch exchange, and a checkpointed coordinator move. Legacy v0.2 flat rooms are migrated for compatibility. Capability tags are declarations until supported by user-reviewed run evidence; model competence is not inferred from provider names. Physical host installation, pairing and live multi-provider acceptance remain pending. Local fixture tests do not establish that the hierarchy is working on the user's physical devices.

## Organization

```text
User / MacBook control interface
             |
Project task room and coordinator (initially on the Mac mini)
             |
     +-------+----------------+-------------------+
     |                        |                   |
Mac mini team          Windows PC team       MacBook team
Representative         Representative        Representative
  + planner              + GPU specialist     + user liaison
  + implementer          + Windows specialist + review/triage
  + reviewer             + test runner         + lightweight tasks
```

The diagram shows starting responsibilities, not fixed headcounts or promises about which provider can fill each job. A device can host several agents from one provider or a mix of Codex, Gemini, Antigravity and later Claude, subject to available supported interfaces and authenticated installations. Only agents selected for an active task are launched.

Each physical device has a stable identity and team definition. A project task includes only the selected members of those teams; unrelated projects and private provider chats are not automatically included. A provider, model, process/session and device are distinct identities: two Codex agents can be different participants with different jobs and worktrees.

## Communication model

Use **representatives by default, with task-scoped direct communication available**. This keeps routine coordination understandable while letting specialists work directly when it helps.

| Pattern | Planned behavior |
| --- | --- |
| Individual → individual in the same device group | Direct questions, findings, reviews and subtask requests through the shared router. |
| Individual → its group | Send a group message or request help; the representative coordinates responsibility. |
| Group → another group | Its representative sends an objective, constraints, evidence and expected result to the other group's representative. |
| Individual → individual on another device | Allowed when both are selected for the task and the requested work is within their assigned capabilities/access. The representatives receive a concise coordination record. |
| Individual → another group | Address the destination group; its representative assigns an eligible member or reports that nobody can perform it. |
| User → any individual, group, or the whole task | Ask questions, change task instructions, pause or stop within the UI. |

All paths use the same authenticated router and task journal. They are not unmanaged private network connections between CLI processes. Each agent can read the conversation addressed to it plus relevant shared decisions. Broad announcements are explicit; the system does not broadcast every token or every private message to every agent.

A group's representative is selected per task. It consolidates progress, resolves ownership questions and routes cross-group work. It is not automatically Codex and is not an unrestricted administrator. A coordinator enforces membership, authorization, delivery and budgets; an LLM representative supplies reasoning and summaries. Neither can silently add participants, grant permissions, or expand the user's objective.

## Device responsibilities

| Device | Initial primary job | Other allowed work |
| --- | --- | --- |
| Primary Mac host (e.g. Mac mini) | Main development host; default coordinator; planning, implementation and integration work. | Reviews, ordinary builds/tests and persistent project services. |
| Windows GPU workstation | Specialist workloads needing its GPU, Windows environment, or workstation resources. | GPU computation, suitable local-model workloads, Windows compatibility checks, heavier tests/builds. Availability is verified before assignment. |
| Laptop controller (e.g. MacBook) | User control interface; task supervision; review, triage and lightweight local work. | Local agents when selected and suitable; otherwise control the remote teams without running those jobs locally. |

These are editable responsibilities. Replacing the Air with a more powerful MacBook can change its role or move coordination without rebuilding the team model. Migration needs an explicit, checkpointed handoff so that two coordinators do not both dispatch the same pending work. A device's hardware is one input to scheduling, not proof that every GPU or model workload is supported.

## Individual agent jobs and capability matching

Give each participant one primary job for the task, such as planner, implementer, reviewer, test specialist, GPU specialist, Windows specialist, or documentation/context maintainer. Add a representative duty to an eligible member rather than creating an unnecessary always-running agent.

Every assignment records:

- Objective, owning group/agent, requested inputs and expected outputs.
- Acceptance checks and what counts as evidence, rather than an agent merely declaring success.
- Project/clone, branch/worktree, allowed paths and access mode.
- Required tools, environment, hardware and model capabilities.
- Turn/time/resource limits, dependencies and the next recipient of its result.

Maintain a capability registry for each installed agent: provider, configured model/profile when exposed, supported invocation/resume interface, sign-in/readiness, tool availability, task role preferences, access mode, resource needs and results of user-approved checks. Do not assign roles solely from provider names or assume an agent can use a model, tool, connector or GPU that is unavailable on its host.

The router rejects unsupported or unauthorized assignments with a visible reason. An agent can propose reassignment; an eligible selected teammate can take over within the task's existing limits. A new device, provider, permission scope or larger budget requires a user change to the task configuration.

## Work and shared context

- Keep one logical Git project with explicit mappings to its clones on the devices.
- Give editing agents separate branches/worktrees. Do not let several agents edit the same working folder concurrently.
- Track commits, diffs, artifacts and test environments so downstream agents know which version they are reviewing or testing. Messages alone are not source-code synchronization.
- Add an explicit reviewed mechanism for exchanging changes between clones. Do not silently merge into the main branch or push/publish changes.
- Share portable skills from a canonical project skill library, with provider adapters, version hashes, previews and conflict handling. Verify required scripts/tools on each device; a copied SKILL.md does not install its dependencies or provide missing capabilities.
- Store task decisions, structured handoffs and evidence in the task journal. Provider credentials, private chat histories and unrelated project context stay outside this shared record.

## Reliable communication and recovery

The requirement is dependable, automatic communication with visible recovery—not a promise that a network or model can never fail.

Plan durable outgoing queues, message IDs, sender/group/recipient/task IDs, parent/reply IDs, per-conversation sequence numbers, acknowledgements and bounded retry. Retried delivery must not launch the same job twice. Messages have a lifetime and task authority scope; cancelled/expired tasks do not keep dispatching work.

Display queued, delivered, processing, answered, failed and expired states. If a device disconnects, retain pending messages and resume within the authorized task limits when it returns. If a provider job was interrupted after potentially editing files, reconcile its checkpoint and worktree before repeating anything; do not claim exactly-once execution of arbitrary CLI side effects.

Expose individual and group progress, the reason for each assignment, blocked dependencies, remaining budgets and the actual communication path. Detect repeated discussion/delegation cycles and stop at task limits. A group that cannot finish must report its blocker, not fabricate another group's result or endlessly hand the task around.

## UI requirements

- A team map showing each device, its representative, members, capabilities and readiness.
- A task conversation with destinations for an agent, a group, selected groups or the whole task.
- Expandable group summaries with the underlying individual messages, assignments, code changes and test evidence.
- Clear ownership and dependency views for subtasks, including cross-device requests.
- Controls to configure representatives, roles, eligible peers and work access, with user-visible effects before starting.
- Pause/stop at task, group and individual levels; retained logs and explicit continuation/reconciliation after interruption.
- Editable device responsibility profiles for the future MacBook upgrade.

## Implementation order and acceptance

1. **Physical readiness:** finish authenticated pairing and host installation; establish provider CLI readiness on each real device.
2. **Group model:** add device teams, memberships, task-specific representatives, role contracts and capability records to persistence/API/UI.
3. **Routing:** support every communication pattern above, direct cross-group specialist requests, and representative coordination records without leaking unrelated conversations or credentials.
4. **Execution and artifacts:** enforce assignment eligibility, isolated workspaces, dependencies and explicit code/artifact exchange between clones.
5. **Durable recovery:** acknowledgements, idempotent delivery/job creation, offline queues, restart reconciliation, cancellation and bounded discussion loops.
6. **Live acceptance:** demonstrate a real multi-provider task with local team collaboration, group-to-group coordination, cross-group individual communication, evidence-based review and a final synthesis. Include a network interruption and show that work is not duplicated. Separately measure latency and recovery on the actual home/travel routes.

The product should be described as meeting this plan only after those end-to-end checks succeed. The existing v0.2 flat-room tests remain useful foundations, not proof of the complete team architecture.
