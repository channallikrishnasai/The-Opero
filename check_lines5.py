with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", 'r', errors='replace') as f:
    lines = f.readlines()

# Check lines 2940-3050 to find what's around line 2980
print("=== Lines 2940-3050 ===")
for i in range(2940, min(3051, len(lines))):
    line = lines[i-1]
    lead = len(line) - len(line.lstrip()) if line else -1
    stripped = line.strip()
    print(f'Line {i}: lead={lead} {stripped[:80]}')