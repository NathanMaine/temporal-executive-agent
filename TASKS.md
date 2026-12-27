# TASKS

Original backlog, with status at commit `cab0c7e`. The current queue is in
[HANDOFF_STATE.md](HANDOFF_STATE.md).

- Define Task and PlanState models: [PARTIAL] validated dicts in `src/tea/loader.py`, no types.
- Implement planning prompt: [NOT BUILT] the planner is deterministic and calls no model.
- Add replan logic: [NOT BUILT]
- Persist history: [NOT BUILT] each run overwrites `state.json`.
