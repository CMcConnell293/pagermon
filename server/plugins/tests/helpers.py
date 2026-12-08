"""Test helpers: a local HTTP capture server and a synchronous pool."""

import http.server
import json
import threading
from concurrent.futures import Future


class SyncExecutor(object):
    """Runs a job at once, in the calling thread."""

    def submit(self, fn, *args):
        future = Future()
        future.set_result(fn(*args))
        return future


class CaptureServer(object):
    """Records POST requests. Set .status and .reply for the answers."""

    def __init__(self):
        self.requests = []
        self.status = 200
        self.reply = b'{"ok": true}'
        capture = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length') or 0)
                body = self.rfile.read(length)
                capture.requests.append({
                    'path': self.path, 'headers': dict(self.headers),
                    'body': body})
                self.send_response(capture.status)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(capture.reply)

            def log_message(self, *args):
                pass

        self.httpd = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:%d' % self.httpd.server_port
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True)
        self.thread.start()

    def json(self, index=-1):
        return json.loads(self.requests[index]['body'])

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
