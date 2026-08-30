# RatFireWall — API Proxy / Firewall

A Python mitmproxy addon that intercepts incoming HTTP requests and responses
and blocks suspicious traffic by applying a set of rules.

## Usage

You need Python 3 and mitmproxy (older instructions said `python proxy.py`;
mitmproxy addons are **loaded by the proxy process**, not run standalone):

```bash
pip install mitmproxy
cd RatFireWall/moreSecureButNotFullySecure
mitmdump -s proxy.py
```

The proxy listens on HTTP port 8080 and blocks traffic that matches a rule
(403 response). Point an HTTP client or browser at
`http://localhost:8080` as its proxy to intercept it.

The top-level `RatFireWall/firewall.py` is a convenience wrapper that loads the
same addon (you can run `mitmdump -s firewall.py` from the `RatFireWall` dir).

To inspect what rules are active, see
`moreSecureButNotFullySecure/rules.py` — particularly the default
`rules = [...]` list. Configuration is inline Python: edit the list.

`HorridAPIResponseFirewall/` is a separate, Flask-based variant that proxies an
upstream API and strips responses containing forbidden keywords; see its own
`readme.md`.

## Run the tests

```bash
cd RatFireWall
python test_firewall.py     # 35 checks: rules, proxy addon, attack patterns
```

## Security considerations

This is a learning/development firewall, **not** a production WAF. The default
rule set is deliberately small and its attack-signature list is a conservative
subset — absence of a match does not mean a request is safe. For production,
put a real WAF in front, validate inputs, and never ship the default
`"my-api-key"` / `"...jwt-token"` credentials. The `"Require ..."` rules gate
access via allowlists (missing/wrong header blocks); the `"Block ..."` rules
use blocklists (matching header/body blocks).

## Contributing

Pull requests welcome. Keep the existing `Rule` semantics (blocklist vs
allowlist) and extend `test_firewall.py` when you change matching behaviour.
