import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class ProxyHandler(BaseHTTPRequestHandler):
    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-MBX-APIKEY")

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self):
        self._handle_request()

    def do_POST(self):
        self._handle_request()

    def do_PUT(self):
        self._handle_request()

    def do_DELETE(self):
        self._handle_request()

    def _handle_request(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/proxy":
            self.send_error(404, "Not Found")
            return

        params = urllib.parse.parse_qs(parsed.query)
        target_url = params.get("url", [""])[0]
        if not target_url:
            self.send_response(400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(b"Missing ?url= parameter")
            return

        method = self.command
        body = None
        headers = {"User-Agent": "CORS-Proxy-Test/1.0"}

        if self.headers.get("Content-Length"):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))

        for name, value in self.headers.items():
            if name.lower() in {"host", "content-length", "connection", "upgrade-insecure-requests"}:
                continue
            headers[name] = value

        try:
            req = urllib.request.Request(target_url, data=body, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=20) as response:
                payload = response.read()
                content_type = response.headers.get_content_type()
                status_code = response.getcode()
        except Exception as exc:
            self.send_response(502)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(f"Proxy error: {exc}".encode("utf-8"))
            return

        self.send_response(status_code)
        self.send_header("Content-Type", content_type or "application/octet-stream")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    host = "127.0.0.1"
    port = 8081
    server = ThreadingHTTPServer((host, port), ProxyHandler)
    print(f"CORS proxy running at http://{host}:{port}/proxy?url=https://example.com")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
