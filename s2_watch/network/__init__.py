"""The S2 Watch network: S2 Watch's own server for messages between its users.

Off until the operator turns it on (Configuration → S2 Watch Network…). Each computer makes
its own keys; the administrator approves each member; messages are encrypted end to end, so
the server (and its administrator) can't read them.
"""


def available() -> bool:
    """True when the encryption library is installed (S2 Watch's installer installs it)."""
    try:
        import cryptography  # noqa: F401
    except ImportError:
        return False
    return True
