"""A service for the launcher tests: starts a child, writes its pid, then waits to be stopped."""
import subprocess
import sys
import time
from pathlib import Path

child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
Path(sys.argv[1]).write_text(str(child.pid), encoding="utf-8")
time.sleep(600)
