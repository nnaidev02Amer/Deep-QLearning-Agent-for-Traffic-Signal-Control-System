"""Generate purely cosmetic SUMO decor (simulation/visuals.add.xml + viewsettings.xml).

The road network (environment.net.xml) is NOT touched: lane ids, geometry, signal phases and
therefore the DQN state mapping stay identical. Everything here is drawn as SUMO polygons that
sit on/around the existing lanes and have no influence on vehicle behaviour.

Geometry facts taken from environment.net.xml:
  * every arm has 4 incoming + 4 outgoing lanes, 3.2 m wide, road half-width 12.8 m
  * the junction square is +-16.8 m, stop lines are at 16.8 m from the centre
  * incoming lane i of the west arm sits at y = -(1.6 + 3.2 * (3 - i)); the other arms are the
    west arm rotated clockwise by 90 degrees each (N, E, S).

Signal heads are polygons whose colour is refreshed from the real TraCI signal state by
tlcs.visuals.update_signal_heads(); the ids defined here ("sig_<ARM>_<through|left>_<lamp>")
must match that module.

Usage: python simulation/build_visuals.py
"""

import math
import random
from pathlib import Path

OUT = Path(__file__).resolve().parents[0]

LANE_W = 3.2
HALF_ROAD = 12.8
STOP = 16.8
FAR = 750.0
SIDEWALK = 3.5

ARMS = ["W", "N", "E", "S"]  # rotation k = 0..3 (clockwise quarter turns)

# ---- palette ---------------------------------------------------------------------------------
GRASS = "70,125,70"
GRASS_DARK = "56,108,60"
SIDEWALK_C = "176,176,170"
CURB_C = "205,205,200"
PLAZA = "150,150,148"
WHITE = "245,245,245"
YELLOW = "238,190,40"
ASPHALT_PATCH = "58,61,66"

polys: list[str] = []
counter = {"n": 0}


def _fmt(pts: list[tuple[float, float]]) -> str:
    return " ".join(f"{x:.2f},{y:.2f}" for x, y in pts)


def add_poly(shape, color, layer, ptype="decor", fill=True, pid=None):
    counter["n"] += 1
    pid = pid or f"{ptype}_{counter['n']}"
    polys.append(
        f'    <poly id="{pid}" type="{ptype}" color="{color}" fill="{int(fill)}" '
        f'layer="{layer}" shape="{_fmt(shape)}"/>'
    )


def rot(pt, k):
    """Rotate clockwise by k quarter turns (W -> N -> E -> S)."""
    x, y = pt
    for _ in range(k % 4):
        x, y = y, -x
    return (x, y)


def arm_rect(k, d0, d1, l0, l1):
    """Rectangle in west-arm frame: d = distance from centre (outwards), l = lateral (y)."""
    pts = [(-d0, l0), (-d1, l0), (-d1, l1), (-d0, l1)]
    return [rot(p, k) for p in pts]


def lane_y(i):
    """Lateral position (west frame) of incoming lane i."""
    return -(1.6 + LANE_W * (3 - i))


def circle(cx, cy, r, n=14):
    return [(cx + r * math.cos(2 * math.pi * a / n), cy + r * math.sin(2 * math.pi * a / n))
            for a in range(n)]


# ---- ground ----------------------------------------------------------------------------------
def ground():
    big = 900
    add_poly([(-big, -big), (big, -big), (big, big), (-big, big)], GRASS, -6, "grass")
    # darker mowed stripes for texture
    for i in range(-8, 8):
        if i % 2 == 0:
            add_poly([(-big, i * 100), (big, i * 100), (big, i * 100 + 50), (-big, i * 100 + 50)],
                     GRASS_DARK, -5, "grass")


def sidewalks():
    for k in range(4):
        for side in (+1, -1):
            l0, l1 = (HALF_ROAD, HALF_ROAD + SIDEWALK) if side > 0 else (-HALF_ROAD - SIDEWALK, -HALF_ROAD)
            add_poly(arm_rect(k, 12.0, 400, l0, l1), SIDEWALK_C, -3, "sidewalk")
            # bright curb line
            c0, c1 = (HALF_ROAD, HALF_ROAD + 0.35) if side > 0 else (-HALF_ROAD - 0.35, -HALF_ROAD)
            add_poly(arm_rect(k, 12.0, 400, c0, c1), CURB_C, -2, "curb")
    # corner pads (square pavement at the four corners, under the rounded junction)
    c = HALF_ROAD + SIDEWALK
    for sx in (1, -1):
        for sy in (1, -1):
            add_poly([(sx * 11.0, sy * 11.0), (sx * c, sy * 11.0), (sx * c, sy * c), (sx * 11.0, sy * c)],
                     SIDEWALK_C, -3, "sidewalk")


