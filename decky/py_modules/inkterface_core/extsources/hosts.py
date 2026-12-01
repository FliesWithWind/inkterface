"""One way to read the host of an address, used by everything that cares where a saved secret goes: the pin stored when the
user confirms, the host the install / upgrade card shows, and the host checked just before a request. They all call
`host_of_url`, and the request itself is made to the address `with_host` rebuilds from the same value, so what was pinned,
what was shown and what is connected to cannot differ (the fetch used to decode `%68` in a host that the pin kept raw).

Fail closed: a host that does not normalise raises HostError and nothing is sent. The messages never contain the address.
Standard library only.
"""
from __future__ import annotations

import ipaddress
import re
import urllib.parse

MAX_HOST = 253
_FORBIDDEN = re.compile(r"[\x00-\x20\x7f:/?#@\[\]\\%]")          # after decoding: nothing that changes how an address is split
_NUMERIC = re.compile(r"(0x[0-9a-f]+|[0-9]+)(\.(0x[0-9a-f]+|[0-9]+))*")   # looks like an IPv4 address in some notation


class HostError(ValueError):
    """The address has no host this plugin will send a saved value to."""


def normalise_host(raw: str) -> str:
    """The one spelling of a host: percent-decoded, IDNA (punycode), lower case, no trailing dot; IPv6 without brackets, compressed.

    Raises HostError for an empty host, anything that is not a plain host name or address after decoding (a decoded `:`, `/`, `@`,
    `%`, space or control character), a bad IDNA label, and an IPv4 address written in a non-canonical way (`0x7f.1`, `2130706433`)."""
    if not isinstance(raw, str) or not raw:
        raise HostError("the address has no host")
    if raw.startswith("["):
        if not raw.endswith("]"):
            raise HostError("the host is not valid")
        try:
            inner = urllib.parse.unquote(raw[1:-1], errors="strict")
            if "%" in inner:                                    # a zone id (fe80::1%eth0): only meaningful on this machine
                raise ValueError
            return ipaddress.IPv6Address(inner).compressed
        except (ValueError, UnicodeDecodeError):
            raise HostError("the host is not a valid IPv6 address") from None
    try:
        host = urllib.parse.unquote(raw, errors="strict")
    except UnicodeDecodeError:
        raise HostError("the host is not valid text") from None
    if not host or _FORBIDDEN.search(host):
        raise HostError("the host is not a plain host name or address")
    try:
        host = host.encode("idna").decode("ascii")             # lower-cases and folds width variants; raises for a bad label
    except UnicodeError:
        raise HostError("the host is not a valid internationalised name") from None
    host = host.lower()
    for label in host.split("."):                               # the idna codec lets "xn--" and non-canonical punycode through
        if label.startswith("xn--"):
            try:
                decoded = label[4:].encode("ascii").decode("punycode")
                if not label[4:] or decoded.isascii() or decoded.encode("punycode").decode("ascii") != label[4:]:
                    raise ValueError
            except (UnicodeError, ValueError):
                raise HostError("the host has an invalid internationalised label") from None
    if host.endswith("."):
        host = host[:-1]
    if not host or len(host) > MAX_HOST or ".." in host or host.startswith("."):
        raise HostError("the host is not a valid name")
    if _NUMERIC.fullmatch(host):
        try:
            return str(ipaddress.IPv4Address(host))             # canonical dotted decimal only
        except ValueError:
            raise HostError("the host is a number in a notation that is not accepted") from None
    return host


def _split(url: str) -> tuple[str, str, str]:
    """(scheme, raw host as written, port part with ':' or '') of an https address. An address with a user name or password
    (`user@host`, `a@b`, `a\\@b`) is refused: no source can use one, and refusing it means the host that is read is the host that is
    connected to, with nothing in front of it that a resolver or a proxy might read differently."""
    try:
        parts = urllib.parse.urlsplit(url)
        netloc = parts.netloc
    except ValueError:
        raise HostError("the address is not valid") from None
    if parts.scheme.lower() != "https":
        raise HostError("the address must start with https://")
    if "@" in netloc:
        raise HostError("the address must not contain a user name or password")
    hostport = netloc
    if hostport.startswith("["):
        end = hostport.find("]")
        if end < 0:
            raise HostError("the host is not valid")
        host, port = hostport[:end + 1], hostport[end + 1:]
    else:
        host, colon, port = hostport.partition(":")
        port = colon + port
    if port and not re.fullmatch(r":[0-9]{1,5}", port):
        raise HostError("the port is not valid")
    return parts.scheme, host, port


def host_of_url(url: str) -> str:
    """The normalised host of an https address (the port is ignored; an address with userinfo is refused). Raises HostError."""
    return normalise_host(_split(url)[1])


def with_host(url: str, host: str) -> str:
    """`url` with its host replaced by the already normalised `host`, so the connection goes to exactly that name."""
    parts = urllib.parse.urlsplit(url)
    _, _, port = _split(url)                                   # (raises for userinfo: nothing precedes the host in the result)
    shown = f"[{host}]" if ":" in host else host
    return urllib.parse.urlunsplit((parts.scheme, f"{shown}{port}", parts.path, parts.query, parts.fragment))
