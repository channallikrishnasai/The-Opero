import ast
from pathlib import Path

source = Path(r"C:\Users\prakul\Desktop\projects\The-Opero\main.py").read_text(encoding="utf-8-sig")
tree = ast.parse(source)

# Print all ClassDef and FunctionDef/AsyncFunctionDef with line numbers
print("=== All classes, functions, async functions ===")
for node in ast.walk(tree):
    if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        end = getattr(node, "end_lineno", None)
        print(f"  {type(node).__name__}: {node.name} line={node.lineno} end={end}")

# Specifically walk OperaLive class body and print its direct methods
print("\n=== OperaLive class direct methods ===")
for node in tree.body:
    if isinstance(node, ast.ClassDef) and node.name == "OperaLive":
        print("OperaLive methods:")
        for child in node.body:
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                print(f"  {child.name} line={child.lineno} end={getattr(child, 'end_lineno', None)}")