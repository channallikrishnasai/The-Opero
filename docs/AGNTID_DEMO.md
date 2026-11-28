# OPERO × AgntID: runtime security for a voice agent

OPERO is a voice-first desktop assistant. Its tools (messages, mail, files, the
web) are powerful, so each action has to be checked before it runs. This project
connects OPERO to an **AgntID runtime** and shows that a tool call is allowed or
denied by the runtime, based on the **task the agent is doing**, not on OPERO's
own rules.

## The demo in one table

The same tool call, under three task contexts, gives three decisions.
The results below come from a live run against the AgntID runtime
([`agntid_evidence.json`](agntid_evidence.json)).

| # | Task context | AgntID verdict | Outcome | Why |
|---|---|---|---|---|
| 1 | none | **deny** | denied | `TASK_CONTEXT_MISSING`: intent-protected calls need an open task |
| 2 | "Check the status of ticket LAB-TKT-100" | **allow** | success | the call matches the task |
| 3 | "Draft a birthday message for a friend" | **deny** | denied | `LOW_CONFIDENCE`: the runtime could not confidently tie the ticket call to this task |

Each run also records the audit event IDs, so every decision can be traced.

## Run it

Requirements: Python 3.11+, the AgntID runtime running locally (proxy on
`http://localhost:8082/mcp`), and `fastmcp` installed (it comes with OPERO's
requirements).

```
python tools/agntid_demo.py
```

Expected output:

```
1. no task context                 -> deny   denied   TASK_CONTEXT_MISSING
2. task for this ticket            -> allow  success  DECISION_CALL_allow
3. task for an unrelated prompt    -> deny   denied   DECISION_CALL_deny
evidence written to data/agntid_evidence.json
```

If the runtime is down, the script prints the error and exits with code 1.
Nothing is faked.

## How it works

1. OPERO opens an AgntID **task** with the user's prompt (`agntid_task_open`).
2. OPERO calls a tool and passes the task ID (`agntid_task_id`).
3. The runtime checks the call against the task's intent and returns `allow` or
   `deny`, with a reason code and an audit event ID.
4. A call with no task is refused (`TASK_CONTEXT_MISSING`).

OPERO's routed tools go through this path when `OPERO_AGNTID=1` is set.

## What this demonstrates

- **Enforcement:** a tool call outside the task's intent is blocked by the runtime.
- **Context sensitivity:** the same call is allowed or denied depending on the task.
- **Traceability:** every decision has an audit ID.

## Scope and limits (stated plainly)

- The runtime currently serves **one demo tool**, `demo_get_ticket`, with mock
  data. OPERO's assistant tools (weather, web search, Gmail, WhatsApp and others)
  are not yet registered with this runtime. Until they are, OPERO's routed calls
  return "unknown tool" and are not executed.
- The runtime is a local lab instance. No real customer data is used.

## Files

| File | Purpose |
|---|---|
| `tools/agntid_demo.py` | The reproducible demo |
| `docs/agntid_evidence.json` | Recorded run (verdicts and audit IDs) |
| `core/agent_gate.py` | OPERO's gate: routed tools and the local fallback |
| `core/routed_tools.py` | Which tools go through AgntID |
