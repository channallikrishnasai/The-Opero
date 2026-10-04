with open('main.py', 'r', errors='replace') as f:
    lines = f.readlines()

# Check lines 2973-2985
for i in range(2972, 2986):
    line = lines[i-1]
    lead = len(line) - len(line.lstrip()) if line else -1
    print(f'Line {i}: lead={lead} repr={repr(line[:60])}')