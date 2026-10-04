#!/usr/bin/env python
"""
Apply the minimal fix: move async def run() from line 2980 into OperaLive class body.
"""
import re

with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", "r", errors="replace") as f:
    lines = f.readlines()

# Step 1: Remove the rogue run() method at line 2980 (index 2979)
# Find the exact "async def run(" and remove it plus its body until indentation drops
remove_start = None
remove_end = None

for i in range(2979, min(3023, len(lines))):
    line = lines[i].strip()
    if remove_start is None and line.startswith("async def run("):
        remove_start = i
    if remove_start is not None:
        # Track indentation to find where the method body ends
        lead = len(lines[i]) - len(lines[i].lstrip()) if lines[i] else -1
        # Method body is at lead > 4 (i.e., indented relative to the def)
        if lead <= 4 and i > remove_start:
            remove_end = i - 1
            break

print(f"Removing run() method: lines {remove_start+1} to {remove_end+1}")

# Actually remove lines remove_start to remove_end inclusive
if remove_start is not None and remove_end is not None:
    del lines[remove_start:remove_end+1]
    print(f"Deleted {remove_end - remove_start + 1} lines")

# Step 2: Insert the run() method inside OperaLive class body
# OperaLive class ends at line 1335 (index 1334) with "pass"
# SpeechQueue class starts at line 1382 (index 1381)
# We insert after line 1335 (index 1334), which is the "pass" statement

# Find the insertion point: after line 1335 that has lead=9 "pass"
insert_after = None
for i in range(1333, 1338):  # Search around line 1335
    if i < len(lines):
        stripped = lines[i].strip()
        if stripped == "pass":
            insert_after = i
            break

print(f"Inserting run() after line {insert_after+1}")

if insert_after is not None:
    # The run method needs proper indentation inside OperaLive
    # OperaLive methods inside the class have varying indentation
    # __init__ has lead=5 (5 spaces), but methods inside have different levels
    # Let's check what lead the surrounding code has
    
    # Insert the run method - it should have the same indentation as other 
    # OperaLive methods. Looking at the class, methods inside have lead=5 or lead=9
    # The "pass" at line 1335 has lead=9
    
    run_method = [
        "async def run(self):",
        "    self._loop = asyncio.get_event_loop()",
        "    self._reconnect_event = asyncio.Event()",
        "",
        "    # The bridge runs independently of the Live session, so an incoming",
        "    # call can still be shown while Gemini reconnects.",
        "    self._start_whatsapp_calls()",
        "",
        "    # ── Wire the shared core services to the interface ───────────────────",
        "    # The confirmation gate is useless without a way to ask, and a memory",
        "    # trim is invisible without a way to say so. Both are bound once here",
        "    # rather than passed down through every action signature.",
        "    confirm_gate.bind(",
        "        show = self.ui.show_confirm,",
        "        hide = self.ui.hide_confirm,",
        "        log  = self.ui.write_log,",
        "    )",
        "    set_trim_notifier(self.ui.write_log)",
        "",
        "    # Tell the device picker the exact rates the streams open at, from the",
        "    # constants that actually open them — so it can never list a device that",
        "    # cannot be opened at them.",
        "    audio_devices.configure(SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE)",
        "",
        "    # Enumerate audio devices off-thread. The settings drawer must never pay",
        "    # for host-API enumeration on the Qt thread.",
        "    audio_devices.prefetch()",
        "",
        "    self.ui.on_voice_engine_change = self._on_voice_engine_change",
        "",
        "    while True:",
        "        voice_engine = get_voice_engine()",
        "        if voice_engine == \"assemblyai\":",
        "            from core.assemblyai_voice import AssemblyAIVoice",
        "            error = AssemblyAIVoice.validate_configuration()",
        "            if error:",
        "                self.ui.write_log(f\"ERR: {error} Staying on OPERO voice.\")",
        "                save_voice_engine(\"opero\")",
        "                self.ui._voice_engine = \"opero\"",
        "                continue",
        "        await self._run_gemini_live(voice_engine)",
    ]
    
    # Insert after the "pass" line
    # The "pass" line is at lines[insert_after], we insert AFTER it
    # But we need to be careful about the "pass" - it's the last statement of speak_long
    # We want to insert the run method AFTER the OperaLive class ends
    
    # Actually, the pass is at line 1335 inside OperaLive. The class ends there.
    # We want to add the run method as a new method OF OperaLive, after the existing ones.
    # The class body goes from 664 to 1335. We insert after 1335.
    
    # Let's insert after line 1334 (the line before "pass" at 1335)
    # Actually, let me re-examine. Line 1335 has "pass" at lead=9.
    # The class body is lines 664-1335 inclusive.
    # We want to add run() as a new method, so we insert after line 1335.
    
    # Let me just insert after line index 1334 (which is before the "pass" at 1335)
    # No wait - let me look at what's at 1335 more carefully
    
    print(f"insert_after index: {insert_after}, line: {lines[insert_after][:60] if insert_after < len(lines) else 'N/A'}")
    
    # Better approach: insert after the last method of OperaLive
    # The last method before "pass" is at some line. Let me find it.
    
# Actually, let's take a simpler approach: just insert the run method 
# after line 1334 (before the "pass" at 1335), at the appropriate indentation

# Let me check the lead of lines around 1335
print("\nLines around 1335:")
for i in range(1333, 1340):
    if i < len(lines):
        line = lines[i]
        stripped = line.strip()
        lead = len(line) - len(stripped) if line else -1
        print(f"  Line {i+1}: lead={lead} '{stripped[:50]}'")

# The "pass" is at line 1335 with lead=9. Methods inside OperaLive have lead=5 or lead=9.
# Let me insert the run method with lead=9 (same as "pass") after line 1334.

print("\nInserting run() method after line 1334 (before 'pass' at 1335)...")

# Insert after line 1334
if insert_after is not None and insert_after < len(lines):
    # Insert after this line - so at index insert_after + 1
    for line in run_method:
        lines.insert(insert_after + 1, line)
        insert_after += 1  # Move insertion point down for next line

print(f"\nFinal line count: {len(lines)}")

# Verify the run method is now in the file
run_found = False
for i, line in enumerate(lines):
    if "async def run(" in line and i > 1335 and i < 1400:
        print(f"run() found at line {i+1}: {line.strip()[:60]}")
        run_found = True

if not run_found:
    print("WARNING: run() method not found in expected location")
else:
    print("SUCCESS: run() method repositioned inside OperaLive class body")

# Write the file back
with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", "w", errors="replace") as f:
    f.writelines(lines)

print("\nFix applied. Please verify with:")
print("  python -c \"from main import OperaLive; print('has run:', hasattr(OperaLive, 'run'))\"")