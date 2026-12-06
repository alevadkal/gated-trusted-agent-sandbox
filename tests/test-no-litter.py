#!/usr/bin/python3 -I
"""Every other tests/test-*.py must leave nothing behind in TMPDIR (also bash children)."""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
me = os.path.basename(__file__)
fails = 0
for name in sorted(os.listdir(HERE)):
    if not (name.startswith("test-") and name.endswith(".py")) or name == me:
        continue
    tmp = tempfile.mkdtemp(prefix="no-litter-")
    try:
        env = dict(os.environ, TMPDIR=tmp)
        r = subprocess.run([sys.executable, "-I", os.path.join(HERE, name)], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        left = sorted(os.listdir(tmp))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    good = not left
    print(("  PASS " if good else "  FAIL ") + f"{name}: no litter" + ("" if good else f" (left: {left[:5]})")
          + f" [rc {r.returncode}]")
    fails += 0 if good else 1
print("RESULT: " + ("all passed" if fails == 0 else f"{fails} failed"))
sys.exit(1 if fails else 0)
