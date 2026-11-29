"""Firewall rules for the RatFireWall proxy.

Original behaviour (before this change) had several bugs:

- ``rules.py`` failed to import -- ``Rule("Block requests with too large
  request body", max_request_size=2048)`` passed a keyword the constructor
  never accepted, so the whole module died before the proxy could even use it.
- ``matches_request`` / ``matches_response`` returned ``False`` on every path
  except the exact-lowercase ``<script>`` match, so the header rules ("Block
  cURL requests", "Block Set-Cookie responses", the blacklisted user agents,
  the "Require ..." rules) were silent no-ops -- a firewall that stopped
  nothing.
- List-valued headers (``{"User-Agent": ["BadBot", "EvilBot"]}``) compared a
  string to a list and therefore never matched.
- The ``<script>`` match was case-sensitive and exact-only, so ``<SCRIPT>``
  and ``<script src=...>`` bypassed it.
- The rules named "Block SQL injection / XXE / RFI / command injection /
  XSS / path traversal" were placeholders that did nothing.

This version fixes all of the above and adds:
- two header modes (``request_headers`` = blocklist, ``require_headers`` =
  allowlist) so "Block ..." and "Require ..." rules mean what they say,
- a concrete ``block_attack_patterns`` rule that actually detects common
  injection/SSRF-ish patterns instead of being a name-only placeholder,
- a case- and attribute-tolerant ``<script>`` detector,
- an optional request-body size cap.
"""

from __future__ import annotations

import re
from typing import Any

# ---------------------------------------------------------------------------
# Attack-signature detector (case-insensitive) for block_attack_patterns.
# Conservative subset -- a match is worth blocking; absence does not imply an
# injection is safe (real WAFs are far more thorough). Chosen to catch the
# forms that are unambiguous on a proxy, and case/type tricky enough that a
# plain substring test would miss them.
# ---------------------------------------------------------------------------
_ATTACK_PATTERNS = (
    # classic SQL injection markers
    re.compile(r"(\bunion\b.*\bselect\b|\bsleep\s*\(\s*\d+\s*\)|'(\s*--|#)|;\s*drop\s+table|\bor\s+1\s*=\s*1\b)", re.I),
    # XSS: an angle-bracket event handler carrying a javascript: value
    re.compile(r"<[^>]*\bon(?:error|load|click|mouseover)\s*=\s*['\"]?\s*javascript:", re.I),
    # path traversal
    re.compile(r"(\.\.\s*/){1,}|\.\.\\", re.I),
    # command injection ($(...), `...` carrying a shell command, ;cmd / |dir| etc.)
    re.compile(r"\$(\([^)]*\)|\{[^}]*\})|`[^`]*(?:sh|bash|cmd|powershell|id\b|whoami|ls\b|cat\b|rm\b)[^`]*`|;\s*(?:sh|bash|cmd|powershell)\b", re.I),
    # remote file inclusion / SSRF-ish URL fetch in payloads
    re.compile(r"(file://|ftp://)", re.I),
)

# Tolerant <script> detector: case-insensitive, allows attributes and
# self-closing, but still requires the "script" tag name.
_SCRIPT_RE = re.compile(r"<script(\s[^>]*)?>?", re.I)


