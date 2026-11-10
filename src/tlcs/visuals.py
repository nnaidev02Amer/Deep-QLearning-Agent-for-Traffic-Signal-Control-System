"""Cosmetic helpers for SUMO-GUI: mirror the *real* signal state onto the drawn signal heads.

The signal-head polygons are created by simulation/build_visuals.py (ids ``sig_<ARM>_<head>_<lamp>``).
Their colours are derived from ``traci.trafficlight.getRedYellowGreenState`` so what is shown
always equals what the DQN agent selected. This has no effect on the simulation itself.
"""

import traci

from tlcs.constants import TRAFFIC_LIGHT_ID

# Link index blocks in the 20-char signal state: N, E, S, W with 5 links each
# (right, straight, straight, straight, left) - see environment.net.xml.
ARM_BLOCKS = {"N": 0, "E": 5, "S": 10, "W": 15}

LAMP_ON = {"r": "255,40,40", "y": "255,200,0", "g": "40,230,90"}
LAMP_OFF = {"r": "70,18,18", "y": "70,60,10", "g": "12,60,24"}


def head_colors(state: str) -> dict[str, str]:
    """Return ``{polygon_id: "r,g,b"}`` for every signal lamp given a signal state string."""
    colors: dict[str, str] = {}
    for arm, base in ARM_BLOCKS.items():
        for head, idx in (("through", base + 1), ("left", base + 4)):
            active = "r"
            if state[idx] in "Gg":
                active = "g"
            elif state[idx] in "Yy":
                active = "y"
            for lamp in "ryg":
                colors[f"sig_{arm}_{head}_{lamp}"] = (LAMP_ON if lamp == active else LAMP_OFF)[lamp]
    return colors


def update_signal_heads(last_state: list[str | None]) -> None:
    """Repaint signal lamps in the GUI when the signal state changed.

    Args:
        last_state: Single-item list used as a cache so polygons are only touched on change.
    """
    state = traci.trafficlight.getRedYellowGreenState(TRAFFIC_LIGHT_ID)
    if state == last_state[0]:
        return
    last_state[0] = state
    for poly_id, color in head_colors(state).items():
        r, g, b = (int(c) for c in color.split(","))
        traci.polygon.setColor(poly_id, (r, g, b, 255))
