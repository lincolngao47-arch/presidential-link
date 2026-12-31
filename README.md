# Presidential Link

A **native, self-hosted remote workspace and cross-device AI coding-agent team room** for macOS and Windows workstations.

Control multiple machines over your own private Tailscale or ZeroTier network with pinned-TLS authentication, WebRTC remote desktop, persistent PTY terminals, SHA-256 resumable file transfers, local dev port forwarding, and coordinated multi-machine coding-agent rooms (Codex, Gemini CLI, Antigravity CLI, and Claude Code). Device roles are editable labels rather than fixed permissions, so any machine can serve as host, specialist, or controller.

**Status: runnable alpha (v0.7.8).** Real agent services, a full PySide6 desktop interface, and an 80-test integration suite are implemented. Hardware video encoding and live cross-platform latency tuning are on the [roadmap](docs/ROADMAP.md).

![Devices dashboard](docs/dashboard.png)

## Quick Start (macOS)

Clone the repository and run the setup helper (requires Python 3.11+):

```sh
git clone https://github.com/lincolngao47-arch/presidential-link.git
cd presidential-link
./scripts/Setup.command
./Launch.command
```

Or run manually from a virtual environment:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m presidential_link.app
```

The app does not expose this computer on the network when opened. Start hosting explicitly from **Host & settings**. Host settings persist. By default closing the controller stops its managed host; enable **Keep this user-started host running** to let it survive closing/reopening the controller. Stop/restart acts only on the recorded, identity-checked host process. It does not install a login/boot service. **Restart & renew pairing** ends existing host terminals/jobs and opens a new pairing window.

### Packaging for another Mac

The packaged Apple Silicon app requires macOS 14 or newer. Keep the installation in a stable path because macOS Screen Recording and Accessibility permissions are associated with the running application/interpreter.

## Install on Windows

Install Python 3.11+ and Git. In a PowerShell terminal opened in this repository:

```powershell
.\scripts\Setup.ps1
.\scripts\Start-Controller.ps1
```

If local PowerShell policy prevents running a downloaded script, use these equivalent commands directly:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m presidential_link.app
```

Windows uses a real ConPTY-backed terminal through `pywinpty`. Elevated apps, UAC/secure desktops, login screens, and pre-boot access are outside this version's control support.

## Pair your computers

