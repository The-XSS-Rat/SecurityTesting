"""RatFireWall -- top-level proxy addon.

Convenience wrapper around the implementation in
``moreSecureButNotFullySecure/`` (which lives there because the original repo
kept two variants of this idea). This file used to be a broken duplicate:
it referenced ``http.HTTPFlow`` / ``Rule`` and ``proxy.run`` without importing
any of them, so it could not even be imported. It now re-exports the working
addon.

Run::

    mitmdump -s firewall.py          # needs: pip install mitmproxy
"""

from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_IMPL = os.path.join(_HERE, "moreSecureButNotFullySecure")
if _IMPL not in sys.path:
    sys.path.insert(0, _IMPL)

from proxy import Proxy, addons                      # noqa: E402  (path bootstrap)
from rules import Rule, rules as default_rules       # noqa: E402

__all__ = ["Proxy", "Rule", "addons", "default_rules"]


if __name__ == "__main__":
    from mitmproxy import __doc__ as _mitm
    print("RatFireWall addon loaded via `mitmdump -s firewall.py`.")
    print("See moreSecureButNotFullySecure/proxy.py for usage.")
