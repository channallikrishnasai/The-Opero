from pathlib import Path

lines = Path("main.py").read_text(encoding="utf-8-sig").splitlines(keepends=True)
n = len(lines)
print("total lines:", n)


def lead(i):  # 1-based
    l = lines[i - 1].rstrip("\n").rstrip("\r")
    if not l.strip():
        return None
    return len(l) - len(l.lstrip())


def show(i, tag=""):
    print("  %5d lead=%-4s %r %s" % (i, lead(i), lines[i - 1][:70], tag))


print("\n--- boundary probes ---")
for i in (660, 661, 662, 663, 664, 665):
    show(i)
print("  ...")
for i in (1297, 1298, 1299, 1300, 1301, 1302):
    show(i)
print("  ...")
for i in (1334, 1335, 1336, 1337, 1338):
    show(i)
print("  ...")
for i in (1596, 1597, 1598, 1599, 1600, 1601):
    show(i)
print("  ...")
for i in (1643, 1644, 1645, 1646, 1647, 1648):
    show(i)
print("  ...")
for i in (3251, 3252, 3253, 3254, 3255, 3256):
    show(i)

print("\n--- lead profile of 1600..1646 (must all become +4) ---")
odd = []
for i in range(1600, 1647):
    lv = lead(i)
    if lv is None:
        print("  %5d BLANK" % i)
    else:
        print("  %5d lead=%d" % (i, lv))
        if lv not in (0, 4, 8, 12, 16):
            odd.append((i, lv))
print("  odd leads:", odd or "NONE")

print("\n--- nested-def heads 1647..3253 (expect lead=4) ---")
import re
bad = []
for i in range(1647, 3254):
    l = lines[i - 1].rstrip("\n")
    if re.match(r"^\s*(async def|def|class) ", l):
        lv = lead(i)
        if lv != 4:
            bad.append((i, lv, l.strip()[:50]))
print("  non-lead-4 heads:", bad or "NONE (all lead=4)")

print("\n--- count defs at lead=4 in 1647..3253 ---")
c = sum(1 for i in range(1647, 3254) if re.match(r"^\s*(async def|def) ", lines[i - 1]))
print("  ", c)
