"""In-process guard that refuses internet sockets.

The guard covers this interpreter only. It is not a host firewall, and it
does not see a native extension that issues its own system calls. Local
AF_UNIX sockets stay available. When no market call is attempted, the
success rate is not_applicable rather than 100%.
"""

from __future__ import annotations

import socket

from research.errors import ResearchError

_INSTALLED = False
_BLOCKED = 0
_ORIGINAL = {}


class NetworkDisabled(ResearchError):
    def __init__(self, message):
        super().__init__("NetworkDisabled", message)


def blocked_attempts():
    return _BLOCKED


def scope():
    return {
        "installed": _INSTALLED,
        "in_process_only": True,
        "blocks": ["AF_INET", "AF_INET6", "socket.connect", "create_connection", "getaddrinfo"],
        "does_not_cover": [
            "host_firewall",
            "other_os_processes",
            "AF_UNIX",
            "native_extensions_bypassing_the_socket_module",
        ],
        "blocked_attempts": _BLOCKED,
        "market_call_success_rate": "not_applicable",
    }


def install_network_guard():
    global _INSTALLED
    if _INSTALLED:
        return
    original_socket = socket.socket
    original_create = socket.create_connection
    original_getaddrinfo = socket.getaddrinfo
    _ORIGINAL["socket"] = original_socket
    _ORIGINAL["create_connection"] = original_create
    _ORIGINAL["getaddrinfo"] = original_getaddrinfo

    def _deny(message):
        global _BLOCKED
        _BLOCKED += 1
        raise NetworkDisabled(message)

    class GuardedSocket(original_socket):
        def __init__(self, family=-1, type=-1, proto=-1, fileno=None):
            if fileno is None and family in (socket.AF_INET, socket.AF_INET6):
                _deny("internet sockets are blocked by the offline research guard")
            super().__init__(family, type, proto, fileno)

        def connect(self, address):
            if _inet_address(address):
                _deny("connect to an IP endpoint is blocked by the offline research guard")
            return super().connect(address)

        def connect_ex(self, address):
            if _inet_address(address):
                _deny("connect_ex to an IP endpoint is blocked by the offline research guard")
            return super().connect_ex(address)

    def guarded_create_connection(*_args, **_kwargs):
        _deny("socket.create_connection is blocked by the offline research guard")

    def guarded_getaddrinfo(*_args, **_kwargs):
        _deny("socket.getaddrinfo is blocked by the offline research guard")

    socket.socket = GuardedSocket
    socket.create_connection = guarded_create_connection
    socket.getaddrinfo = guarded_getaddrinfo
    _INSTALLED = True


def uninstall_network_guard():
    """Restore socket constructors. Tests use this so later cases stay isolated."""

    global _INSTALLED
    if not _INSTALLED:
        return
    socket.socket = _ORIGINAL["socket"]
    socket.create_connection = _ORIGINAL["create_connection"]
    socket.getaddrinfo = _ORIGINAL["getaddrinfo"]
    _INSTALLED = False


def _inet_address(address):
    if isinstance(address, tuple) and address:
        host = address[0]
        if isinstance(host, str) and host.startswith("/"):
            return False
        return True
    return False
