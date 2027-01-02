"""What every API route demands before it runs.

The checks live on the routes as dependencies. This table is their written
record: a new or changed route fails here until its access level is stated.
"""
from fastapi.routing import APIRoute

from api.dependencies import verify_api_key, verify_csrf_token
from app import app
from core.rbac_manager import Role

# Reachable without an API key
PUBLIC = {"GET /", "GET /api", "GET /health", "GET /dev/api-key", "GET /docs", "GET /redoc"}

# State-changing, but open to every valid key and without a CSRF token:
# queries change no stored state of their own (memory writes have their own
# policy dependency), and the token endpoint is where the CSRF token comes from.
KEY_ONLY_WRITES = {
    "POST /query", "POST /query-adaptive", "POST /osint/query", "POST /osint/company",
    "POST /osint/company/history", "POST /csrf-token",
}

# A principal manages its own keys without a role. The handlers check ownership,
# and may keep its own browser signed in.
OWN_KEY_WRITES = {
    "POST /admin/api-keys/rotate", "DELETE /admin/api-keys/revoke/{key_id}", "POST /webui/login", "DELETE /webui/login",
}
OWN_KEY_READS = {"GET /admin/api-keys/list", "GET /admin/roles/me"}

# Readable by every valid key although the prefix is otherwise admin-only
WEBUI_READS = {"GET /webui/state", "GET /webui/system", "GET /webui/osint-terms"}

ADMIN_PREFIXES = ("/admin/", "/config", "/documents", "/webui/", "/plugins/", "/cache/clear")
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _dependencies(dependant):
    for sub in dependant.dependencies:
        yield sub.call
        yield from _dependencies(sub)


def _routes():
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        calls = list(_dependencies(route.dependant))
        roles = [call.required_role for call in calls if hasattr(call, "required_role")]
        for method in route.methods:
            yield f"{method} {route.path}", method, route.path, calls, roles


def test_only_listed_routes_work_without_a_key():
    public = {name for name, _, _, calls, _ in _routes() if verify_api_key not in calls}
    assert public <= PUBLIC


def test_writes_need_a_role_and_a_csrf_token():
    for name, method, _, calls, roles in _routes():
        if method not in WRITE_METHODS or name in KEY_ONLY_WRITES:
            continue
        assert verify_csrf_token in calls, name
        if name in OWN_KEY_WRITES:
            assert not roles, name
        else:
            assert roles and all(role >= Role.USER for role in roles), name


def test_administration_needs_the_admin_role():
    exceptions = OWN_KEY_WRITES | OWN_KEY_READS | WEBUI_READS
    checked = 0
    for name, _, path, _, roles in _routes():
        if not path.startswith(ADMIN_PREFIXES) or name in exceptions:
            continue
        assert roles == [Role.ADMIN], name
        checked += 1
    assert checked >= 20  # the rule must not pass by matching nothing


def test_the_exceptions_still_exist():
    names = {name for name, *_ in _routes()}
    listed = KEY_ONLY_WRITES | OWN_KEY_WRITES | OWN_KEY_READS | WEBUI_READS
    assert listed <= names
    for name, _, _, calls, roles in _routes():
        if name in listed:
            assert verify_api_key in calls and not roles, name
