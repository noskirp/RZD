"""Run every browser check (tests/browser_*.py) and print a summary. Usage: python tests/run_browser.py [name ...]

Each check starts its own temporary server and storage unless DOCFLOW_TEST_URL is set.
See tests/browser_support.py for the browser and screenshot settings."""
import subprocess
import sys
import time
from pathlib import Path

FOLDER = Path(__file__).resolve().parent

if __name__ == '__main__':
    wanted = sys.argv[1:]
    checks = [p for p in sorted(FOLDER.glob('browser_*.py')) if p.name != 'browser_support.py'
              and (not wanted or any(w in p.stem for w in wanted))]
    failed = []
    for check in checks:
        started = time.perf_counter()
        result = subprocess.run([sys.executable, str(check)], cwd=FOLDER.parent, capture_output=True, text=True)
        seconds = time.perf_counter()-started
        ok = result.returncode == 0
        print(f"{'PASS' if ok else 'FAIL'}  {check.stem:28} {seconds:5.1f} s", flush=True)
        if not ok:
            failed.append(check.stem)
            print('\n'.join('      '+line for line in (result.stdout+result.stderr).strip().splitlines()[-12:]), flush=True)
    print(f'\n{len(checks)-len(failed)}/{len(checks)} passed' + (': failed '+', '.join(failed) if failed else ''))
    sys.exit(1 if failed else 0)
