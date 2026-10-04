with open('main.py', 'r', errors='replace') as f:
    content = f.read()

import re

# Find ALL occurrences of 'def run(' or 'async def run(' in the entire file
print("=== All 'def run(' / 'async def run(' in entire file ===")
for m in re.finditer(r'(?:async\s+)?def\s+run\(', content):
    pos = m.start()
    line_num = content[:pos].count('\n') + 1
    print(f'Line {line_num}: {m.group()}')
    # Get surrounding context
    line_start = content.rfind('\n', 0, pos) + 1
    line_end = content.find('\n', pos)
    if line_end == -1:
        line_end = len(content)
    print(f'  Full line: {content[line_start:line_end]}')