## Summary

Describe the focused change and why it is needed.

## Change Classification

- [ ] Software-only
- [ ] Motion-affecting
- [ ] Machine-control

## Verification

- [ ] Focused automated tests
- [ ] Full automated test suite
- [ ] Architecture checks
- [ ] NX/ground-truth comparison
- [ ] G-code round-trip or visualization review
- [ ] Offline LinuxCNC/mock verification
- [ ] Physical-machine verification
- [ ] Unavailable checks are explained below

Verification details:

## Team Protocol (r2)

- Issue: #
- Author: kiro / codex / claude
- [ ] `lathe-twin` CI green (the evidence of record for software-verified)
- [ ] Reviewed by a different agent: `Reviewed: <agent> @ <commit>` (for a Kiro PR, an independent `Reviewed: kiro-review @ <commit>` counts)
- [ ] Kiro build: on its own `kiro/*` branch, labelled `kiro-build`; the Gate and the owner integrate it
- [ ] Motion-affecting or machine-control: machine checklist for the Gate below

Machine checklist for the Gate (steps, expected result, abort condition):

## Safety Impact

Explain possible effects on motion, machine state, deployment, or operator
decisions. Write `None` only when clearly true.

## Deployment and Rollback

State deployment steps, machine-state files requiring preservation, and the
rollback commit or package.

## Documentation and Handoff

- [ ] `docs/CURRENT_STATE.md` updated if project or machine status changed
- [ ] `docs/RISK_REGISTER.md` updated if risks changed
- [ ] Session note or handoff added when needed
- [ ] Change is clearly labeled software-verified or machine-verified
