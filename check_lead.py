with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", 'r', errors='replace') as f:
    lines = f.readlines()

# Print lines 2976-2985 very carefully with lead levels
print("=== Detailed lead analysis for lines 2976-2985 ===")
for i in range(2976, 2986):
    line = lines[i-1]
    # Count leading spaces/tabs
    stripped = line.lstrip(' \t')
    lead = len(line) - len(stripped)
    is_empty = stripped == ''
    print(f'Line {i}: lead={lead} empty={is_empty} stripped={stripped[:60]}')