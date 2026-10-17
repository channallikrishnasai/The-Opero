import sys
sys.path.insert(0, r'C:\Users\prakul\Desktop\projects\The-Opero')

import importlib.util

spec = importlib.util.spec_from_file_location('main', r'C:\Users\prakul\Desktop\projects\The-Opero\main.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

# Check if OperaLive has run method
print(f"OperaLive class: {module.OperaLive}")
print(f"Has 'run' attribute: {hasattr(module.OperaLive, 'run')}")
print(f"Methods with 'run': {[x for x in dir(module.OperaLive) if 'run' in x.lower()]}")
if hasattr(module.OperaLive, 'run'):
    run_method = module.OperaLive.run
    print(f"run method type: {type(run_method)}")
    print(f"run method: {run_method}")