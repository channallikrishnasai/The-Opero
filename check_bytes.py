with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", 'rb') as f:
    content = f.read()
    
# Find 'class OperaLive' 
idx = content.find(b'class OperaLive')
print(f"class OperaLive at byte position: {idx}")

# Find 'async def run' 
idx2 = content.find(b'async def run')
print(f"async def run at byte position: {idx2}")

# Get the bytes around class OperaLive start
print(f"\nBytes around class OperaLive start ({idx}-{idx+100}):")
print(content[idx:idx+100])

# Get the bytes around async def run
print(f"\nBytes around async def run ({idx2}-{idx2+100}):")
print(content[idx2:idx2+100])

# Find line numbers
import re
line_start = content.rfind(b'\n', 0, idx) + 1
line_end = content.find(b'\n', idx)
print(f"\nClass OperaLive starts at line: {content[:idx].count(b'\n') + 1}")

line_start2 = content.rfind(b'\n', 0, idx2) + 1
line_end2 = content.find(b'\n', idx2)
print(f"async def run starts at line: {content[:idx2].count(b'\n') + 1}")