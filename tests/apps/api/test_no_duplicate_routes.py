"""Two routers on one method and path: the first one registered answers and the other is silently dead."""
from collections import Counter

from apps.api.main import app


def test_no_method_and_path_is_served_twice():
    seen = Counter((method, route.path) for route in app.routes
                   for method in (getattr(route, "methods", None) or ()) if method != "HEAD")
    assert sorted(key for key, count in seen.items() if count > 1) == []