def junction_patch():
    """Re-paint the junction polygon (read from the net) in asphalt so crosswalks show on top."""
    import re
    net = (OUT / "environment.net.xml").read_text(encoding="utf-8")
    m = re.search(r'<junction id="TL"[^>]*?shape="([^"]+)"', net)
    pts = [tuple(map(float, p.split(","))) for p in m.group(1).split()]
    add_poly(pts, ASPHALT_PATCH, 1, "junction_surface")


# ---- road markings ---------------------------------------------------------------------------
def road_markings():
    for k in range(4):
        # double yellow centre line (outgoing/incoming separator)
        for y0, y1 in ((-0.28, -0.14), (0.14, 0.28)):
            add_poly(arm_rect(k, STOP + 0.8, 400, y0, y1), YELLOW, 2, "marking")
        # white edge lines
        for y0, y1 in ((HALF_ROAD - 0.35, HALF_ROAD - 0.2), (-HALF_ROAD + 0.2, -HALF_ROAD + 0.35)):
            add_poly(arm_rect(k, STOP + 0.8, 400, y0, y1), WHITE, 2, "marking")
        # solid white lane separators close to the stop line (no lane change zone), dashed beyond
        for i in range(3):
            y = lane_y(i) + LANE_W / 2  # border between lane i and i+1 (incoming)
            add_poly(arm_rect(k, STOP + 0.8, STOP + 30, y - 0.08, y + 0.08), WHITE, 2, "marking")
            d = STOP + 36
            while d < 200:
                add_poly(arm_rect(k, d, d + 3, y - 0.08, y + 0.08), WHITE, 2, "marking")
                d += 9
            # outgoing side
            y2 = -y
            d = STOP + 4
            while d < 200:
                add_poly(arm_rect(k, d, d + 3, y2 - 0.08, y2 + 0.08), WHITE, 2, "marking")
                d += 9
        # stop line across the 4 incoming lanes
        add_poly(arm_rect(k, STOP + 0.9, STOP + 1.6, -HALF_ROAD + 0.35, -0.3), WHITE, 3, "stopline")
        # zebra crossing inside the junction mouth (across incoming + outgoing lanes)
        y = -HALF_ROAD + 0.9
        while y < HALF_ROAD - 0.6:
            add_poly(arm_rect(k, STOP - 4.0, STOP - 0.8, y, y + 0.9), WHITE, 3, "crosswalk")
            y += 1.8
        # lane-use arrows (W frame): lane 0 straight+right, lanes 1-2 straight, lane 3 left
        for i in range(4):
            arrow(k, i, 26.0)
            arrow(k, i, 62.0)


def arrow(k, lane, d):
    """Straight / left / straight+right arrow painted on incoming lane `lane` at distance d."""
    y = lane_y(lane)
    # arrow travels towards the junction => decreasing d; draw in west frame with x=-d
    def P(dd, ll):
        return rot((-dd, y + ll), k)

    shaft_w = 0.18
    head_w = 0.75
    L = 4.2
    d_tail, d_tip = d + L / 2, d - L / 2
    # shaft
    add_poly([P(d_tail, -shaft_w), P(d_tip + 1.3, -shaft_w), P(d_tip + 1.3, shaft_w), P(d_tail, shaft_w)],
             WHITE, 3, "arrow")
    # head
    add_poly([P(d_tip + 1.5, -head_w), P(d_tip, 0), P(d_tip + 1.5, head_w)], WHITE, 3, "arrow")
    if lane == 3:  # left turn: side branch to the left of travel (towards +l in west frame is left)
        add_poly([P(d - 0.2, shaft_w), P(d - 0.2, 1.0), P(d - 1.1, 1.0), P(d - 1.1, shaft_w)],
                 WHITE, 3, "arrow")
        add_poly([P(d - 1.1, 0.35), P(d - 1.1, 1.65), P(d - 2.2, 1.0)], WHITE, 3, "arrow")
    if lane == 0:  # right turn branch
        add_poly([P(d - 0.2, -shaft_w), P(d - 0.2, -1.0), P(d - 1.1, -1.0), P(d - 1.1, -shaft_w)],
                 WHITE, 3, "arrow")


