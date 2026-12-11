"""Minimal Supervisor API mock for add-on smoke tests.

bashio reads the add-on options from the Supervisor API
(GET /addons/self/options/config). This server answers that endpoint with
the scenario options and every other GET with an empty successful result.
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

with open(sys.argv[1], encoding="utf-8") as file:
    OPTIONS = json.load(file)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (http.server API)
        data = OPTIONS if self.path.startswith("/addons/self/options/config") else {}
        body = json.dumps({"result": "ok", "data": data}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        print(f"mock supervisor: {fmt % args}", flush=True)


print("mock supervisor: ready", flush=True)
HTTPServer(("0.0.0.0", 80), Handler).serve_forever()