class Rule:
    """One firewall rule. ``matches_request``/``matches_response`` return True
    when the traffic must be blocked. Header modes are never mixed on one rule.

    - ``request_headers``  BLOCKLIST: block when EVERY named header is present
      and each value is a hit. A hit is the literal ``"*"`` (present at all), a
      scalar exact match (case-insensitive), or any entry of a list as a
      case-insensitive substring of the received value.
    - ``require_headers``  ALLOWLIST: block when ANY named header is absent or
      does not match. Use for the "Require ..." / "without a valid ..." rules.
    - ``response_headers`` BLOCKLIST applied to the response.
    - ``block_script_tag`` block request bodies containing a <script> tag.
    - ``block_attack_patterns`` block when the request target or body matches a
      known injection/attack signature.
    - ``max_request_body_size`` block oversized request bodies (bytes).
    """

    def __init__(
        self,
        rule_name: str,
        request_headers: dict[str, Any] | None = None,
        require_headers: dict[str, Any] | None = None,
        response_headers: dict[str, Any] | None = None,
        block_script_tag: bool = False,
        block_attack_patterns: bool = False,
        max_request_body_size: int | None = None,
    ) -> None:
        self.rule_name = rule_name
        self.request_headers = request_headers or {}
        self.require_headers = require_headers or {}
        self.response_headers = response_headers or {}
        self.block_script_tag = block_script_tag
        self.block_attack_patterns = block_attack_patterns
        self.max_request_body_size = max_request_body_size

    # -- header primitives ---------------------------------------------------
    @staticmethod
    def _block_hit(received: str, expected: Any) -> bool:
        if isinstance(expected, list):
            return any(e == "*" or (e and e.lower() in received.lower()) for e in expected)
        return expected == "*" or expected.lower() == received.lower()

    @staticmethod
    def _require_hit(received: str, expected: Any) -> bool:
        v = str(received).lower()
        if isinstance(expected, list):
            return v in (str(e).lower() for e in expected if e is not None)
        return bool(expected) and expected.lower() == v

    def _blocklist_hit(self, headers: Any, wanted: dict[str, Any]) -> bool:
        if not wanted:
            return False
        for header, expected in wanted.items():
            if header not in headers:
                return False
            if not self._block_hit(str(headers[header]), expected):
                return False
        return True

    def _allowlist_break(self, headers: Any, wanted: dict[str, Any]) -> bool:
        for header, expected in wanted.items():
            if header not in headers:
                return True
            if not self._require_hit(headers[header], expected):
                return True
        return False

    # -- public hooks ----------------------------------------------------------
    def matches_request(self, request: Any) -> bool:
        if self._blocklist_hit(request.headers, self.request_headers):
            return True
        if self._allowlist_break(request.headers, self.require_headers):
            return True
        if self.block_script_tag:
            body = self._body(request)
            if body and _SCRIPT_RE.search(body):
                return True
        if self.block_attack_patterns:
            target = ""
            if getattr(request, "pretty_url", None):
                target = request.pretty_url
            probe = f"{target}\n{self._body(request) or ''}"
            if any(p.search(probe) for p in _ATTACK_PATTERNS):
                return True
        if self.max_request_body_size is not None:
            body = self._body(request)
            if body is not None and len(body.encode("utf-8")) > self.max_request_body_size:
                return True
        return False

    def matches_response(self, request: Any, response: Any) -> bool:
        return self._blocklist_hit(response.headers, self.response_headers)

    @staticmethod
    def _body(request: Any) -> str | None:
        """Request body as text, or None if there is none / it cannot be read."""
        getter = getattr(request, "get_text", None)
        if getter is None:
            return None
        try:
            text = getter()
        except Exception:
            return None
        return text if isinstance(text, str) else None


# ---------------------------------------------------------------------------
# The default rule set for the proxy.
# ---------------------------------------------------------------------------
rules = [
    # BLOCKLIST: real cURL client-agnostic (list => substring, so "curl/7.88.1"
    # is caught, not just the bare word).
    Rule("Block cURL requests", request_headers={"User-Agent": ["curl"]}),
    # BLOCKLIST on response: any Set-Cookie is dropped.
    Rule("Block Set-Cookie responses", response_headers={"Set-Cookie": "*"}),
    # BODY: refuse <script>/<SCRIPT>/<script src=...> request bodies.
    Rule("Block requests containing <script> tags", block_script_tag=True),
    # BODY/URL: name-only placeholders in the original repo are now one real rule.
    Rule("Block common injection / attack patterns (SQLi, XSS, path traversal, command injection, RFI)",
         block_attack_patterns=True),
    # BLOCKLIST: a curated blacklist of user agents (case-insensitive substring).
    Rule("Block requests from blacklisted user agents", request_headers={"User-Agent": ["BadBot", "EvilBot", "Nikto", "sqlmap"]}),
    # BODY: hard cap on request payload size.
    Rule("Block requests with too large request body", max_request_body_size=2048),
    # ALLOWLIST: these gate access -- block when the credential/header is
    # missing or wrong (NOT when it matches, unlike the blocklist rules above).
    Rule("Require API key in request headers", require_headers={"api_key": "my-api-key"}),
    Rule("Require JWT token in request headers", require_headers={"Authorization": "Bearer my-jwt-token"}),
    Rule("Block requests without a valid referer header", require_headers={"Referer": "localhost"}),
]
