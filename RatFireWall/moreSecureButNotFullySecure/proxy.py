"""RatFireWall proxy -- a mitmproxy addon that blocks suspicious traffic.

Run (mitmproxy-recommended)::

    mitmdump -s proxy.py            # needs: pip install mitmproxy

Note (was broken before): mitmproxy addons are *loaded* by the mitmproxy
process (``mitmdump -s``), not run as a standalone ``python`` script. The old
code's trailing ``proxy.run`` was both missing parentheses and calling a method
that does not exist, so the proxy could never start. The proper mechanism is the
module-level ``addons`` list below; mitmproxy inspects it after import.

You can also import the addon for tests / in-process use::

    from proxy import Proxy, addons
"""

from __future__ import annotations

from mitmproxy import http

from rules import rules as DEFAULT_RULES


class Proxy:
    """A mitmproxy addon that answers 403 to any request/response a Rule flags."""

    def __init__(self, rules=None):
        self.rules = list(rules if rules is not None else DEFAULT_RULES)

    # -- mitmproxy hooks -------------------------------------------------------
    def request(self, flow: http.HTTPFlow) -> None:
        for rule in self.rules:
            if rule.matches_request(flow.request):
                self._block(flow, rule)
                return  # once blocked, stop evaluating rules

    def response(self, flow: http.HTTPFlow) -> None:
        for rule in self.rules:
            if rule.matches_response(flow.request, flow.response):
                self._block(flow, rule)
                return

    # -- helpers ---------------------------------------------------------------
    def _block(self, flow: http.HTTPFlow, rule) -> None:
        flow.response = http.HTTPResponse.make(
            403,
            "Forbidden",
            {"Content-Type": "text/html"},
            b"Blocked by rule: %s" % (rule.rule_name or "").encode("utf-8"),
        )


# The instance mitmproxy loads. Expose the class too so tests/embedders can
# construct their own.
addons = [Proxy()]


if __name__ == "__main__":
    print(__doc__)
