"""Fails the build when a route is missing its server-side role guard.

Point `build_app()` at the real, fully assembled application after integration so that
every teammate's routes are checked too.
"""

import unittest

from fastapi.routing import APIRoute

from flow_support import build_app
from app.security.permissions import ALL_ROLES, ENDPOINT_ROLES

# Routes that are authenticated by something other than a user session + role.
DEVICE_AUTH_OPERATIONS = frozenset({"gps.ingest"})
SESSION_GUARDS = {"get_current_account", "get_authenticated_context"}
ROLE_GUARD = "role_guard"


def iter_api_routes(routes):
    """Yield every APIRoute, for both flat and nested route trees (FastAPI versions differ)."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):
            yield from iter_api_routes(route.original_router.routes)
        elif hasattr(route, "routes"):
            yield from iter_api_routes(route.routes)


def dependency_names(dependant):
    names = {getattr(dependant.call, "__name__", "")}
    for child in dependant.dependencies:
        names |= dependency_names(child)
    return names


class RouteGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.routes = list(iter_api_routes(build_app().routes))

    def test_routes_were_found(self) -> None:
        self.assertGreaterEqual(len(self.routes), 10)

    def test_every_route_has_a_policy_or_is_a_listed_device_route(self) -> None:
        unknown = [
            f"{sorted(r.methods)} {r.path} ({r.operation_id})"
            for r in self.routes
            if r.operation_id not in ENDPOINT_ROLES
            and r.operation_id not in DEVICE_AUTH_OPERATIONS
        ]
        self.assertEqual(unknown, [], "Add operation_id=... matching frontend/openapi.json")

    def test_protected_routes_have_the_right_guard_and_public_routes_have_none(self) -> None:
        problems = []
        for route in self.routes:
            if route.operation_id in DEVICE_AUTH_OPERATIONS:
                continue
            roles = ENDPOINT_ROLES[route.operation_id]
            names = dependency_names(route.dependant)
            if not roles:
                if names & (SESSION_GUARDS | {ROLE_GUARD}):
                    problems.append(f"{route.operation_id}: public route demands a session")
            elif frozenset(roles) == ALL_ROLES:
                if not names & (SESSION_GUARDS | {ROLE_GUARD}):
                    problems.append(f"{route.operation_id}: no session check")
            elif ROLE_GUARD not in names:
                problems.append(f"{route.operation_id}: missing require_operation(...)")
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()