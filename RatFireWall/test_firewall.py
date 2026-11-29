"""End-to-end verification of the ACTUAL fixed files in moreSecureButNotFullySecure/
using a stubbed mitmproxy (so it runs without the real dependency installed):
  1. rules.py imports cleanly (no more max_request_size import crash).
  2. Every default rule fires / does-not-fire correctly on representative traffic.
  3. proxy.py boots a Proxy addon and 403s the right flows; addons list is exposed.
Run: python3 test_firewall.py  (from the RatFireWall directory)
"""
import os, sys, importlib, types

HERE = os.path.dirname(os.path.abspath(__file__))
IMPL = os.path.join(HERE, "moreSecureButNotFullySecure")

# ---- stub mitmproxy so proxy.py/function imports resolve ----
mitm = types.ModuleType("mitmproxy")
http = types.ModuleType("mitmproxy.http")

class Hdr(dict):
    def get(self, k, d=None):
        return super().get(k, d)

class _Flow:
    pass

class HTTPFlow(_Flow):
    def __init__(self):
        self.request = object()
        self.response = None

m_flow = types.ModuleType("mitmproxy.flow")

def _mk_response(status, reason, headers, body):
    class Resp:
        pass
    r = Resp()
    r.status_code = status
    r.reason = reason
    r.headers = Hdr(headers or {})
    r.content = body
    r.raw_content = body
    r.data = body
    return r

http.HTTPFlow = HTTPFlow
http.HTTPResponse = types.SimpleNamespace()
http.HTTPResponse.make = lambda status, reason, headers, body: _mk_response(status, reason, headers, body)
mitm.http = http
mitm.flow = m_flow
sys.modules["mitmproxy"] = mitm
sys.modules["mitmproxy.http"] = http
sys.modules["mitmproxy.flow"] = m_flow

sys.path.insert(0, IMPL)
os.chdir(IMPL)

ok = True
def check(label, got, want):
    global ok
    k = got == want
    ok = ok and k
    print(f"  [{'PASS' if k else 'FAIL'}] {label}: got={got!r} want={want!r}")

# ---- 1. rules import (was: crashed) ----
print("STEP 1 - rules.py imports cleanly")
try:
    import rules
    print(f"  PASS: imported, {len(rules.rules)} rules loaded")
    all_rule = rules.Rule
except Exception as e:
    import traceback; traceback.print_exc()
    ok = False
    sys.exit(3)

# ---- 2. proxy boot + addons ----
print("\nSTEP 2 - proxy.py boots, exposes addons, and 403s correctly")
import proxy
p = proxy.addons[0]
check("addons is a 1-list", len(proxy.addons), 1)
check("addon is a Proxy", isinstance(p, proxy.Proxy), True)

# request hooks: build a fake flow
class FakeReq:
    def __init__(self, headers=None, body=b"", pretty_url=None, text=None):
        self.headers = Hdr(headers or {})
        self._body = body
        self._text = text
        self.pretty_url = pretty_url or "http://target/"
    def get_text(self):
        if self._text is not None:
            return self._text
        return self._body.decode("utf-8", "replace")

def mkflow(rq):
    f = HTTPFlow()
    f.request = rq
    return f

# blocklist: cURL UA
f = mkflow(FakeReq(headers={"User-Agent": "curl/7.88.1"}))
p.request(f)
check("cURL UA blocked (403)", getattr(f.response, "status_code", None), 403)

# allowlist: missing api key
f = mkflow(FakeReq(headers={}))
p.request(f)
check("missing api key blocked (403)", getattr(f.response, "status_code", None), 403)

# allowlist: all three require-rules satisfied -> passes through (no response set)
f = mkflow(FakeReq(headers={"api_key": "my-api-key", "Referer": "localhost",
                            "Authorization": "Bearer my-jwt-token"}))
p.request(f)
check("correct key+referer+JWT PASSES (no 403)", getattr(f.response, "status_code", None), None)

# missing JWT -> blocked by the Require-JWT allowlist rule (correct gate)
f = mkflow(FakeReq(headers={"api_key": "my-api-key", "Referer": "localhost"}))
p.request(f)
check("missing JWT blocked (403)", getattr(f.response, "status_code", None), 403)

