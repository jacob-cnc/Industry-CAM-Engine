# Project Documentation

This directory holds the durable operational picture shared across developers,
agents, and machines.

| Document | Purpose |
|---|---|
| `CURRENT_STATE.md` | Authoritative summary of software and machine status |
| `ROADMAP.md` | Ordered project milestones and completion criteria |
| `WORKFLOW.md` | Team workflow, branches, verification, and handoffs |
| `DEPLOYMENT.md` | Lathe deployment, preservation, verification, and rollback |
| [`context/README.md`](context/README.md) | **Read before asserting a machine fact.** Verified facts with the command that proves each, the record of what has been got wrong, LinuxCNC man pages as installed here, and Mesa's card manuals |
| [`migration/README.md`](migration/README.md) | **Authoritative** plan for moving the lathe PC to Debian 13 / Python 3.13 / LinuxCNC 2.9.10 |
| `RISK_REGISTER.md` | Known technical and machine-safety risks |
| `decisions/README.md` | Durable architectural and operational decisions |
| `handoffs/ACTIVE.md` | Owner-requested work that the next agent must review |
| `handoffs/TEMPLATE.md` | Standard session handoff format |
| `prompts/` | Durable prompts for queued cross-machine or agent work |

Detailed design guidance remains in `.kiro/steering/`. Historical experiments,
commissioning logs, and checkpoints remain in `session-notes/`.
