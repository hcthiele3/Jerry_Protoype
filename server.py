#!/usr/bin/env python3
"""Local prototype server for the Jerry renters flow.

- Serves the static prototype (index.html) at /
- POST /api/analyze : accepts a base64 lease file, calls Claude to extract
  the quote fields, and returns structured JSON.

The Claude API key is resolved server-side only (never exposed to the browser):
  1. ANTHROPIC_API_KEY environment variable, or
  2. a one-line file at ./.anthropic_key next to this script.

Model can be overridden with JERRY_MODEL (default: claude-opus-4-8).
"""
import os, json, base64
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

DIR = os.path.dirname(os.path.abspath(__file__))
KEYFILE = os.path.join(DIR, ".anthropic_key")
MODEL = os.environ.get("JERRY_MODEL", "claude-haiku-4-5")
# optional cost guard for a public link: max analyses per calendar day (0 = unlimited)
DAILY_LIMIT = int(os.environ.get("JERRY_DAILY_LIMIT", "0"))
_usage_day = {"day": None, "n": 0}
PRICING = {  # (input $/MTok, output $/MTok)
    "claude-opus-4-8": (5.0, 25.0),
    "claude-opus-4-7": (5.0, 25.0),
    "claude-sonnet-5": (3.0, 15.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-haiku-4-5": (1.0, 5.0),
}
PORT = int(os.environ.get("PORT") or os.environ.get("JERRY_PORT") or "8787")
HOST = os.environ.get("JERRY_HOST", "0.0.0.0")


def over_daily_limit():
    if DAILY_LIMIT <= 0:
        return False
    import datetime
    today = datetime.date.today().isoformat()
    if _usage_day["day"] != today:
        _usage_day["day"], _usage_day["n"] = today, 0
    if _usage_day["n"] >= DAILY_LIMIT:
        return True
    _usage_day["n"] += 1
    return False

SAFETY_TOKENS = ["smoke", "deadbolt", "extinguisher", "sprinkler", "security", "gate"]

SYSTEM = (
    "You are an intake assistant for a renters-insurance quote flow. "
    "You read a tenant's residential lease (or a photo of one) and extract only "
    "the facts needed to pre-fill an insurance quote. Be conservative: if a fact "
    "is not clearly stated in the document, mark it as not found rather than guessing."
)

INSTRUCTION = (
    "Extract the following from this lease document and respond with ONLY a single "
    "JSON object (no markdown, no code fences, no commentary):\n\n"
    "{\n"
    '  "lease_detected": boolean,   // true only if this is actually a residential lease\n'
    '  "address_found": boolean,\n'
    '  "address_line1": string,     // street + unit, e.g. "1205 SW Alder St, Apt 3C" ("" if not found)\n'
    '  "address_line2": string,     // "City, ST ZIP" ("" if not found)\n'
    '  "home_type": "apartment" | "house" | "townhouse" | "unknown",\n'
    '  "safety_features": string[], // subset of ["smoke","deadbolt","extinguisher","sprinkler","security","gate"] explicitly mentioned\n'
    '  "required_liability": integer, // minimum personal-liability coverage the lease REQUIRES, in whole dollars; 0 if none stated\n'
    '  "required_property": integer, // minimum personal-property / contents coverage the lease REQUIRES, in whole dollars; 0 if none stated\n'
    '  "move_in_date": string,      // lease start / move-in date as a short human string e.g. "Feb 1, 2026" ("" if not found)\n'
    '  "notes": string              // one short sentence on anything notable or uncertain\n'
    "}\n\n"
    "Rules: Use only the safety tokens listed. required_liability is the dollar amount "
    "the landlord requires the tenant to carry (look for phrases like 'liability insurance "
    "of not less than $X'); if the lease only requires 'renters insurance' with no amount, "
    "use 0. required_property is any required contents/personal-property coverage amount; 0 if none. "
    "Output must be valid JSON parseable by json.loads."
)


def get_key():
    k = os.environ.get("ANTHROPIC_API_KEY")
    if k and k.strip():
        return k.strip()
    try:
        with open(KEYFILE) as f:
            v = f.read().strip()
            return v or None
    except OSError:
        return None


def extract_json(text):
    text = text.strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    # salvage the first {...} block
    i, j = text.find("{"), text.rfind("}")
    if i != -1 and j != -1 and j > i:
        try:
            return json.loads(text[i:j + 1])
        except Exception:
            return None
    return None


def analyze(media_type, data_b64):
    key = get_key()
    if not key:
        return {"ok": False, "error": "no_key"}

    media_type = (media_type or "").lower()
    if media_type == "application/pdf":
        src = {"type": "document", "source": {"type": "base64",
               "media_type": "application/pdf", "data": data_b64}}
    elif media_type in ("image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif"):
        mt = "image/jpeg" if media_type == "image/jpg" else media_type
        src = {"type": "image", "source": {"type": "base64", "media_type": mt, "data": data_b64}}
    elif media_type.startswith("text/"):
        try:
            txt = base64.b64decode(data_b64).decode("utf-8", "ignore")[:120000]
        except Exception:
            return {"ok": False, "error": "unsupported", "detail": media_type}
        src = {"type": "text", "text": "LEASE DOCUMENT:\n\n" + txt}
    else:
        return {"ok": False, "error": "unsupported", "detail": media_type or "unknown"}

    try:
        import anthropic
        client = anthropic.Anthropic(api_key=key)
        resp = client.messages.create(
            model=MODEL,
            max_tokens=1500,
            system=SYSTEM,
            messages=[{"role": "user", "content": [src, {"type": "text", "text": INSTRUCTION}]}],
        )
    except Exception as e:
        name = type(e).__name__
        if "Authentication" in name:
            return {"ok": False, "error": "bad_key"}
        return {"ok": False, "error": "api_error", "detail": "%s: %s" % (name, str(e)[:300])}

    text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text")
    data = extract_json(text)
    if data is None:
        return {"ok": False, "error": "parse", "detail": text[:300]}

    # normalize
    data.setdefault("lease_detected", True)
    data["safety_features"] = [s for s in (data.get("safety_features") or []) if s in SAFETY_TOKENS]
    try:
        data["required_liability"] = int(data.get("required_liability") or 0)
    except Exception:
        data["required_liability"] = 0
    try:
        data["required_property"] = int(data.get("required_property") or 0)
    except Exception:
        data["required_property"] = 0
    if data.get("home_type") not in ("apartment", "house", "townhouse"):
        data["home_type"] = "unknown"
    u = getattr(resp, "usage", None)
    in_tok = (getattr(u, "input_tokens", 0) or 0)
    out_tok = (getattr(u, "output_tokens", 0) or 0)
    pin, pout = PRICING.get(MODEL, (5.0, 25.0))
    cost = in_tok * pin / 1_000_000 + out_tok * pout / 1_000_000
    print("[analyze] model=%s input=%d output=%d est_cost=$%.4f"
          % (MODEL, in_tok, out_tok, cost), flush=True)
    return {"ok": True, "model": MODEL, "data": data,
            "usage": {"input_tokens": in_tok, "output_tokens": out_tok, "est_cost_usd": round(cost, 4)}}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=DIR, **k)

    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path.split("?")[0] != "/api/analyze":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if length <= 0 or length > 40 * 1024 * 1024:
            self._json(400, {"ok": False, "error": "bad_request", "detail": "missing or oversized body"})
            return
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw)
        except Exception:
            self._json(400, {"ok": False, "error": "bad_request"})
            return
        if over_daily_limit():
            self._json(200, {"ok": False, "error": "limit"})
            return
        result = analyze(payload.get("media_type", ""), payload.get("data", ""))
        self._json(200, result)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print("Jerry prototype listening on %s:%d  (model: %s, key: %s, daily_limit: %s)" % (
        HOST, PORT, MODEL, "set" if get_key() else "NOT set", DAILY_LIMIT or "off"))
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
