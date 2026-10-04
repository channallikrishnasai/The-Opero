with open('main.py', 'r', errors='replace') as f:
    lines = f.readlines()

# Check from line 664 (class OperaLive start) to 2980
print("=== OperaLive class methods (selected) ===")
for i in range(664, 2982):
    line = lines[i-1]
    lead = len(line) - len(line.lstrip()) if line else -1
    stripped = line.strip()
    # Print methods and class-related lines
    if lead <= 8 and (stripped.startswith('def ') or stripped.startswith('class ') or stripped.startswith('#')):
        print(f'Line {i}: lead={lead} {stripped[:80]}')
    elif i in [664, 665, 666, 670, 671, 675, 680, 690, 700, 710, 720, 730, 740, 750, 760, 770, 780, 790, 800, 810, 820]:
        print(f'Line {i}: lead={lead} {stripped[:80]}')