with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", 'r', errors='replace') as f:
    lines = f.readlines()

# Check lines 1700-1850
print("=== Lines 1700-1850 ===")
for i in range(1700, min(1851, len(lines))):
    line = lines[i-1]
    lead = len(line) - len(line.lstrip()) if line else -1
    stripped = line.strip()
    print(f'Line {i}: lead={lead} {stripped[:80]}')