# ---- signal heads, poles, street lights ---------------------------------------------------------
def signals():
    """Per arm: a pole on the right-hand sidewalk with a 'through' and a 'left' head (3 lamps each)."""
    for k, arm in enumerate(ARMS):
        d = STOP + 3.5
        # pole base + arm reaching over the incoming lanes (mast arm), seen from above
        px, py = -d, -(HALF_ROAD + 1.4)
        add_poly([rot(p, k) for p in circle(px, py, 0.45)], "40,40,44", 5, "signal_pole")
        add_poly(arm_rect(k, d - 0.12, d + 0.12, -HALF_ROAD - 1.0, -0.6), "55,55,60", 5, "signal_pole")
        # heads hang from the mast arm: through head above lanes 0-2, left head above lane 3
        for name, ly in (("through", lane_y(1)), ("left", lane_y(3))):
            hx0, hx1 = d - 0.55, d + 0.55
            add_poly(arm_rect(k, hx0, hx1, ly - 1.35, ly + 1.35), "25,25,28", 6, "signal_housing")
            for n, lamp in enumerate(("r", "y", "g")):
                cy = ly - 0.8 + 0.8 * n
                pts = [rot(p, k) for p in circle(-d, cy, 0.32, 10)]
                color = {"r": "120,20,20", "y": "110,90,10", "g": "15,90,25"}[lamp]
                add_poly(pts, color, 7, "signal_lamp", pid=f"sig_{arm}_{name}_{lamp}")


def street_lights():
    for k in range(4):
        for side in (+1, -1):
            off = (HALF_ROAD + SIDEWALK - 0.6) * side
            d = 30.0 if side > 0 else 50.0
            while d < 260:
                pts = [rot(p, k) for p in circle(-d, off, 0.4, 8)]
                add_poly(pts, "35,35,38", 6, "streetlight")
                # warm halo (translucent) + bright lamp
                halo = [rot(p, k) for p in circle(-d, off - side * 1.2, 3.2, 16)]
                add_poly(halo, "255,225,140,32", 4, "streetlight_glow")
                lamp = [rot(p, k) for p in circle(-d, off - side * 0.2, 0.3, 8)]
                add_poly(lamp, "255,235,170", 7, "streetlight_lamp")
                d += 80


# ---- surroundings --------------------------------------------------------------------------------
def surroundings(rng):
    near = HALF_ROAD + SIDEWALK + 2.0  # keep a clear strip next to the sidewalk
    roof_cols = ["170,90,80", "96,120,150", "140,140,150", "180,160,110", "110,130,110", "150,110,140"]
    for sx in (1, -1):
        for sy in (1, -1):
            # paved block area under the buildings
            add_poly([(sx * near, sy * near), (sx * 260, sy * near), (sx * 260, sy * 260), (sx * near, sy * 260)],
                     PLAZA, -4, "plaza")
            x = near + 6
            while x < 240:
                w = rng.uniform(22, 38)
                y = near + 6
                while y < 240:
                    h = rng.uniform(22, 38)
                    if rng.random() < 0.8:
                        roof = rng.choice(roof_cols)
                        h_off = rng.uniform(1.5, 3.5)  # fake extrusion shadow
                        def R(x0, y0, x1, y1):
                            return [(sx * x0, sy * y0), (sx * x1, sy * y0), (sx * x1, sy * y1), (sx * x0, sy * y1)]
                        add_poly(R(x + h_off, y - h_off, x + w + h_off, y + h - h_off), "40,40,45,120", 0, "building_shadow")
                        add_poly(R(x, y, x + w, y + h), "205,200,190", 1, "building")
                        add_poly(R(x + 1.2, y + 1.2, x + w - 1.2, y + h - 1.2), roof, 2, "building_roof")
                        add_poly(R(x + w * 0.35, y + h * 0.35, x + w * 0.65, y + h * 0.65), "90,95,100", 3, "building_unit")
                    else:  # park with trees
                        add_poly([(sx * x, sy * y), (sx * (x + w), sy * y), (sx * (x + w), sy * (y + h)), (sx * x, sy * (y + h))],
                                 "88,150,84", -3, "park")
                        for _ in range(6):
                            tree(sx * rng.uniform(x + 2, x + w - 2), sy * rng.uniform(y + 2, y + h - 2), rng)
                    y += h + rng.uniform(8, 14)
                x += w + rng.uniform(8, 14)
    # street trees along the sidewalks
    for k in range(4):
        for side in (+1, -1):
            off = (HALF_ROAD + SIDEWALK + 1.2) * side
            d = 40.0
            while d < 320:
                px, py = rot((-d, off), k)
                tree(px, py, rng, small=True)
                d += rng.uniform(22, 32)
    # scattered trees on open grass
    for _ in range(120):
        x, y = rng.uniform(-700, 700), rng.uniform(-700, 700)
        if abs(x) < 280 and abs(y) < 280:
            continue
        if abs(x) < 20 or abs(y) < 20:
            continue
        tree(x, y, rng)


