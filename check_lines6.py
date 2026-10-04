with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", 'r', errors='replace') as f:
    lines = f.readlines()

# Check lines 664-800 (after OperaLive start)
print("=== Lines 664-800 (after OperaLive start) ===")
for i in range(664, min(801, len(lines))):
    line = lines[i-1]
    stripped = line.strip()
    print(f'Line {i}: {stripped[:80]}')