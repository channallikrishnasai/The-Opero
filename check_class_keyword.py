with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", 'r', errors='replace') as f:
    lines = f.readlines()

print("=== All lines with 'class' between 1336 and 2980 ===")
for i in range(1336, 2981):
    line = lines[i-1]
    if 'class ' in line:
        stripped = line.strip()
        lead = len(line) - len(stripped) if line else -1
        print(f'Line {i}: lead={lead} {stripped[:80]}')