with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", 'r', errors='replace') as f:
    lines = f.readlines()

# Check lines 1330-1345 (end of OperaLive)
print("=== Lines 1330-1345 (after OperaLive class end) ===")
for i in range(1330, min(1346, len(lines))):
    line = lines[i-1]
    lead = len(line) - len(line.lstrip()) if line else -1
    stripped = line.strip()
    print(f'Line {i}: lead={lead} {stripped[:80]}')

# Check lines 2977-2985 
print("\n=== Lines 2977-2985 ===")
for i in range(2977, min(2986, len(lines))):
    line = lines[i-1]
    lead = len(line) - len(line.lstrip()) if line else -1
    stripped = line.strip()
    print(f'Line {i}: lead={lead} {stripped[:80]}')