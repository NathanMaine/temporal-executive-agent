# Temporal Executive Agent: SPEC

This agent maintains a persistent plan state and updates it as constraints change.

[PARTIAL] The sentence above is the goal, not current behavior. `tea plan` orders one task file
and writes `state.json` and `plan.md`. Nothing reads that state back, and nothing updates a plan.
See [README.md](README.md) for what works and [PLAN.md](PLAN.md) for the phases.
