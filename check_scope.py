with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", 'r', errors='replace') as f:
    lines = f.readlines()

# Check what's at the module level around line 2980
# Specifically, check if there's a class definition between OperaLive end (1335) and run (2980)

print("=== Looking for class definitions between 1335 and 2980 ===")
for i in range(1336, 2980):
    line = lines[i-1]
    stripped = line.strip()
    lead = len(line) - len(stripped) if line else -1
    # Check for class def at lead 0
    if lead == 0 and stripped.startswith('class '):
        print(f'Class at line {i}: {stripped[:60]}')
    # Also check for any lead=0 meaningful lines
    if lead == 0 and stripped and not stripped.startswith('#'):
        # Only print if it looks like a class or important construct
        if stripped.startswith('class ') or stripped.startswith('def ') or stripped.startswith('async def') or stripped.startswith('import ') or stripped.startswith('from '):
            print(f'Line {i} (lead=0): {stripped[:60]}')

print("\n=== The run method and surrounding context ===")
for i in range(2975, 3025):
    line = lines[i-1]
    stripped = line.strip()
    lead = len(line) - len(stripped) if line else -1
    print(f'Line {i}: lead={lead} {stripped[:80]}')