"""
The website (site/) as Cloudflare serves it, with the headers of site/_headers:
its Content-Security-Policy blocks an inline style or script, and a plain file
server would not show that.

    site.py SITE_FOLDER PORT
"""

import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FOLDER, PORT = Path(sys.argv[1]), int(sys.argv[2])


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        """The headers of every rule that matches the path: "/*" or a path of its own."""
        applies = False
        for line in (FOLDER / "_headers").read_text().splitlines():
            if line.startswith("/"):
                rule = line.strip()
                path = self.path.split("?")[0]
                applies = path.startswith(rule[:-1]) if rule.endswith("*") else path == rule
            elif applies and ":" in line and not line.lstrip().startswith("#"):
                name, value = line.strip().split(":", 1)
                self.send_header(name, value.strip())
        super().end_headers()


ThreadingHTTPServer(("127.0.0.1", PORT), partial(Handler, directory=FOLDER)).serve_forever()
