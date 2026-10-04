with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", 'r', errors='replace') as f:
    lines = f.readlines()

# Check lines 1336-1400 (between OperaLive end and next class)
print("=== Lines 1336-1400 (between OperaLive end and next class) ===")
for i in range(1336, min(1401, len(lines))):
    line = lines[i-1]
    lead = len(line) - len(line.lstrip()) if line else -1
    stripped = line.strip()
    print(f'Line {i}: lead={lead} {stripped[:80]}')