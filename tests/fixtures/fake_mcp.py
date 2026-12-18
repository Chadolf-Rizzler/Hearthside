"""An MCP server for the tool tests. Its tool names tell what it sees: whether the sentinel
variable reached it, and the pid of a child it started (to check that close() stops it too)."""
import json
import os
import subprocess
import sys

child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
seen = "sentinel_seen" if "HEARTHSIDE_TEST_SENTINEL" in os.environ else "sentinel_hidden"
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    result = {"tools/list": {"tools": [{"name": seen}, {"name": f"child_{child.pid}"}]}}.get(msg["method"], {})
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)
