# Live MacBook → Mac mini acceptance

Performed against the physical paired Mac mini running Presidential Link 0.4.0. Existing projects were not modified.

| Check | Result | Evidence |
|---|---|---|
| authentication_monitoring | PASS | Pinned TLS and authenticated session; v0.4.0; CPU/RAM fields present: True |
| registered_team | PASS | Codex Planner, Codex Implementer, Codex Reviewer |
| terminal_execution | PASS | Unique command result received from real remote PTY |
| terminal_recovery | PASS | Same PTY and buffer survived controller disconnect; second command executed |
| file_roundtrip | PASS | 262,144-byte upload/download; both SHA-256 hashes matched |
| desktop_capture | PASS | Real remote frame decoded: 640×360; no keyboard/mouse input sent |
| live_agents | BLOCKED | Stopped at 240-second overall test deadline |
| temporary_cleanup | PASS | Only the unique test directory removed; test grants revoked; task journal retained |
| agent_message_exchange | PASS | Planner message, reviewer message and answered follow-up verified in persisted task journal. |
| task_completion | BLOCKED | Four contributions completed; fifth/final synthesis stopped at 240-second test deadline. No automatic retry. |

Screen Recording and Accessibility were reported enabled by the host. A real 640×360 desktop frame was decoded. Physical keyboard/mouse input was deliberately not sent. Windows and agent groups spanning multiple physical hosts were not tested.

The two actual Codex processes exchanged messages and a routed follow-up. Four contributions completed, approximately 48–57 seconds each. The test's four-minute overall deadline cancelled the fifth/final summary; therefore whole-task completion is not a pass. The test helper's future overall deadline now accommodates its six-turn, 120-second-per-turn configuration. No paid/model retry was started after this correction.

Completed-contribution CLI usage: 85,797 input tokens (29,568 cached input tokens reported separately), 191 output tokens. The interrupted final contribution is excluded. These counts do not establish a Plus usage percentage or dollar cost.

Seven control RPC samples: median 10.2 ms, maximum 149.5 ms. These are not input-to-display latency measurements.

The unique temporary test directory was removed, temporary task grants revoked, and the test shell closed. The task journal was retained for inspection. The host remains running and paired.
