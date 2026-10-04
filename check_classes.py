with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", 'r', errors='replace') as f:
    lines = f.readlines()

# Search for ALL class definitions between line 1336 and 2980
print("=== ALL class definitions between 1336 and 2980 ===")
for i in range(1336, 2981):
    line = lines[i-1]
    stripped = line.strip()
    lead = len(line) - len(stripped) if line else -1
    if stripped.startswith('class ') or (lead == 0 and 'class' in stripped):
        print(f'Line {i}: lead={lead} {stripped[:80]}')
    # Also check for indented class (unlikely but check)
    if lead > 0 and stripped.startswith('class '):
        print(f'Line {i} (indented class): lead={lead} {stripped[:80]}')

# Also check what's directly around line 2980 - what class has lead=5 methods?
print("\n=== Looking for any enclosing class for the run method ===")
# Check lines 2900-3000 for class definitions with various indentation
for i in range(2900, 3001):
    line = lines[i-1]
    stripped = line.strip()
    lead = len(line) - len(stripped) if line else -1
    if stripped.startswith('class ') and lead <= 8:
        print(f'Class at line {i}: lead={lead} {stripped[:80]}')