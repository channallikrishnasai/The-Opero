#!/usr/bin/python
import sys

with open(r'C:\Users\prakul\Desktop\projects\The-Opero\main.py', 'r', errors='replace') as f:
    lines = f.readlines()

# Fix the run method indentation
# Line 1336 (index 1335): "async def run(self):..." needs lead=5
# Lines 1337-1338 need lead=8

# Fix line 1336 (index 1335) - the def statement
i = 1335
if i < len(lines):
    # Change lead from 0 to 5
    lines[i] = ' ' * 5 + lines[i].lstrip()
    print("Fixed line", i+1, ": lead=5")

# Change lines 1337-1338 (indices 1336, 1337) - body lines need lead=8
for i in [1336, 1337]:
    if i < len(lines):
        lines[i] = ' ' * 8 + lines[i].lstrip()
        print("Fixed line", i+1, ": lead=8")

with open(r'C:\Users\prakul\Desktop\projects\The-Opero\main.py', 'w', errors='replace') as f:
    f.writelines(lines)

print("\nFixed. Now verifying...")

# Verify the fix
print("\nVerification:")
for i in range(1335, 1342):
    if i < len(lines):
        line = lines[i-1]
        lead = len(line) - len(line.lstrip()) if line else -1
        stripped = line.strip()
        print("Line", i, ": lead=", lead, " ", stripped[:60])