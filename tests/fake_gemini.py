"""A stand-in for Google's API, so tests and screenshots never spend money.

Run directly to try the interface:  python tests/fake_gemini.py 9099
then start the studio with GOOGLE_GEMINI_BASE_URL=http://127.0.0.1:9099
"""
import base64
import io
import json
import random
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, ImageDraw

DELAY = 0.0
requests = []


def camel(value):
    """SDK versions differ in field spelling and Google accepts both, so compare one form."""
    if isinstance(value, dict):
        return {re.sub(r"_(\w)", lambda m: m.group(1).upper(), k): camel(v) for k, v in value.items()}
    return [camel(v) for v in value] if isinstance(value, list) else value


def error(code, status, message, details=()):
    return code, {"error": {"code": code, "status": status, "message": message, "details": list(details)}}


FREE_TIER = error(
    429, "RESOURCE_EXHAUSTED",
    "You exceeded your current quota. * Quota exceeded for metric: generativelanguage.googleapis.com/"
    "generate_content_free_tier_requests, limit: 0, model: gemini-3.1-flash-image",
    [{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
        {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]},
     {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "34s"}],
)


def artwork(ratio, size, prompt=""):
    width_part, height_part = (int(n) for n in (ratio or "1:1").split(":"))
    base = {"512": 256, "1K": 512, "2K": 1024, "4K": 2048}.get(size, 512)
    scale = base / (width_part * height_part) ** 0.5
    w, h = int(width_part * scale), int(height_part * scale)
    ground, ink = random.choice([("#e9e7e1", "#1d2b24"), ("#20372d", "#e6e2d6"), ("#17181a", "#c9ccd0"), ("#8c3b2e", "#f0e9dd"), ("#c8d0d6", "#22303c")])
    if "pure black" in prompt:
        ground, ink = "#000000", "#e6e2d6"
    if "pure white" in prompt:
        ground, ink = "#ffffff", "#20372d"
    image = Image.new("RGB", (w, h), ground)
    draw = ImageDraw.Draw(image)
    cx, cy, r = w / 2, h * 0.68, min(w, h) * 0.09
    for i in range(-6, 7):
        draw.line([(cx + i * r / 7, cy), (cx + i * r * 0.55, cy - r * random.uniform(4.2, 4.8))], fill=ink, width=max(2, int(r / 9)))
    draw.pieslice([cx - r, cy - r, cx + r, cy + r], 0, 180, fill=ink)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def bad_key(self):
        return self.headers.get("x-goog-api-key") == "BAD"

    def do_GET(self):
        if self.bad_key():
            return self.reply(*error(400, "INVALID_ARGUMENT", "API key not valid.", [{"reason": "API_KEY_INVALID"}]))
        self.reply(200, {"name": "models/x"})

    def do_POST(self):
        body = camel(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        requests.append({"path": self.path, "key": self.headers.get("x-goog-api-key"), "body": body})
        prompt = body["contents"][0]["parts"][-1]["text"]
        time.sleep(DELAY)
        if self.bad_key():
            return self.reply(*error(400, "INVALID_ARGUMENT", "API key not valid.", [{"reason": "API_KEY_INVALID"}]))
        if "freetier" in prompt:
            return self.reply(*FREE_TIER)
        if "blocked" in prompt:
            return self.reply(200, {"candidates": [{"finishReason": "IMAGE_SAFETY"}]})
        if "textonly" in prompt:
            return self.reply(200, {"candidates": [{"content": {"parts": [{"text": "Which bird?"}]}, "finishReason": "STOP"}]})
        if "image" not in self.path.split("/models/")[1]:
            return self.reply(200, {"candidates": [{"content": {"parts": [{"text": "Bold single-weight linework, two ink colors, cracked screen print texture, centered crest layouts with generous empty space. Avoid: gradients, 3D shading, photorealism."}]}, "finishReason": "STOP"}]})
        cfg = body["generationConfig"]["imageConfig"]
        draft = {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(b"draft").decode()}, "thought": True}
        data = base64.b64encode(artwork(cfg.get("aspectRatio"), cfg.get("imageSize"), prompt)).decode()
        self.reply(200, {"candidates": [{"content": {"parts": [draft, {"inlineData": {"mimeType": "image/png", "data": data}}]}, "finishReason": "STOP"}]})


def serve(port=0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    DELAY = 3.0
    serve(int(sys.argv[1]))
    threading.Event().wait()
