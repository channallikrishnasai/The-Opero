#!/usr/bin/env python
import sys

with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", "r", errors="replace") as f:
    lines = f.readlines()

# Step 1: Remove the rogue run() method at lines 2979-3022 (approx)
remove_start = None
for i in range(len(lines)):
    if "async def run(" in lines[i]:
        remove_start = i
        break

if remove_start is None:
    print("ERROR: Could not find async def run( to remove", file=sys.stderr)
    sys.exit(1)
    
print(f"Found async def run at line {remove_start+1}")

# Find end of method body
remove_end = remove_start
for i in range(remove_start, min(remove_start+50, len(lines))):
    line = lines[i]
    stripped = line.strip()
    lead = len(line) - len(stripped) if line else -1
    if lead <= 4 and i > remove_start and stripped and not stripped.startswith('#'):
        remove_end = i - 1
        break

print(f"Removing lines {remove_start+1} to {remove_end+1} ({remove_end-remove_start+1} lines)")
del lines[remove_start:remove_end+1]
print(f"Deleted. New line count: {len(lines)}")

# Step 2: Insert run() inside OperaLive class body
# After line 1335 (index 1334), which is the "pass" ending OperaLive
target_insert_idx = 1334

# Check location
print(f"\nLine 1335 (index {target_insert_idx}): '{lines[target_insert_idx].strip()}'")

run_method = [
    "async def run(self):",
    "    self._loop = asyncio.get_event_loop()",
    "    self._reconnect_event = asyncio.Event()",
    "",
    "    # The bridge runs independently of the Live session, so an incoming",
    "    # call can still be shown while Gemini reconnects.",
    "    self._start_whatsapp_calls()",
    "",
    "    # Wire the shared core services to the interface",
    "    confirm_gate.bind(",
    "        show = self.ui.show_confirm,",
    "        hide = self.ui.hide_confirm,",
    "        log  = self.ui.write_log,",
    ")",
    "    set_trim_notifier(self.ui.write_log)",
    "",
    "    # Tell the device picker the exact rates the streams open at",
    "    audio_devices.configure(SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE)",
    "",
    "    # Enumerate audio devices off-thread",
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

print(f"Inserting run() method after line 1335")

current_idx = target_insert_idx
for line in run_method:
    lines.insert(current_idx + 1, line)
    current_idx += 1

print(f"New line count: {len(lines)}")

# Verify run is now between lines 664 and 1335 (OperaLive class region)
run_found = False
for i in range(664, 1335):
    if "async def run(" in lines[i]:
        print(f"SUCCESS: run() found at line {i+1} inside OperaLive class region")
        run_found = True
        break

if not run_found:
    # Check if it shifted past 1335
    for i in range(1335, len(lines)):
        if "async def run(" in lines[i]:
            print(f"run() found at line {i+1} (after the insertion point, checking...)")
            run_found = True
            break

if run_found:
    with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", "w", errors="replace") as f:
        f.writelines(lines)
    print("\nFix applied! File written.")
    print("\nVerification:")
    print("  python -c \"import ast; t=ast.parse(open('main.py').read()); [n.name for n in ast.walk(t) if n.name=='run and isinstance(n,ast.AsyncFunctionDef')]\"")
else:
    print("WARNING: Could not verify run() position")
    sys.exit(1)
PYEOF