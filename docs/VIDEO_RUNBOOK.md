# Hackathon video runbook: OPERO × AgntID

Deadline: **3 PM IST, 28 Nov 2026.** Keep the video under **3 minutes**. Reviewers watch only the first 3 minutes, so the strongest part comes first.

## Before you record (5 minutes)

1. Start the AgntID runtime. It should be running, with the proxy on `http://localhost:8082/mcp`.
2. Open a terminal in the project folder: `opero`.
3. Check that the runtime answers:
   ```
   python tools/agntid_demo.py
   ```
   You should see three lines: `deny`, `allow`, `deny`. If it fails, do not record. Ask for help first.
4. Close anything private on screen: tokens, email, WhatsApp, API key screens, bank tabs.
5. Set the terminal font large (about 18 pt), so the verdict lines are readable on a phone.
6. Set the screen to 1920×1080 and record with OBS, Windows Game Bar (Win+G), or the Windows screen recorder (Win+Alt+R).

## Shot list (open these, in this order)

| # | What to open | What to show | Time |
|---|---|---|---|
| 1 | The terminal, in `opero` | Run the demo command. Let the three verdict lines show. | 0:20–1:20 |
| 2 | `docs/agntid_evidence.json` in VS Code or Notepad | Scroll to `verdict`, `final_outcome` and `audit_event` for rows 1 and 2. | 1:20–2:00 |
| 3 | `docs/AGNTID_DEMO.md` on GitHub (https://github.com/channallikrishnasai/The-Opero/blob/main/docs/AGNTID_DEMO.md) | The three-verdict table, then the "Scope and limits" section. | 2:00–2:40 |
| 4 | The AgntID runtime dashboard (optional) | Runtime shows as registered. Do not show tokens or keys. | 2:40–2:55 |

## The command to run (shot 1)

```
python tools/agntid_demo.py
```

## Script (about 2 min 45 s spoken)

Speak slowly. Pause after each verdict so the viewer can read it.

**0:00 – Hook** (about 20 s)
> "OPERO is a voice assistant. It can send messages, read mail and use the web. The risk is that a tool call runs without anyone checking whether it fits the task. I connected OPERO to AgntID, a runtime that makes that check."

**0:20 – The demo** (about 60 s)
> "I'm running the same ticket-status call three times. Here are the three results."
> *(Show the three lines.)*
> "With no task, AgntID denies the call. The call has no task context."
> "With a task for this ticket, AgntID allows it."
> "With a task for a birthday message, AgntID denies the same call. It doesn't fit that task."

**1:20 – The evidence** (about 40 s)
> "Each decision is made by the runtime, not by OPERO's own rules. Each one has an audit event ID, so you can trace it back. Here are the IDs for the deny and the allow."
> *(Show the JSON.)*

**2:00 – Limits and what I learned** (about 40 s)
> "I want to be clear about the scope. The runtime currently serves one demo tool with mock data. OPERO's real tools, like Gmail and WhatsApp, are not registered with it yet, so I'm not claiming they're protected today."
> "What this does show is that the decision depends on the task's intent, not only on which tool is called."

**2:40 – Close** (about 15 s)
> "The code, runbook and evidence are on GitHub. Thank you."

## Do and do not

- **Do** say the limit out loud. Judges reward honesty about scope.
- **Do** keep the three verdicts on screen for at least 5 seconds each.
- **Do not** claim that OPERO's assistant tools are protected by AgntID today.
- **Do not** show tokens, keys, email, WhatsApp, or any personal data.
- **Do not** go over 3 minutes. Cut the runtime dashboard shot if you're running long.

## After recording

1. Upload the video to YouTube (unlisted) or Google Drive (anyone with the link can view).
2. Fill in the Google Form: https://docs.google.com/forms/d/e/1FAIpQLScKFrIeHf56iyybDLAzGpvITOEdV0piJar22AAPlxUlrf0PDg/viewform
   - Project link: https://github.com/channallikrishnasai/The-Opero
   - Demo docs: https://github.com/channallikrishnasai/The-Opero/blob/main/docs/AGNTID_DEMO.md
   - Video link: (your upload)
3. Submit before 3 PM IST.
