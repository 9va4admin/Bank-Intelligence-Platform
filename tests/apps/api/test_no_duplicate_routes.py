"""Two routers on one method and path: the first one registered answers and the other is silently dead."""
from collections import Counter

from apps.api.main import app


# Known and not yet resolved: two vault upload handlers. Do not add to this list.
KNOWN = {("POST", "/v1/cts/vault/upload/{vault_type}")}


def test_no_method_and_path_is_served_twice():
    seen = Counter((method, route.path) for route in app.routes
                   for method in (getattr(route, "methods", None) or ()) if method != "HEAD")
    assert sorted(key for key, count in seen.items() if count > 1 and key not in KNOWN) == []
