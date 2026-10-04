with open('main.py', 'r', errors='replace') as f:
    content = f.read()

import re

# Find ALL occurrences of 'run' as a method definition in the OperaLive class section
idx = content.find('class OperaLive')
if idx >= 0:
    section = content[idx:idx+3000]
    
    # Find all 'def run' or 'async def run' 
    print("=== All 'def run' / 'async def run' in OperaLive section ===")
    for m in re.finditer(r'(?:async\s+ )?def\s+run\(', section):
        pos = m.start()
        line_num = section[:pos].count('\n') + 1  # approximate
        # Get the actual line number
        actual_line_num = content[:idx+pos].count('\n') + 1
        print(f'Position {pos} (line {actual_line_num}): {m.group()}')
        # Get context
        start = max(0, pos-20)
        end = min(len(section), pos+50)
        print(f'  Context: ...{section[start:end]}...')