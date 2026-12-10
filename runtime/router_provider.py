"""Provider IDs exported by Router 1.x and 2.x through AstrBot."""

import re


ROUTER_PROVIDER = "MultiApiRouterProvider"
_ROUTER_ID = re.compile(
    r"multi_api_router:(?:(?P<legacy>upstream_[1-9][0-9]*)"
    r"|(?P<group>group_[1-9][0-9]*)|(?P<standalone>api_[A-Za-z0-9_-]+))"
)


def router_id_kind(identifier):
    if not isinstance(identifier, str):
        return None
    match = _ROUTER_ID.fullmatch(identifier)
    return match.lastgroup if match else None


def router_provider_kind(provider, identifier):
    return router_id_kind(identifier) if type(provider).__name__ == ROUTER_PROVIDER else None
