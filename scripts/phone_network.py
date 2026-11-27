"""Find the computer's address for same-network phone attendance."""
import ipaddress
import socket


def usable_lan_ip(value):
    try:
        address = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError:
        return False
    return address.is_private and not (address.is_loopback or address.is_unspecified or address.is_link_local)


def detect_lan_ip():
    candidates = []
    try:
        # UDP connect selects the local interface from the routing table; it
        # does not send data or contact an external service.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
            connection.settimeout(1)
            connection.connect(("192.0.2.1", 9))
            candidates.append(connection.getsockname()[0])
    except OSError:
        pass
    try:
        candidates.extend(item[4][0] for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    for address in candidates:
        if usable_lan_ip(address):
            return address
    raise RuntimeError("No local Wi-Fi/Ethernet IPv4 address found. Connect this computer to your phone's Wi-Fi, then try again.")
