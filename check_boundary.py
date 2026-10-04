with open('main.py', 'r', errors='replace') as f:
    lines = f.readlines()

# Check lines 2979-2990 very carefully
print("=== Lines 2979-2990 ===")
for i in range(2979, 2992):
    line = lines[i-1]
    lead = len(line) - len(line.lstrip()) if line else -1
    stripped = line.strip()
    print(f'Line {i}: lead={lead} stripped={stripped[:60]}')
    
# Now check: is there a 'class ' or 'def ' that could close the OperaLive class before line 2979?
print("\n=== Looking for class/def before line 2979 ===")
for i in range(664, 2979):
    line = lines[i-1]
    stripped = line.strip()
    lead = len(line) - len(line.lstrip()) if line else -1
    # Check for top-level def or class (lead <= 0 or lead == 4 with specific patterns)
    if lead == 0 and stripped.startswith('class '):
        print(f'Class at line {i}: {stripped[:50]}')
    if lead == 0 and stripped.startswith('def '):
        print(f'Def at line {i}: {stripped[:50]}')