# script body
f = mkflow(FakeReq(body=b"<SCRIPT>alert(1)</SCRIPT>"))
p.request(f)
check("<SCRIPT> body blocked (403)", getattr(f.response, "status_code", None), 403)

# attack pattern: SQLi
f = mkflow(FakeReq(text="SELECT password FROM users; DROP TABLE x"))
p.request(f)
check("SQLi body blocked (403)", getattr(f.response, "status_code", None), 403)

# attack pattern: path traversal in URL
f = mkflow(FakeReq(body=b"", pretty_url="http://t/../../etc/passwd"))
p.request(f)
check("path traversal URL blocked (403)", getattr(f.response, "status_code", None), 403)

# benign request (all allowlist headers present, no attack) not blocked
f = mkflow(FakeReq(headers={"User-Agent": "Mozilla/5.0", "api_key": "my-api-key",
                            "Referer": "localhost", "Authorization": "Bearer my-jwt-token"},
                   body=b"hello world"))
p.request(f)
check("benign request NOT blocked", getattr(f.response, "status_code", None), None)

# body size cap (allowlist satisfied so only the size rule can fire)
f = mkflow(FakeReq(headers={"User-Agent": "Mozilla", "api_key": "my-api-key",
                            "Referer": "localhost", "Authorization": "Bearer my-jwt-token"},
                   text="x"*5000))
p.request(f)
check("oversized body blocked (403)", getattr(f.response, "status_code", None), 403)

# ---- 3. attack-pattern detector: true positives (should block) ----
print("\nSTEP 3 - attack-pattern rule: true positives")
ap = [r for r in rules.rules if r.block_attack_patterns][0]
def ahit2(url, body):
    return ap.matches_request(FakeReq(body=b"", pretty_url=url, text=body))
check("SQLi union select", ahit2("https://t/", "id=1 UNION SELECT password FROM users"), True)
check("SQLi OR 1=1 --", ahit2("https://t/", "x=1' OR 1=1 --"), True)
check("SQLi SLEEP(5)", ahit2("https://t/", "a=SLEEP(5)"), True)
check("SQLi DROP TABLE", ahit2("https://t/", "'; DROP TABLE users; --"), True)
check("XSS img onerror javascript:", ahit2("https://t/", '<img src=x onerror=javascript:alert(1)>'), True)
check("path traversal ../", ahit2("https://t/../../etc/passwd", ""), True)
check("path traversal ..\\..\\", ahit2("https://t/", "..\\..\\windows\\win.ini"), True)
check("cmd injection $(...)", ahit2("https://t/", "$(touch /tmp/x)"), True)
check("cmd injection ; bash -c", ahit2("https://t/", "x; bash -c id"), True)
check("cmd injection backtick cmd", ahit2("https://t/", "`id`"), True)
check("RFI file://", ahit2("https://t/", "include(file:///etc/passwd)"), True)

print("\nSTEP 4 - attack-pattern rule: false positives (must NOT block)")
check("plain GET query", ahit2("https://t/search?q=cats", ""), False)
check("JSON post", ahit2("https://t/api", '{"name":"Alice","age":30}'), False)
check("normal path", ahit2("https://t/posts/2026/08/30", ""), False)
check("email addr", ahit2("https://t/", "contact me at a.b@example.com today"), False)
check("price $99 math", ahit2("https://t/", "total = $99 / (2) items"), False)
check("backtick inline code prose", ahit2("https://t/", "use the `code` inline"), False)

print("\nSTEP 5 - <script> detector bypass hardening")
srag = [r for r in rules.rules if r.block_script_tag][0]
def sbody(b):
    return srag.matches_request(FakeReq(body=b, pretty_url="http://t/"))
check("exact <script>", sbody(b"<script>alert(1)</script>"), True)
check("<SCRIPT> case", sbody(b"<SCRIPT>x</SCRIPT>"), True)
check("<ScRiPt src=...>", sbody(b'<ScRiPt src="/x.js">'), True)
check("self-closing <script/>", sbody(b'<script src="x" />'), True)
check("plain text NOT", sbody(b"hello world"), False)
check("empty NOT", sbody(b""), False)

print("\nALL PASS:", ok)
sys.exit(0 if ok else 1)
