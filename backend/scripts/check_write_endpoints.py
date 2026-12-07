"""List every write endpoint (POST, PUT, PATCH, DELETE) and check it requires X-Reviewer (Part 15).

A route passes when routers.deps.reviewer_name is anywhere in its dependency tree
(a `reviewer: Reviewer` parameter or `dependencies=RequireReviewer`). Exits 1 if any
write route is missing it.

    cd backend && python scripts/check_write_endpoints.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.routing import APIRoute  # noqa: E402

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _depends_on(dependant, target) -> bool:
    return any(d.call is target or _depends_on(d, target) for d in dependant.dependencies)


def _routes(app):
    """(full path, APIRoute) for every API route. FastAPI 0.165 wraps included routers,
    so app.routes alone does not list them; iter_route_contexts flattens them."""
    from fastapi import routing

    if hasattr(routing, "iter_route_contexts"):
        for ctx in routing.iter_route_contexts(app.routes):
            if isinstance(ctx.route, APIRoute):
                yield ctx.path, ctx.route
    else:
        for route in app.routes:
            if isinstance(route, APIRoute):
                yield route.path, route


def write_endpoints(app=None) -> list[dict]:
    """[{method, path, name, requires_reviewer}] for every write route, sorted by path."""
    if app is None:
        from main import app
    from routers.deps import reviewer_name

    rows = []
    for path, route in _routes(app):
        for method in sorted(set(route.methods) & WRITE_METHODS):
            rows.append({"method": method, "path": path, "name": route.name,
                         "requires_reviewer": _depends_on(route.dependant, reviewer_name)})
    return sorted(rows, key=lambda r: (r["path"], r["method"]))


def main() -> int:
    rows = write_endpoints()
    width = max(len(r["path"]) for r in rows)
    for r in rows:
        mark = "ok     " if r["requires_reviewer"] else "MISSING"
        print(f"{mark}  {r['method']:<6} {r['path']:<{width}}  {r['name']}")
    missing = [r for r in rows if not r["requires_reviewer"]]
    print(f"\n{len(rows)} write endpoints, {len(rows) - len(missing)} require X-Reviewer, {len(missing)} missing")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
