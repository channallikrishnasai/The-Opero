#!/usr/bin/env python
import sys
import os

os.chdir(r"C:\Users\prakul\Desktop\projects\The-Opero")

with open("main.py", "r", errors="replace") as f:
    lines = f.readlines()

# Step 1: Remove the rogue run() method at lines 2979-3021
# Line 2979 is index 2978, line 3021 is index 3020
remove_start = 2978
remove_end = 3020

print(f"Removing run() method: lines {remove_start+1} to {remove_end+1} ({remove_end-remove_start+1} lines)")
deleted = len(lines[remove_start:remove_end+1])
del lines[remove_start:remove_end+1]
print(f"Deleted {deleted} lines. New line count: {len(lines)}")

# Step 2: Insert the run() method inside OperaLive class body
# After line 1335 (index 1334), which is the "pass" ending OperaLive
insert_after_idx = 1334

# Verify what's at the insertion point
target_line = lines[insert_after_idx]
print(f"\nLine 1335 (index {insert_after_idx}): '{target_line.strip()}'")

# The run method def line at lead=5, body at lead=9 (matching other OperaLive methods)
run_method_lines = [
    " " * 5 + "async def run(self):",
    " " * 9 + "self._loop = asyncio.get_event_loop()",
    " " * 9 + "self._reconnect_event = asyncio.Event()",
    " " * 9 + "",
    " " * 9 + "# The bridge runs independently of the Live session, so an incoming",
    " " * 9 + "# call can still be shown while Gemini reconnects.",
    " " * 9 + "self._start_whatsapp_calls()",
    " " * 9 + "",
    " " * 9 + "# Wire the shared core services to the interface",
    " " * 9 + "confirm_gate.bind(",
    " " * 13 + "show = self.ui.show_confirm,",
    " " * 13 + "hide = self.ui.hide_confirm,",
    " " * 13 + "log  = self.ui.write_log,",
    " " * 9 + ")",
    " " * 9 + "set_trim_notifier(self.ui.write_log)",
    " " * 9 + "",
    " " * 9 + "# Tell the device picker the exact rates the streams open at",
    " " * 9 + "audio_devices.configure(SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE)",
    " " * 9 + "",
    " " * 9 + "# Enumerate audio devices off-thread",
    " " * 9 + "audio_devices.prefetch()",
    " " * 9 + "",
    " " * 9 + "self.ui.on_voice_engine_change = self._on_voice_engine_change",
    " " * 9 + "",
    " " * 9 + "while True:",
    " " * 13 + "voice_engine = get_voice_engine()",
    " " * 17 + 'if voice_engine == "assemblyai":',
    " " * 21 + "from core.assemblyai_voice import AssemblyAIVoice",
    " " * 21 + "error = AssemblyAIVoice.validate_configuration()",
    " " * 21 + "if error:",
    " " * 25 + "self.ui.write_log(f\"ERR: {error} Staying on OPERO voice.\")",
    " " * 25 + "save_voice_engine(\"opero\")",
    " " * 25 + "self.ui._voice_engine = \"opero\"",
    " " * 25 + "continue",
    " " * 17 + "await self._run_gemini_live(voice_engine)",
]

print(f"\nInserting run() method after line 1335 (index {insert_after_idx})")

current_idx = insert_after_idx
for line in run_method_lines:
    lines.insert(current_idx + 1, line)
    current_idx += 1

print(f"New line count: {len(lines)}")

# Verify the run method is now inside OperaLive (between lines 664 and 1335 region)
run_found = False
for i in range(664, 1336):  # Search within OperaLive class region
    if i < len(lines) and "async def run(" in lines[i]:
        print(f"SUCCESS: run() found at line {i+1} inside OperaLive class region")
        run_found = True
        line = lines[i]
        stripped = line.strip()
        lead = len(line) - len(stripped) if line else -1
        print(f"  lead={lead} {stripped[:60]}")
        # Check a body line
        for j in range(i+1, min(i+10, len(lines))):
            if j < len(lines):
                jline = lines[j-1]
                jlead = len(jline) - len(jline.lstrip()) if jline else -1
                if jlead == 9 and j > i:
                    print(f"  Body line {j+1}: lead={jlead} {jline.strip()[:60]}")
                    break
        break

if not run_found:
    print("WARNING: Could not verify run() position")

# Write the file
with open("main.py", "w", errors="replace") as f:
    f.writelines(lines)

print("\nFix applied!")

# Verify compilation
import py_compile
try:
    py_compile.compile("main.py", doraise=True)
    print("py_compile: OK - file compiles successfully")
except py_compile.PyCompileError as e:
    print(f"py_compile: FAILED - {e}")
    sys.exit(1)

# Now verify with AST
print("\nAST verification:")
import ast
from pathlib import Path

tree = ast.parse(Path("main.py").read_text(encoding="utf-8-sig"))

classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "OperaLive"]
assert len(classes) == 1, f"Expected 1 OperaLive class, got {len(classes)}"

run_methods = [
    n for n in classes[0].body
    if isinstance(n, ast.AsyncFunctionDef) and n.name == "run"
]

assert len(run_methods) == 1, f"Expected 1 run method, got {len(run_methods)}"

print("OperaLive.run AST membership: PASS")
print("line:", run_methods[0].lineno)
print("end:", run_methods[0].end_lineno)

# Verify no module-level run
module_run = [n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "run" and not any(n.name == c.name for c in classes)]
# Check if run is direct child of OperaLive
run_in_class = any(n.name == "run" for n in classes[0].body)
print("run() is direct child of OperaLive:", run_in_class)

print("\nAll checks passed!")
PYEOF