#!/usr/bin/env python3
"""A stand-in for the ElevenLabs API, for tests. usage: fake_eleven.py PORT LOGFILE"""
import json, os, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT, LOG = int(sys.argv[1]), sys.argv[2]
VOICES = [{"voice_id": "vid-brian", "name": "Brian"}, {"voice_id": "vid-george", "name": "George"}, {"voice_id": "vid-x", "name": "Old, Wise"}]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def note(self, body=None):
        with open(LOG, "a") as f:
            f.write(json.dumps({"path": self.path, "key": self.headers.get("xi-api-key", ""), "body": body}) + "\n")

    def do_GET(self):
        self.note()
        if self.headers.get("xi-api-key") == "bad" * 10:
            self.send_response(401); self.end_headers(); self.wfile.write(b'{"detail":{"status":"invalid_api_key","message":"no"}}'); return
        if self.path == "/v1/voices":
            b = json.dumps({"voices": VOICES}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b); return
        self.send_response(404); self.end_headers()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        self.note(body)
        if self.path.startswith("/v1/text-to-speech/") and os.path.exists(LOG + ".quota"):     # the test says: out of credits
            self.send_response(401); self.end_headers()
            self.wfile.write(b'{"detail":{"status":"quota_exceeded","message":"This request exceeds your quota"}}'); return
        if self.path.startswith("/v1/text-to-speech/") and "output_format=pcm_24000" in self.path:
            pcm = b"\x01\x00" * 24000            # one second of near-silence
            self.send_response(200); self.send_header("Content-Type", "audio/pcm"); self.end_headers(); self.wfile.write(pcm); return
        self.send_response(404); self.end_headers()


ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
