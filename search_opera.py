import re

with open('main.py', 'r', errors='replace') as f:
    content = f.read()

# Search for ALL references to OperaLive
print("=== All OperaLive references ===")
for m in re.finditer(r'OperaLive', content):
    pos = m.start()
    # Get context
    start = max(0, pos-30)
    end = min(len(content), pos+30)
    context = content[start:end]
    # Find line number
    line_num = content[:pos].count('\n') + 1
    print(f'Position {pos} (line {line_num}): ...{context}...')
    print('---')