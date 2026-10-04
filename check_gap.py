with open('main.py', 'r', errors='replace') as f:
    lines = f.readlines()

# Check lines 2962-2976
for i in range(2961, 2977):
    line = lines[i-1]
    lead = len(line) - len(line.lstrip()) if line else -1
    stripped = line.strip()
    print(f'Line {i}: lead={lead} {stripped[:80]}')