def tree(x, y, rng, small=False):
    r = rng.uniform(2.0, 3.0) if small else rng.uniform(3.0, 5.5)
    add_poly(circle(x + 0.7, y - 0.7, r, 10), "30,60,35,110", 8, "tree_shadow")
    add_poly(circle(x, y, r, 10), rng.choice(["38,110,50", "46,125,56", "30,95,48"]), 9, "tree")
    add_poly(circle(x - r * 0.2, y + r * 0.2, r * 0.55, 8), "70,160,80", 9, "tree")


# ---- output files ----------------------------------------------------------------------------------
def write_additional():
    rng = random.Random(7)
    ground()
    sidewalks()
    surroundings(rng)
    street_lights()
    road_markings()
    signals()
    text = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!-- GENERATED by simulation/build_visuals.py - purely cosmetic, does not alter the network -->\n"
        "<additional>\n" + "\n".join(polys) + "\n</additional>\n"
    )
    (OUT / "visuals.add.xml").write_text(text, encoding="utf-8")
    print(f"wrote {len(polys)} polygons -> simulation/visuals.add.xml")


VIEWSETTINGS = """<viewsettings>
    <scheme name="TLCS Professional">
        <opengl antialiase="1" dither="0"/>
        <background backgroundColor="70,125,70" showGrid="0" gridXSize="100.00" gridYSize="100.00"/>
        <edges laneEdgeMode="0" scaleMode="0" laneShowBorders="1" showBikeMarkings="0" showLinkDecals="1"
               showLinkRules="0" showRails="0" hideConnectors="0" widthExaggeration="1.00" minSize="0.00"
               showDirection="0" edgeName_show="0" internalEdgeName_show="0" cwaEdgeName_show="0"
               streetName_show="0">
            <colorScheme name="uniform">
                <entry color="58,61,66" name="road"/>
                <entry color="176,176,170" name="sidewalk"/>
                <entry color="192,66,44" name="bike lane"/>
                <entry color="0,0,0,0" name="green verge"/>
            </colorScheme>
        </edges>
        <vehicles vehicle_showBlinker="1" vehicle_showBrakeLights="1" vehicle_showFrontBlinker="0"
                  vehicle_minSize="1.00" vehicle_exaggeration="1.00" vehicleQuality="2" showBlinker="1"
                  vehicleName_show="0" vehicleValue_show="0">
        </vehicles>
        <junctions junctionMode="0" drawLinkTLIndex="0" drawLinkJunctionIndex="0" drawShape="1"
                   drawCrossingsAndWalkingareas="1" junctionName_show="0" internalJunctionName_show="0"
                   tlsPhaseIndex="0" tlsPhaseName="0" showLane2Lane="0">
            <colorScheme name="uniform">
                <entry color="58,61,66"/>
            </colorScheme>
        </junctions>
        <additionals show="1" />
        <pois show="1" />
        <polys show="1" />
    </scheme>
</viewsettings>
"""


def main():
    write_additional()
    (OUT / "viewsettings.xml").write_text(VIEWSETTINGS, encoding="utf-8")
    print("wrote simulation/viewsettings.xml")


if __name__ == "__main__":
    main()
