"""Offline PostgreSQL configuration validation; diagnostics never include values."""
from ipaddress import ip_address
from pathlib import PurePosixPath, PureWindowsPath
import re


def validate_external_hosts(value):
    if not isinstance(value, str) or not value:
        raise ValueError("Production PostgreSQL requires explicit external TCP hosts.")
    for entry in value.split(","):
        if "%" in entry:
            raise ValueError("Production PostgreSQL does not accept scoped IP addresses.")
        host = entry.strip().lower()
        if host.endswith("."):
            host = host[:-1]  # A single DNS root dot is valid; repeated dots are not.
        try:
            address = ip_address(host)
        except ValueError:
            labels = host.split(".")
            if (len(labels) < 2 or len(host) > 253 or host.replace(".", "").isdecimal()
                    or not re.fullmatch(r"[a-z][a-z0-9-]*", labels[-1])
                    or host.endswith((".localhost", ".local", ".localdomain", ".internal"))
                    or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)):
                raise ValueError("Production PostgreSQL requires valid external DNS hosts or global IP addresses.") from None
        else:
            if (not address.is_global or address.is_multicast or address.is_reserved
                    or getattr(address, "ipv4_mapped", None)):
                raise ValueError("Production PostgreSQL cannot use local, private or reserved IP addresses.")


def validate_production_database(db):
    if db.get("ENGINE") != "django.db.backends.postgresql":
        raise ValueError("Production requires the PostgreSQL database backend.")
    for key in ("NAME", "USER", "PASSWORD", "HOST"):
        value = db.get(key)
        if not isinstance(value, str) or not value.strip() or value.strip().startswith("<") or "\x00" in value:
            raise ValueError("Production PostgreSQL requires non-placeholder database credentials and host.")
    if "=" in db["NAME"] or "://" in db["NAME"]:
        raise ValueError("Supply a database name, not a connection string.")
    validate_external_hosts(db["HOST"])
    port = str(db.get("PORT", ""))
    if not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise ValueError("Production PostgreSQL port must be an integer between 1 and 65535.")
    options = db.get("OPTIONS", {})
    if options.get("sslmode") != "verify-full" or options.get("gssencmode") != "disable":
        raise ValueError("Production PostgreSQL requires certificate-verified TLS without GSS substitution.")
    ca = options.get("sslrootcert")
    if ca and (not isinstance(ca, str) or "\x00" in ca or ca.startswith("<") or not (
            ca == "system" or PurePosixPath(ca).is_absolute() or PureWindowsPath(ca).is_absolute())):
        raise ValueError("Production PostgreSQL CA must use an absolute bundle path or system trust.")
