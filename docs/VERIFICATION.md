# Verification — November 17, 2026

## Results

- **67 tests passed** for v0.4 using a clean project-local Python 3.12 runtime on macOS 15.3.1 / Apple Silicon.
- Ruff checks passed for the application, tests and scripts. `pip check` reported no broken requirements.
- All seven native UI pages opened in Qt's offscreen platform; the dashboard, task-room panel and device-team panel were rendered and visually inspected. The screenshots are `docs/dashboard.png`, `docs/collaboration.png` and `docs/device-teams.png`. The leaderboard and host settings were also rendered for layout inspection (`docs/improvement-leaderboard.png`, `docs/host-settings.png`). The task-creation dialog was tested for explicit device, provider and access-mode selection.
- The Apple Silicon `.app` bundle built successfully with PyInstaller. Its agent command's help entry point worked.
- A separate packaged-agent smoke test uses disposable state and files: real TLS certificate pinning, one-use pairing, authenticated WebSocket connection, protocol v3, device-team registry, usage-control discovery, listening-port and skill-dependency endpoints, task-room API discovery, upload, download, and SHA-256 verification. It never starts model calls.
- The v0.4 packaged executable was also exercised as a detached managed host: startup, process-identity recovery, pinned-TLS pairing, version check and explicit stop passed with disposable state.
- The macOS application was launched with `open`. The native computer-use inspection service timed out twice, so no claim is made that its accessibility tree or physical desktop interaction was verified.

## Integration coverage

TLS identity persistence, anonymous denial, certificate mismatch, browser-origin denial, short-lived one-use pairing, rate limits, revocation, path traversal and escaping symlinks, upload ownership/checkpoints/no-clobber commit, download range resume, folder retry, real PTY recovery across disconnects, a real TCP preview tunnel, real host metrics, Git worktree isolation, handoff creation, and skill-sync preview/conflict/integrity behavior.

Collaboration integration tests run three separate TLS hosts and real child processes with deterministic provider fixtures. They verify routed agent-to-agent requests, parallel participant turns, continued coordination after the controller disconnects, scoped tokens denied access to general machine APIs, idempotent job submission, turn limits and explicit continuation, authentication failure reporting, rejection of unselected recipients, child-process cancellation, isolated worktree edits, room ownership, credential expiry and restart checkpoints. Adapter command tests check the documented headless invocation formats without bypass flags. Diagnostic content and scoped credentials are excluded from peer prompts. GUI-style PATH discovery found the installed Codex CLI and its version command succeeded; no paid or quota-consuming model calls were made.

The v0.3 tests additionally verify device teams and representatives, every group/individual routing pattern, representative notices, capability/evidence eligibility, bounded delegation cycles, per-agent/group controls, durable ordered inboxes, expiry tombstones, duplicate-message rejection, lost-ack job recovery, offline delivery without blocking healthy peers, restart recovery, atomic reply/delegation persistence, reviewed cross-host Git patch exchange (including Unicode paths, conflicts and idempotent apply), and destination-bound, fenced coordinator migration including a return to a prior host. These tests use local TLS hosts and controlled provider subprocesses, not live remote models.

The v0.4 tests verify one-versus-three contribution concurrency, usage observations without revealing frozen prompts, compact addressed history preserving the current assignment, case-insensitive logical clone mappings with distinct host paths, declarative skill dependency validation/path rejection without execution, authenticated diagnostics, shared transfer pacing, and a real disposable detached host surviving manager reload, duplicate-start rejection, TCP readiness and identity-checked stop. A legacy parallel-cancellation test now explicitly selects concurrency three instead of relying on the former default. No provider model calls are made by these tests.

The WebRTC test uses actual local UDP/DTLS/SRTP/SCTP transport with a synthetic image capture source and a fake physical-input injector. It binds loopback candidates explicitly to avoid this environment's VPN/interface routing. It verifies video encoding/decoding and input-data delivery, **not real screen capture, keyboard/mouse injection, physical-machine connectivity, or internet latency**.

## Not yet validated

The controller application is built on macOS. Physical multi-machine Windows GPU and Mac host pairings still need real-device acceptance testing; cross-device operation is not yet fully accepted across all environments. Screen/Accessibility permission prompts, Retina and multi-monitor geometry, actual physical input and IME behavior, elevated Windows applications, sleep/wake, sustained sessions, home/travel networking, bandwidth contention, battery use, and input-to-display latency remain device acceptance work.

Hardware video encoding, audio, auto-start service installation, and automatic Git synchronization are not implemented. Selected-agent task dispatch and discussion are implemented, but live multi-provider runs still require acceptance testing with installed and signed-in CLIs. The current release is a personal alpha, not a finished public remote-access product.

## Physical pairing progress

The MacBook's existing Tailscale profile was brought up while preserving its non-default route setting. The mini appeared online and SSH was reachable, but its Presidential Link port was closed. No SSH identity/trusted host record was available, and the user could not authenticate to the mini at this time. No credentials were requested in chat and no remote installation was attempted without access. A pending setup record was saved on the controller, not a trusted pairing. A v0.4 read-only recheck found Tailscale running on this controller and TCP connection refused at the mini’s saved port 9417. No remote install or successful pairing is claimed. See `docs/PAIRING.md`.

## Reproduce

```sh
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q
.venv/bin/ruff check presidential_link tests scripts
.venv/bin/python -m pip check
.venv/bin/python scripts/smoke_bundle.py 'dist/Presidential Link.app/Contents/MacOS/Presidential Link'
```

## v0.5 follow-up — November 18, 2026

69 automated tests passed, including fullscreen canvas reparent/restore, alternate-route certificate and device identity validation, and collision-safe host startup. The new packaged-agent check passed simultaneous IPv4/IPv6 listeners sharing identity/credentials, TLS pairing, authenticated services and verified file transfer. Ruff and bundle signature verification passed. ZeroTier installer signature/notarization passed; real ZeroTier membership/latency remains pending the user-created network and both devices being authorized. No additional provider-model runs were made for this update.
