import sys

PATH = "main.py"
raw = open(PATH, "rb").read()
lines = raw.split(b"\n")
if lines and lines[-1] == b"":
    lines.pop()
N = len(lines)
print("CRLF lines:", raw.count(b"\r\n"), "total:", N)
assert N == 3289, N


def L(n):  # 1-indexed exact line
    return lines[n - 1]


def s(n):
    return L(n).decode("utf-8", "replace").rstrip("\r\n")


def lead(n):
    t = s(n)
    return len(t) - len(t.lstrip(" "))


# ---- boundary assertions (source-aware) ----
assert s(662) == "" and s(663) == "", "expect 2 blanks before class"
assert s(664) == "class OperaLive:", s(664)
assert s(1300) == "" and s(1301).startswith("    async def speak_long(")
assert s(1335).strip() == "pass"
assert s(1336) == "", s(1336)
assert s(1337).startswith("# SpeechRequest holds")
assert s(1339).startswith("from collections import namedtuple")
assert s(1382) == "class SpeechQueue:", s(1382)
assert s(1598).startswith("_speech_queue: SpeechQueue")
assert s(1599) == "", s(1599)
assert s(1600).startswith("async def _ensure_speech_queue")
assert s(1608).strip() == "return _speech_queue"
assert s(1609) == "", s(1609)
assert s(1610).startswith("async def speak_long(")
assert s(1645).strip() == "await q.start()"
assert s(1646) == "", s(1646)
assert s(1647).startswith("    def _build_config")
assert s(2979) == "    async def run(self):", repr(s(2979))
assert s(3023).startswith("    async def _run_gemini_live(")
assert s(3253).strip() == "await asyncio.sleep(delay)"
assert s(3254) == ""
assert s(3255) == "def main():"

# lead-0 lines inside 1647..3253 must all be def heads (they become class methods)
top = []
for n in range(1647, 3254):
    t = s(n)
    if t.strip() and lead(n) == 0:
        top.append((n, t[:60]))
bad = [(n, t) for n, t in top if not (t.startswith("def ") or t.startswith("async def "))]
assert not bad, bad
print("lead-0 defs in 1647..3253:", len(top))
for n, t in top:
    print("   ", n, t)

# ---- assemble target layout ----
def shift4(idx_from, idx_to):  # 1-indexed inclusive range
    out = []
    for n in range(idx_from, idx_to + 1):
        ln = lines[n - 1]
        stripped = ln.strip()
        if stripped:
            ln = b"    " + ln
        out.append(ln)
    return out


BLANK = lines[661]  # exact blank-line bytes from file (line 662)
assert BLANK.strip() == b""

prefix = lines[0:661]          # 1..661   (ends: "    return True")
blockA = lines[1336:1598]      # 1337..1598
klass = lines[663:1300]        # 664..1300 (class header .. blank after speak_error)
blockB_head = shift4(1600, 1645)   # 1600..1645 +4 (non-blank only)
blockB_tail = lines[1645:3253]     # 1646..3253 unchanged
tail = lines[3253:]                # 3254..end

new = (
    prefix
    + [BLANK, BLANK]
    + blockA
    + [BLANK, BLANK]
    + klass
    + blockB_head
    + blockB_tail
    + tail
)
print("old:", N, "new:", len(new))
assert len(new) == 3254, len(new)

open(PATH, "wb").write(b"\n".join(new) + (b"\n" if raw.endswith(b"\n") else b""))
print("written OK")
