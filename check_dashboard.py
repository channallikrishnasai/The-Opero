with open('main.py', 'r', errors='replace') as f:
    lines = f.readlines()

# Find _process_dashboard_commands method
print("=== _process_dashboard_commands method ===")
for i in range(2946, 2980):
    line = lines[i-1]
    lead = len(line) - len(line.lstrip()) if line else -1
    stripped = line.strip()
    print(f'Line {i}: lead={lead} {stripped[:80]}')