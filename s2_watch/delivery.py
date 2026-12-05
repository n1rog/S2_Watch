"""How a radio-network message reached this station: heard on the air by its own rig, or passed
on by a network's server (Commstat's server, MAGNET's backbone).

Commstat and MagCommstat both say so with every message. Commstat's ``source`` column (its own
"Received via"): 1 heard through JS8Call, 2 from the server (the sender also transmitted it),
3 from the server only, 0 saved and never sent. MagCommstat's ``rig_name`` is the JS8Call rig
that heard it, or "BACKBONE" for the backbone; rows saved before it kept a rig name fall back
on the backbone's ``global_id`` (from the backbone) and the frequency (heard on the air).

A frequency alone proves nothing: a server copy carries the frequency its sender used.
The adapters store the result as ``fields["path"]`` ("air", "server", "backbone") and the
rig's name as ``fields["rig"]``. OSINT feeds are not radio traffic and are never labelled.
"""

from __future__ import annotations

AIR, SERVER, BACKBONE = "air", "server", "backbone"
ALWAYS_ON_AIR = {"JS8Call", "JS8SuperSpotter", "VarAC"}     # read from the radio software itself
ALWAYS_ONLINE = {"APRS"}                                    # APRS-IS, the internet feed of APRS
NETWORK_NAMES = {SERVER: "server", BACKBONE: "backbone"}


def commstat_path(source) -> str:
    """Commstat's ``source`` code as a path ("" for a draft or an unknown code)."""
    try:
        code = int(source)
    except (TypeError, ValueError):
        return ""
    return {1: AIR, 2: SERVER, 3: SERVER}.get(code, "")


def magcommstat_path(rig: str | None, global_id=None, freq=None) -> str:
    rig = (rig or "").strip()
    if rig.upper() == "BACKBONE":
        return BACKBONE
    if rig:
        return AIR
    try:
        if int(global_id or 0) > 0:
            return BACKBONE
    except (TypeError, ValueError):
        pass
    try:
        if float(freq or 0) > 0:
            return AIR
    except (TypeError, ValueError):
        pass
    return ""


def path_of(message) -> str:
    """"air", "server", "backbone", "online" (APRS-IS) or "" when unknown (FLMSG, older copies)."""
    application = message.source_application
    if application in ALWAYS_ON_AIR:
        return AIR
    if application in ALWAYS_ONLINE:
        return "online"
    if application == "OSINT":
        return ""
    path = message.fields.get("path", "")
    if path:
        return path
    if application == "MagCommstat":         # saved before 0.66.4: its rig name is enough
        return magcommstat_path(message.fields.get("rig"))
    return ""


def on_air(message) -> bool:
    return path_of(message) == AIR


def label(message) -> str:
    """The application and how the copy came: "Commstat (server)", "MagCommstat (IC-705)",
    "MagCommstat (backbone)"; the application alone when that is all it can be or is unknown."""
    application = message.source_application
    path = path_of(message)
    if application in ALWAYS_ON_AIR or application in ALWAYS_ONLINE or not path:
        return application
    if path == AIR:
        rig = (message.fields.get("rig") or "").strip()
        return f"{application} ({rig if rig and rig.upper() != 'BACKBONE' else 'on air'})"
    return f"{application} ({NETWORK_NAMES.get(path, path)})"


DESCRIPTIONS = {AIR: "heard on the air by your station", SERVER: "from the Commstat server",
                BACKBONE: "from the MAGNET backbone", "online": "from APRS-IS (internet)"}


def describe(message) -> str:
    """"heard on the air by your station (IC-705)", "from the Commstat server", or ""."""
    path = path_of(message)
    text = DESCRIPTIONS.get(path, "")
    rig = (message.fields.get("rig") or "").strip()
    if path == AIR and rig and rig.upper() != "BACKBONE":
        text += f" ({rig})"
    if path == SERVER and message.fields.get("server_only") == "1":
        text += ", sent to the server only (never transmitted)"
    return text
