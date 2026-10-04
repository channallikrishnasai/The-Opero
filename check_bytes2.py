with open(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py", 'rb') as f:
    content = f.read()
    
# Find where OperaLive class ends
# Look for the end of class - find next 'class ' at position 0 or the end of the class body
idx = content.find(b'class OperaLive')

# Find all method definitions after OperaLive start
# Let's look for the class boundary by finding where indentation drops to 0 after the class starts
print(f"class OperaLive at position {idx}")

# Let's find 'async def run' context
idx2 = content.find(b'async def run')
print(f"async def run at position {idx2}")

# Check what's between byte 30349+100 and byte 146187-100
print(f"\nBytes between class start+100 and run-100:")
segment = content[30349+100:146187-100]
# Print in chunks
for i in range(0, min(len(segment), 2000), 100):
    chunk = segment[i:i+100]
    # Convert to string, replacing unreadable bytes
    try:
        s = chunk.decode('utf-8', errors='replace')
    except:
        s = chunk.decode('latin-1', errors='replace')
    # Show first 20 chars of each chunk
    print(f"  pos {i}: {s[:60]}")