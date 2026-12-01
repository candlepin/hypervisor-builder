import re


def first_ipv4(text):
    """Return the first IPv4 address in the text.

    Guest-IP discovery output (virsh domifaddr, Get-VMNetworkAdapter)
    lists the addresses the management plane knows in its own order,
    which may put the guest's loopback, link-local or IPv6 addresses
    first; the address callers need is the first real IPv4. domifaddr
    reports addresses with a CIDR prefix, which the pattern ignores.

    Loopback (127.0.0.0/8) and IPv4 link-local (169.254.0.0/16) are
    skipped alongside IPv6, which the dotted-quad shape never matches.

    Deliberately unfiltered: octets are shape-checked (1-3 digits),
    not range-validated, so an out-of-range quad or an in-range
    dotted-quad-shaped token (a "6.2.0.11"-style version) could match.
    The inputs are the management plane's own structured replies,
    where the only dotted-quad-shaped tokens are real addresses, so
    octet-range validation would add parsing without changing the
    outcome on them.
    """
    for address in re.findall(r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}", text):
        if not address.startswith(("127.", "169.254.")):
            return address
    return None
