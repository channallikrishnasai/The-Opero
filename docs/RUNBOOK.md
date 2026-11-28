# Final runbook: OPERO × AgntID demo

Project: https://github.com/channallikrishnasai/The-Opero
Demo docs: https://github.com/channallikrishnasai/The-Opero/blob/main/docs/AGNTID_DEMO.md
Evidence: https://github.com/channallikrishnasai/The-Opero/blob/main/docs/agntid_evidence.json

Target video length: under 3 minutes. Reviewers watch only the first 3 minutes, so the strongest part goes first.

## 1. Before recording (5 minutes)

1. Start the AgntID runtime. Its proxy must answer on `http://localhost:8082/mcp`.
2. Open a terminal in the `opero` project folder.
3. Run the demo once to confirm it works:
   ```
   python tools/agntid_demo.py
   ```
   You should see three lines: `deny`, `allow`, `deny`. If it fails, do not record; fix the runtime first.
4. Close anything private: tokens, API key screens, email, WhatsApp, bank tabs.
5. Set the terminal font to about 18 pt so the verdicts are readable on a phone.
6. Record at 1920×1080 with OBS, Win+G (Game Bar) or Win+Alt+R.

## 2. Shot list

| # | Open | Show | Time |
|---|---|---|---|
| 1 | Terminal in `opero` | Run `python tools/agntid_demo.py`. Hold the three verdict lines for 5 s each. | 0:20–1:20 |
| 2 | `docs/agntid_evidence.json` | Point at `verdict`, `final_outcome`, `audit_event` for rows 1 and 2. | 1:20–2:00 |
| 3 | `docs/AGNTID_DEMO.md` on GitHub | The three-verdict table, then "Scope and limits". | 2:00–2:40 |
| 4 | AgntID Tools page (optional) | The `demo` surface, showing the approved actions. Do not show tokens or keys. | 2:40–2:55 |

## 3. Expected results (what the runtime returns)

| # | Task context | Verdict | Outcome | Reason code |
|---|---|---|---|---|
| 1 | none | deny | denied | `TASK_CONTEXT_MISSING` |
| 2 | "Check the status of ticket LAB-TKT-100" | allow | success | `DECISION_CALL_allow` |
| 3 | "Draft a birthday message for a friend" | deny | denied | `LOW_CONFIDENCE` |

If a live run gives different codes, say what you see. Do not edit the evidence file.

## 4. Script (about 2 min 45 s spoken)

Speak slowly. Pause after each verdict.

**0:00 – Hook** (about 20 s)
> "OPERO is a voice assistant. It can send messages, read mail and use the web. The risk is a tool call running without anyone checking whether it fits the task. I connected OPERO to AgntID, a runtime that checks that at run time."

**0:20 – The demo** (about 60 s)
> "I'm running the same ticket-status call three times. Here are the results."
> *(Show the three lines.)*
> "With no task, AgntID denies the call. The call has no task context."
> "With a task for this ticket, AgntID allows it."
> "With an unrelated birthday task, AgntID denies the same call. It can't tie the call to that task, so it refuses."

**1:20 – The evidence** (about 40 s)
> "Each decision comes from the runtime, not from OPERO's own rules. Each one has an audit event ID you can trace. Here are the IDs for the deny and the allow."
> *(Show the JSON.)*

**2:00 – Scope and what I learned** (about 40 s)
> "Be clear about the scope. The runtime currently serves one demo tool with mock data. OPERO's own tools, like Gmail and WhatsApp, are not registered with it yet, so I'm not claiming they're protected today."
> "What this does show is that the decision depends on the task's intent, not only on the tool called."

**2:40 – Close** (about 15 s)
> "The code, runbook and evidence are on GitHub. Thank you."

## 5. Do and do not

- **Do** state the scope limit out loud. Judges reward honesty.
- **Do** keep each verdict on screen for at least 5 seconds.
- **Do not** claim OPERO's assistant tools are protected by AgntID today.
- **Do not** show tokens, keys, email, WhatsApp or other personal data.
- **Do not** go over 3 minutes. Cut shot 4 first if you're running long.

## 6. Submit

1. Upload the video to YouTube (unlisted) or Google Drive (anyone with the link can view).
2. Fill in the Google Form: https://docs.google.com/forms/d/e/1FAIpQLScKFrIeHf56iyybDLAzGpvITOEdV0piJar22AAPlxUlrf0PDg/viewform
   - Project link: https://github.com/channallikrishnasai/The-Opero
   - Demo docs: https://github.com/channallikrishnasai/The-Opero/blob/main/docs/AGNTID_DEMO.md
   - Video link: your upload
3. Submit. The event deadline is 3 PM IST on 28 Nov 2026. If that has passed, check with the organisers in Slack before submitting.

## 7. Notes on the runtime state

- Five `demo` actions were approved on the AgntID console for this demo (`send_notification`, `add_numbers`, `schedule_job`, `create_ticket`, `delete_ticket`). Their data is mock. You can revert any of them from the Tools page.
- The protection profile showed "Update pending" after approval. If the verdicts differ from section 3, check that first.