1. For travel access, install and sign in to [Tailscale](https://tailscale.com/download) on both computers. Configure your tailnet to permit connections between these trusted devices. For home-only testing, a reachable LAN address also works.
2. On the host, open **Host & settings**. Set its **Bind address** to its Tailscale IP (or LAN IP). Select a shared root containing your projects. Start the host. `127.0.0.1` is intentionally local-only.
3. On the controller, click **Pair device**. Enter `https://HOST-IP:9417` and the one-use code shown on the host.
4. Compare the complete SHA-256 certificate fingerprint with the host's display before accepting. The pairing code is sent only after this step, over a connection pinned to that certificate.
5. Select the device and connect. Files, terminals and monitoring work independently of screen streaming.
6. On a Mac host, grant Screen Recording and Accessibility permissions to the actual host process (Python/Terminal for a source run, or the bundled application). Restart the host afterward. Streaming reports missing permission rather than claiming to work.

For a separate agent process:

```sh
.venv/bin/python -m presidential_link.agent --listen YOUR_TAILSCALE_IP --name "Mac mini" --root "$HOME" --pair
```

```powershell
.\scripts\Start-Agent.ps1 -Listen YOUR_TAILSCALE_IP -Name 'Windows Workstation' -Pair
```

Codes expire in ten minutes and can be used once. To open another pairing window, restart the agent with `--pair`. Saved controllers keep their credentials. Revoke a controller through **Host & settings → Trusted controllers**, or revoke all credentials locally with `python -m presidential_link.agent --revoke-all` using the same agent state directory.

Tailscale is an external prerequisite for this version's away-from-home setup. Presidential Link does not implement its own NAT traversal or public relay service. The RTT displayed in the app measures control-channel round-trip time, **not input-to-display latency**. A relayed Tailscale path can be slower; inspect it with `tailscale status` on the relevant device. [Connection types](https://tailscale.com/docs/reference/connection-types)

## Coding across Codex, Gemini, Antigravity and Claude

The recommended setup is one logical Git project, a primary clone on the Mac mini, and additional clones only where local work is needed. A Git worktree is local to its own computer; it does not synchronize branches across machines. Use normal Git fetch/push and review when exchanging commits. The app never pushes, merges, changes your main branch, or shares provider credentials automatically.

1. Connect to the host. In **Workspace**, enter the project folder **relative to the host's shared root**, e.g. `projects/my-app`, and save it.
2. Under **Collaboration**, inspect its branch, dirty files, worktrees, and available CLIs.
3. Create a named worktree for each separate coding task. Choose a destination inside the shared root. Uncommitted changes in the main working tree are preserved and are not copied into the new worktree.
4. Choose Codex, Gemini CLI, Antigravity CLI (`agy`), or Claude Code under **Terminal & coding tools** and click **Launch tool**. Each must be installed and available on the host agent's PATH. Desktop app installation alone does not guarantee CLI availability. Use the remote desktop for IDE-only installations.
5. Terminal sessions stay on the host through controller disconnects; use **Resume** to attach again. They do not survive stopping/restarting the host agent. The app does not attach to arbitrary pre-existing provider desktop chats.
6. Write an explicit Markdown handoff under `.presidential-link/handoffs/` with task, changes, checks, and next steps. The next tool can read this file in the same project/worktree. This does not convert private conversation histories between providers.

**Gemini on the Mac mini:** connect that device and use **Collaboration → Tools diagnostics**. This captures CLI discovery and version-check results without starting a model session. A fresh failure message is needed before diagnosing authentication, network, or runtime problems.

### Device teams and agent collaboration (v0.4)

Open **Collaboration → Device teams** on each paired v0.4 host. Set the device team's name and responsibility, then register its individual agents with a provider, primary job, model/profile label and capability tags. Multiple agents can use the same provider with different jobs. The model/profile field describes the CLI's configured profile; it does not override it.

**Check CLI / hardware** checks the executable/version and available NVIDIA hardware, not sign-in or model competence. Capability tags are declarations. To support a tag with evidence, complete a task run for that registered agent, inspect its real output/checks, then use **Record capability evidence** to select that run and describe what you verified. Changing provider/profile clears old evidence; disabling an agent invalidates its task grants. GPU and Windows tags are removed from grants when their corresponding host checks do not support them.

### Team chat (v0.7)

Open **Collaboration → Agent chat → Team settings** once to choose a lead, agents, and their project folders. The Mac mini is the default chat host when paired. Send a plain message to the lead, type `@` to pick a specialist or team, or select **Reply** to give a previous answer context. **New chat** works with one agent or a group. **Enter** sends and **Shift+Enter** adds a line.

Agents begin in discussion mode. **Allow once** authorizes the proposed edit in a separate worktree for one run. A proposal marked as a major change asks for explicit confirmation with its impact and rollback. Each approval stays tied to its original agent, project, and scope. Review the resulting diff in chat. Tests shown in agent replies are provider-reported. The CLI still applies its own permission rules.

**Do Not Disturb** moves attention cards into **Needs you later** while independent work continues. **Skip this step** shows the affected dependencies before saving your decision. Approvals continue to require your action. The initial budget is four turns per message with one active contribution. You must explicitly add turns when the budget runs out. Provider usage is shown when the CLI reports it.

### Advanced task rooms

Under **Advanced**, select the host, choose **New conversation**, enter your first message, and pick two to 24 registered agents. Choose a team lead per device or use its first selected member. Each device forms a team with its own responsibility. Each participant has a job and an access mode:

- **Discuss / review:** requests the provider's planning/read-only mode. The provider's configured permissions, hooks and tools still apply; planning mode is not OS containment.
- **Work in isolated branch:** creates a separate Git worktree and branch on the participant's host. Share a directory above the repository and ensure the clone has an initial commit. Existing uncommitted changes in the original working tree are preserved, not copied into the new worktree.

Creating the conversation prepares scoped runner access and worktrees. Click **Start agents** to request replies to the first message. For follow-ups, choose a recipient and click **Send & run**. When the turn limit is reached, messages can still be queued. Add turns under **Run settings** to run them. Runs use each CLI's existing sign-in, configuration and default model and consume its normal quota or billable usage.

#### Communication and job assignment

- Individuals can address other members of their own group directly.
- An individual's message to its own group is visible to that group.
- Cross-group messages go to the destination representative by default. Group assignments choose an eligible member, preferring the representative when it satisfies the requested capabilities.
- Individuals can address specialists on other devices directly. The two representatives receive a coordination notice, not a copy of private message content.
- In the **To** menu, choose an individual, a device team, **Team representatives**, or **Everyone**. Everyone requests a reply from every eligible participant.
- Agents can request follow-up contributions only from selected groups/members. Required capabilities, optional reviewed evidence and dependencies on earlier assignment results are checked before dispatch, and checked again against the host runner grant.

Use **Teams & jobs** to see responsibilities, change a representative, or pause, resume, or stop an individual or whole group. **Pause after turn** lets active contributions settle. **Run settings → Stop agents** cancels active turns and closes the conversation to further agent work. Agents cannot add peers or widen their permissions through the message protocol. Repeated identical delegation cycles are bounded. A new user instruction resets that cycle counter.

After individual contributions, device representatives summarize their own teams and one representative produces the overall synthesis. “Finished” means the configured collaboration session finished; it is not proof that every requested change or check succeeded. Review its evidence and blockers.

#### Durable delivery and recovery

**Delivery receipts** exposes message IDs, recipients, attempts and queued/delivered/processing/answered/failed/expired states. Each participant has ordered durable inbox messages. Delivery and job IDs are idempotent, so a lost HTTP acknowledgement or reconnect reuses the same job rather than launching a second edit. A host failure that leaves a run interrupted is surfaced for inspection rather than silently repeating side effects.

New v0.4 tasks default to one concurrent contribution per room and 12,000 history characters per contribution. Configure up to four concurrent contributions and 4,000–70,000 history characters when creating a task. These are workload controls, not provider token, account-quota or monetary caps. Separate rooms/manual sessions can still run concurrently. Legacy rooms keep their prior concurrency behavior. Prepared Codex prompt characters are shown in the task view; they exclude CLI internal context/tools and output and are not billed tokens.

The coordinator lives on the selected host. It continues after the controller disconnects, provided that host and participant host processes keep running. Closing the app stops its managed host unless **Keep this user-started host running** was enabled. Restarted coordinators require explicit continuation. Unreachable peers are retried with bounded backoff; healthy teams can keep progressing. Expired messages are not executed, and cancellation is best effort while a host is unreachable (the host-side turn timeout remains in force).

Limits are explicit: up to 120 initial turns, up to 500 total with explicit added budgets, a per-turn timeout up to 1800 seconds, and a two-hour wall-clock limit from first start. A room has up to 4096 individual deliveries and 128 pending assignments. Message lifetime defaults to 900 seconds. The router does not promise exactly-once execution of arbitrary external CLI side effects or perfect internet delivery.

#### Reviewed code exchange and coordinator moves

Separate devices have separate clones; conversation messages alone do not transfer code. After an editing run, pause the affected participants and use **Teams & jobs → Review code exchange**. Select the completed source run and another editing participant. Review the exact patch, file list and SHA-256 before applying. The patch is limited to 512 KB and 200 files, includes tracked changes and new regular files, and rejects common private configuration paths. This is not comprehensive secret detection: review the actual contents. The destination checks for conflicts and applies only to its isolated worktree. It does not stage, commit, merge, push or publish. Large assets use file transfer. The source is the current worktree, not an immutable historical snapshot of the chosen run.

Use **Move coordinator** after pausing and settling active/uncertain runs to transfer a task to another paired v0.4 host. The transfer includes its scoped runner credentials through pinned TLS. The old coordinator relinquishes dispatch first; the checkpoint is bound to the selected destination, and retrying import is idempotent. The destination remains paused until explicitly started. If transfer fails, retry the same destination rather than restoring a second dispatcher. Checkpoints are bounded to 16 MB uncompressed. This moves coordination, not the Git clones, running native provider chats or device file systems.

The CLI adapters use documented interfaces: [Codex exec](https://developers.openai.com/codex/noninteractive/), [Gemini headless](https://geminicli.com/docs/cli/headless/), [Antigravity stream JSON](https://antigravity.google/docs/cli/headless/), and [Claude print mode](https://code.claude.com/docs/en/headless). No approval-bypass flags are passed. CLI discovery includes common package-manager/user bin folders and the observed Codex CLI inside the installed ChatGPT app. Provider sign-in and headless permission denials remain visible failures, not something the router bypasses.

Task credentials allow only their scoped runner jobs, inbox messages and reviewed worktree artifacts; they cannot use general file, terminal or desktop APIs. Provider account credentials stay on their original hosts. Tokens and frozen prompts are excluded from public room views/exports. Team capability snapshots apply to the grants created for that task; create new grants/tasks when changing the capability contract.

The implemented hierarchy is described in [the confirmed team plan](docs/AGENT-TEAMS-PLAN.md). The live installation/pairing and multi-provider acceptance steps on your actual devices are still pending; see [pairing progress](docs/PAIRING.md). Tests use real local TLS/services/subprocesses with provider fixtures and do not consume model quota.

### Portable project skills

Keep source skills at `.agents/skills/<skill-name>/SKILL.md`, with scripts and references inside each skill directory. This project-level path is documented by [Codex](https://developers.openai.com/codex/skills/), [Gemini CLI](https://geminicli.com/docs/cli/skills/), and [current Antigravity](https://antigravity.google/docs/skills). [Claude Code](https://code.claude.com/docs/en/skills) uses `.claude/skills`; optional compatibility copies are supported.

In **Collaboration → Skill sync**, choose the destination device and project, preview changes, then apply. A destination can be the same host for Claude compatibility copies. New files are created; only files previously managed by this app and unchanged locally are updated. Conflicts are skipped, and modifications after preview invalidate the plan. Files are never deleted by sync. Bundles are limited to 1 MB and reject symlinks. Executable permission is preserved for helper scripts.

The app copies portable project skill bundles, not all installed plugins or user-global skills. Credentials, provider settings, hooks, permission rules, dependencies, MCP connections and tool-specific capabilities need their own setup. Review skill contents before syncing; a shared file format does not make every instruction portable. Git can distribute the canonical skills with the project as well.

## Features and limits

| Implemented | Current boundary |
| --- | --- |
| TLS with fingerprint pinning, one-use pairing, controller revocation | Controller tokens are in an atomic user-restricted local JSON file, not an OS credential vault. On Windows, protection also depends on the user profile's inherited ACLs. |
| Desktop video and keyboard/mouse over WebRTC | MSS capture and software video encoding, up to 30 fps. No hardware encoding, audio, virtual displays, secure desktop or unattended boot support yet. No latency guarantee. |
| Display selection and quality presets | Click Start stream again after changing presets or display. Mac permissions and actual hardware behavior require real-device testing. |
| Explicit clipboard text send/receive | Text only, user initiated. Clipboard is not continuously synchronized. |
| Persistent PTY sessions, manual coding tool launch | Host process must keep running. Provider permission prompts remain active. Terminal handles common ANSI colors and keyboard/IME input; it is not yet a complete replacement for a mature terminal emulator. |
| Files and folder transfer with SHA-256 verification | Retries resume partial files and skip identical completed files; directory contents can change while being transferred. Conflicting existing files are protected. Transfers are chunked and paced, with a configurable combined controller-side upload/download pacing limit under Transfers. This is application pacing rather than a guarantee on instantaneous wire traffic. |
| Live CPU, RAM, disk, processes; NVIDIA metrics when `nvidia-smi` is available | No process killing, historical telemetry database, or Apple GPU utilization. |
| Development port forwarding | TCP to the host's loopback interface, ports 1024–65535. A local ephemeral listener is opened on the controller; use 127.0.0.1 URLs. |
| Git worktree creation, handoff files, cross-device skill copy | Explicit setup and review. No automatic code synchronization, commits, pushes, or merges. |
| Cross-device agent task rooms, directed messages and follow-up tasks | Explicitly started within bounded turns/timeouts. Live provider sign-in and CLI compatibility require acceptance testing. |

## Personal priorities and v0.4 tools

**Collaboration → Improvement leaderboard** ranks the current work and shows both estimated Codex effort to implement and Codex usage during use. These are relative estimates, not guaranteed Plus allowances. [The same leaderboard](docs/IMPROVEMENT-LEADERBOARD.md) is included in the source.

- **Devices:** the local controller never needs self-pairing. Cards distinguish local, pending setup, and real paired hosts. **Device acceptance checks** records your own physical test evidence separately from automated checks.
- **Host & settings → Connection diagnostics:** read-only Tailscale state, peer route hints, and bounded TCP reachability checks. **Use local Tailscale IP** fills the bind address; starting/restarting the host remains explicit. TCP connect timing is not screen latency.
- **Workspace → Save project:** reuse a logical name on each paired device to map its separate clone path. **Branches & handoffs → Compare mapped clones** reads their branches, commits and dirty status. Mappings do not prove common repository history or synchronize code. Unmapped destinations require an explicit path in task creation.
- **Workspace → Detect ports:** list listening local services on the remote host and explicitly forward a recognized port. Protocol is not inferred; OS permissions may limit discovery. Manual port entry remains available.
- **Transfers:** choose a combined upload/download limit in KiB/s; zero retains uncapped, cooperative pacing. Applies to this controller's active connection, not all computers globally.
- **Skill sync → Check dependencies:** optionally place `requirements.json` beside a skill's `SKILL.md`, for example `{"commands": ["git", "python3"], "files": ["scripts/check.py"]}`. Paths are relative to that skill. Checks test presence only; no skill scripts, installs, sign-in or models are started. A missing manifest is “undeclared,” not proof of readiness.
- **Task creation:** explicit acceptance checks are included in agent prompts. Addressed history is compacted locally within its cap, with available branch/commit evidence. The full journal is retained. The cap does not truncate the current assignment or objective.

For a read-only host report from source:

```sh
.venv/bin/python scripts/check_host.py --project /path/to/clone --peer https://HOST-IP:9417
```

On Windows use `.\.venv\Scripts\python.exe scripts\check_host.py`. The tool reports CLI discovery/version failures (including Gemini), networking, listening ports and declared skill dependencies. It does not authenticate a provider or start model work.

## State and development

State lives under `~/Library/Application Support/Presidential Link` on macOS or `%LOCALAPPDATA%\Presidential Link` on Windows. `PRESIDENTIAL_LINK_STATE` overrides the location. Agent state contains its private TLS key, hashed controller credentials, and upload checkpoints. Keep the state directory private and do not commit or copy it as part of a project.

```sh
.venv/bin/python -m pip install -e '.[dev]'
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
.venv/bin/ruff check presidential_link tests scripts
```

The integration suite covers real TLS requests, denial of unauthenticated clients, pin mismatch, revocation, PTY reattachment, file-transfer resume and hashing, TCP previews, Git worktree isolation, skill conflict handling, all UI pages, and WebRTC video/input transport using a synthetic capture source. It does not prove physical Windows input injection, actual screen capture permissions, internet performance, or the target latency.

Build a local macOS application on the target architecture (ad hoc signed, not Developer ID signed or notarized):

```sh
.venv/bin/python -m pip install -e '.[packaging]'
.venv/bin/python scripts/build_macos.py
```

See [verification results](docs/VERIFICATION.md) and [the implementation roadmap](docs/ROADMAP.md) for the remaining product work.


## v0.5: network alternatives and remote fullscreen

Use **Network routes** to verify, compare and explicitly switch between Tailscale and ZeroTier addresses for the same paired host, preserving its certificate and credentials. The host supports repeatable `--also-listen` private interface addresses. The dedicated Desktop **Fullscreen** view fits the whole remote screen with reachable input/exit controls. See [setup and validation scope](docs/ZEROTIER-AND-FULLSCREEN.md). Physical ZeroTier performance requires both nodes joined and authorized; software tests do not prove it.
