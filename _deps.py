import ast
from pathlib import Path

src = Path("main.py").read_text(encoding="utf-8-sig")
lines = src.splitlines()
tree = ast.parse(src)

# Map: module-level name -> definition line
mod_def = {}
for n in tree.body:
    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        mod_def[n.name] = n.lineno
    elif isinstance(n, ast.Assign):
        for t in n.targets:
            if isinstance(t, ast.Name):
                mod_def[t.id] = n.lineno
    elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
        mod_def[n.target.id] = n.lineno
    elif isinstance(n, (ast.Import, ast.ImportFrom)):
        for a in n.names:
            mod_def[(a.asname or a.name).split(".")[0]] = n.lineno
    elif isinstance(n, ast.If):
        for sub in ast.walk(n):
            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                mod_def.setdefault(sub.name, sub.lineno)

BLOCK_A, BLOCK_B = 1337, 1598  # SpeechRequest / SpeechQueue / _speech_queue


def deftime_refs(node):
    """Names evaluated when `node` is executed (decorator/base/annotation/default)."""
    out = set()

    def ann(a):
        if a is None:
            return
        for x in ast.walk(a):
            if isinstance(x, ast.Name):
                out.add(x.id)

    for sub in ast.walk(node):
        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in sub.decorator_list:
                for x in ast.walk(d):
                    if isinstance(x, ast.Name):
                        out.add(x.id)
            ann(sub.returns)
            for a in sub.args.args + sub.args.kwonlyargs + sub.args.posonlyargs:
                ann(a.annotation)
            for d in sub.args.defaults + [x for x in sub.args.kw_defaults if x]:
                for x in ast.walk(d):
                    if isinstance(x, ast.Name):
                        out.add(x.id)
        elif isinstance(sub, ast.ClassDef):
            for b in sub.bases + sub.keywords:
                for x in ast.walk(b.value):
                    if isinstance(x, ast.Name):
                        out.add(x.id)
            for d in sub.decorator_list:
                for x in ast.walk(d):
                    if isinstance(x, ast.Name):
                        out.add(x.id)
        elif isinstance(sub, ast.AnnAssign):
            ann(sub.value) if False else None
            if sub.value:
                for x in ast.walk(sub.value):
                    if isinstance(x, ast.Name):
                        out.add(x.id)
        elif isinstance(sub, ast.Assign):
            for x in ast.walk(sub.value):
                if isinstance(x, ast.Name):
                    out.add(x.id)
    return out


# Nodes inside the module block
block_nodes = [n for n in tree.body if BLOCK_A <= n.lineno <= BLOCK_B]
print("Nodes in module block 1337-1598:")
for n in block_nodes:
    nm = getattr(n, "name", type(n).__name__)
    print("   %-20s %s-%s" % (nm, n.lineno, n.end_lineno))

refs = set()
for n in block_nodes:
    refs |= deftime_refs(n)

print()
print("Def-time names referenced by the module block:")
bad = []
for r in sorted(refs):
    if r in mod_def:
        line = mod_def[r]
        where = "INSIDE-CLASS(664-1335)" if 664 <= line <= 1335 else ("in-block" if BLOCK_A <= line <= BLOCK_B else "before-class" if line < 664 else "after")
        if 664 <= line <= 1335:
            bad.append(r)
        print("   %-28s defined line %-6s %s" % (r, line, where))
    else:
        # builtins / typing etc.
        print("   %-28s (not module-level; builtin/typing?) " % r)

print()
print("BLOCKERS (defined inside OperaLive class):", bad if bad else "NONE")

# Also: does anything BEFORE the block (lines 1..1336) def-time reference
# names defined ONLY inside the block?
print()
block_names = set()
for n in block_nodes:
    if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        block_names.add(n.name)
    elif isinstance(n, ast.Assign):
        for t in n.targets:
            if isinstance(t, ast.Name):
                block_names.add(t.id)
    elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
        block_names.add(n.target.id)

early_nodes = [n for n in tree.body if n.lineno <= 663]
early_refs = set()
for n in early_nodes:
    early_refs |= deftime_refs(n)
need = sorted(early_refs & block_names)
print("Module-level code BEFORE class def-time-referencing block names:", need if need else "NONE")
