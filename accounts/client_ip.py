"""Authentication attribution only; never mutate REMOTE_ADDR or trust scheme headers."""
from ipaddress import ip_address, ip_network

from django.core.exceptions import ImproperlyConfigured


def proxy_networks(cidrs):
    try:
        if isinstance(cidrs, str) or any(not isinstance(value, str) or "%" in value for value in cidrs):
            raise ValueError
        networks = tuple(ip_network(value, strict=True) for value in cidrs)
        if any(net.prefixlen == 0 or (net.version == 6 and
                net.overlaps(ip_network("::ffff:0:0/96"))) for net in networks):
            raise ValueError
        return networks
    except (ValueError, TypeError):
        raise ImproperlyConfigured("Trusted proxy CIDRs must be explicit canonical networks, excluding universal or IPv4-mapped ranges.") from None


def address(value):
    if not isinstance(value, str) or "%" in value:
        raise ValueError
    parsed = ip_address(value.strip())
    return parsed.ipv4_mapped if parsed.version == 6 and parsed.ipv4_mapped else parsed


def client_ip(request):
    """Return a canonical IP or None (deny), with a bounded right-to-left walk."""
    from django.conf import settings
    try:
        peer = address(request.META.get("REMOTE_ADDR"))
    except ValueError:
        return None
    if not settings.TRUST_PROXY_CLIENT_IP:
        return str(peer)
    networks = proxy_networks(settings.TRUSTED_PROXY_CIDRS)
    if not networks:
        raise ImproperlyConfigured("Client-IP forwarding requires explicit trusted proxy CIDRs.")

    def trusted(ip):
        return any(ip.version == net.version and ip in net for net in networks)

    if not trusted(peer):
        return str(peer)  # Untrusted peers cannot supply authoritative forwarding data.
    header = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if not isinstance(header, str) or not header or len(header) > 2048:
        return None
    parts = header.split(",")
    if len(parts) > 20:
        return None
    try:
        chain = [address(value) for value in parts]
    except ValueError:
        return None
    for candidate in reversed(chain):
        if not trusted(candidate):
            return str(candidate)
    return None  # An all-trusted chain has no independently attributable client.
