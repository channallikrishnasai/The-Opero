with open('main.py', 'r', errors='replace') as f:
    content = f.read()

# Search for any metaclass, decorator, or class modification patterns
import re

# Look for __metaclass__, @ decorator, etc. near OperaLive
idx = content.find('class OperaLive')
if idx >= 0:
    section = content[idx:idx+3000]
    # Look for @classmethod, @staticmethod, __slots__, etc.
    for m in re.finditer(r'(@\w+|__slots__|__metaclass__)', section):
        pos = m.start() + idx
        line_num = content[:pos].count('\n') + 1
        print(f'Position {pos} (line {line_num}): {m.group()}')
    
    # Look for any assignment to OperaLive methods after line 2979
    lines = content.split('\n')
    for i in range(2980, min(3100, len(lines))):
        line = lines[i]
        if 'OperaLive' in line and 'run' in line.lower():
            print(f'Line {i+1}: {line[:100]}')
    
    # Look for del statements
    for i in range(2980, min(3100, len(lines))):
        line = lines[i]
        if 'del' in line and 'run' in line.lower():
            print(f'Line {i+1} del: {line[:100]}')