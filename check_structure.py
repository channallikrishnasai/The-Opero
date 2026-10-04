with open('main.py', 'r', errors='replace') as f:
    lines = f.readlines()

# Check lines 2960-2980 for class structure
for i in range(2958, 2982):
    line = lines[i-1]
    lead = len(line) - len(line.lstrip()) if line else -1
    stripped = line.strip()
    # Only print if it's a def, class, or has significant content
    if stripped and (stripped.startswith('def ') or stripped.startswith('class ') or stripped.startswith('#') or lead <= 8):
        print(f'Line {i}: lead={lead} {stripped[:80]}')