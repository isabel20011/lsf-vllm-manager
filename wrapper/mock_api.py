"""Infrastructure test only; never returns fake inference."""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

host, port, model = sys.argv[1:]
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_response(200)
            self.end_headers()
        elif self.path == "/v1/models":
            data = json.dumps({"object":"list","data":[{"id":model,"object":"model","mock":True}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_error(404)
    def do_POST(self):
        self.send_error(501,"Infrastructure mock; inference unavailable")
HTTPServer((host,int(port)),Handler).serve_forever()
