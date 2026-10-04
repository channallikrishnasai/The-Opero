with open('main.py', 'r', errors='replace') as f:
    content = f.read()

import re

# Check the class OperaLive definition boundaries
idx = content.find('class OperaLive')
print(f"class OperaLive starts at position {idx}")

# Find the end of the OperaLive class - look for the next class or top-level def at 0 indentation
# that's not inside OperaLive
remaining = content[idx+1:]
# Find next 'class ' at position 0 (no indentation)
next_class = remaining.find('\nclass ')
if next_class >= 0:
    # Find the actual position in the full content
    actual_pos = idx + 1 + next_class
    # But we need to check if it's really at the top level
    line_start = remaining.find('\n') + 1
    line_content = remaining[:next_class]
    lead = len(line_content) - len(line_content.lstrip())
    print(f"Next 'class ' at position {next_class} in subsection, actual line {actual_pos}, lead={lead}")
    print(f"Line content: {line_content[:50]}")
else:
    print("No next 'class ' found in section")

# Let's also check: are there any methods defined at 0 indentation after line 664?
lines = content.split('\n')
for i in range(665, min(700, len(lines))):
    line = lines[i-1]
    lead = len(line) - len(line.lstrip()) if line else -1
    stripped = line.strip()
    if lead == 0 and stripped.startswith('def '):
        print(f"Top-level def at line {i}: {stripped[:50]}")
    if lead == 0 and stripped.startswith('class '):
        print(f"Top-level class at line {i}: {stripped[:50]}")