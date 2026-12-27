import py_compile
import os

root = r"c:\Users\Admin\Desktop\Python-Codes\Ai-Agents\AuSight-AI"
py_files = []
for dirpath, dirnames, filenames in os.walk(root):
    # Skip cache directories
    if ".mypy_cache" in dirpath or "__pycache__" in dirpath:
        continue
    for f in filenames:
        if f.endswith(".py"):
            py_files.append(os.path.join(dirpath, f))

print(f"Total Python files found: {len(py_files)}")

errors = 0
for f in py_files:
    try:
        py_compile.compile(f, doraise=True)
        print(f"OK: {os.path.relpath(f, root)}")
    except py_compile.PyCompileError as e:
        print(f"ERROR: {os.path.relpath(f, root)}: {e}")