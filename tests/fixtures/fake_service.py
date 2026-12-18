"""A service for the launcher tests: `fake_service.py <port> <mode>`. Modes: serve (answers /health),
exit (exits at once), sleep (runs, no health). Appends its name to $ORDER_FILE when it starts."""
import http.server
import os
import sys
import time

port, mode = int(sys.argv[1]), sys.argv[2]
if os.environ.get("ORDER_FILE"):
    with open(os.environ["ORDER_FILE"], "a") as f:
        f.write(os.environ.get("NAME", "?") + "\n")
if mode == "exit":
    sys.exit(3)
if mode == "sleep":
    while True:
        time.sleep(1)


class Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()

    def log_message(self, *args):
        pass


http.server.HTTPServer(("127.0.0.1", port), Health).serve_forever()
