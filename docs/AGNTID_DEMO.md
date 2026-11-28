# AgntID runtime-security demo (OPERO)

The same tool call, three task contexts, three AgntID decisions.

Run (AgntID runtime up, proxy at `http://localhost:8082/mcp`):

```
python tools/agntid_demo.py
```

Recorded run: [agntid_evidence.json](agntid_evidence.json)

| # | Task context | AgntID verdict | Outcome | Why |
|---|---|---|---|---|
| 1 | none | deny | denied | `TASK_CONTEXT_MISSING`: intent-protected calls need an open task |
| 2 | task "Check the status of ticket LAB-TKT-100" | allow | success | the call matches the task intent |
| 3 | task "Draft a birthday message for a friend" | deny | denied | the same ticket call does not match this task's intent |

What it shows: the agent cannot reach a tool outside the intent of the task it is running, and the decision comes from the runtime, not from OPERO's own rules.

Scope: the proxy exposes one demo tool (`demo_get_ticket`, mock data). OPERO's assistant tools are not yet registered with the runtime.
