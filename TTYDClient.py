import asyncio
import json
import pkgutil
import struct
import subprocess
import traceback
import typing


import settings

import Patch
import Utils
from CommonClient import ClientCommandProcessor, CommonContext, get_base_parser, gui_enabled, logger, server_loop
from MultiServer import mark_raw
import dolphin_memory_engine as dolphin

from NetUtils import NetworkItem, ClientStatus
from .Data import location_gsw_info, location_to_unit
from .Locations import location_table as TTYD_LOCATION_TABLE
from .Items import items_by_id
from . import StateLogic

RECEIVED_INDEX = 0x803DB860
RECEIVED_ITEM_ARRAY = 0x80001000
RECEIVED_LENGTH = 0x80000FFC
SEED = 0x80003210
GP_BASE = 0x803DAC18
GSWF_BASE = 0x178
GSW0 = 0x174
GSW_BASE = 0x578
ROOM = 0x803DF728
BERO = 0x8041e5a8
SHOP_POINTER = 0x8041EB60
SHOP_ITEM_OFFSET = 0x2F
SHOP_ITEM_PURCHASED = 0xD7
WARP_REQUESTED         = 0x8000325B  # APSettings+0x3B
WARP_MAP               = 0x8000325C  # APSettings+0x3C  char[8]
WARP_BERO              = 0x80003264  # APSettings+0x44  char[32]
FAST_TRAVEL_UNLOCKED   = 0x80003284  # APSettings+0x64  uint32_t bitmask

# Bit index → (map, bero) for each journal fast-travel destination.
# Bit 0 is the Rogueport fallback; bits 1-22 follow getFastTravelBit() in customWarp.h.
# None bero = game uses default entrance; any visited region on that map unlocks the bit.
_FAST_TRAVEL_DESTS: "list[tuple[str, str | None]]" = [
    ("gor_01", "s_bero"),    # 0  gor
    ("tik_01", "dokan_2"),   # 1  tik
    ("hei_00", "dokan_2"),   # 2  hei
    ("nok_00", "w_bero"),    # 3  nok
    ("gon_00", "w_bero"),    # 4  gon
    ("win_06", "dokan1"),    # 5  win
    ("mri_00", "w_bero"),    # 6  mri
    ("win_04", "w_bero"),    # 7  hou
    ("tou_01", None),        # 8  tou  (null bero → any tou_01 region)
    ("usu_00", "dokan_1"),   # 9  usu
    ("gra_00", "w_bero"),    # 10 gra
    ("gra_06", "sw_bero"),   # 11 jin
    ("muj_00", "e_bero"),    # 12 muj
    ("muj_05", "w_bero"),    # 13 dou
    ("hom_00", "n_bero_1"),  # 14 eki
    ("rsh_01_a", "s_bero"),  # 15 rsh
    ("pik_00", "n_bero"),    # 16 pik
    ("pik_02", "s_bero"),    # 17 sin
    ("bom_01", "w_bero"),    # 18 bom
    ("moo_00", None),        # 19 moo  (null bero → any moo_00 region)
    ("aji_19", "w_bero"),    # 20 aji
    ("las_00", "w_bero"),    # 21 las
    ("las_09", "w_bero"),    # 22 las_09
]


def _compute_fast_travel_bitmask(visited_regions: "set[str]") -> int:
    bitmask = 0
    for bit, (map_id, bero) in enumerate(_FAST_TRAVEL_DESTS):
        if bero is not None:
            region = MAP_BERO_TO_REGION.get((map_id, bero))
            if region and region in visited_regions:
                bitmask |= (1 << bit)
        else:
            if MAP_TO_REGION_NAMES.get(map_id, set()) & visited_regions:
                bitmask |= (1 << bit)
    return bitmask

# GameCube disc header Game ID - used to verify DME is hooked to the correct process
GAME_ID_ADDRESS = 0x80000000
EXPECTED_GAME_ID = b"G8ME01"

def _build_region_data():
    zones_raw = pkgutil.get_data(__name__, "json/zones.json")
    regions_raw = pkgutil.get_data(__name__, "json/regions.json")
    locations_raw = pkgutil.get_data(__name__, "json/locations.json")
    zones = json.loads(zones_raw.decode("utf-8"))
    regions = json.loads(regions_raw.decode("utf-8"))
    locations = json.loads(locations_raw.decode("utf-8"))

    tag_to_name = {r["tag"]: r["name"] for r in regions}

    # (map, bero) → region tag
    map_bero_to_tag: dict[tuple[str, str], str] = {}
    # region tag → list of (map, bero, zone_name, rule) for all zones in that region
    tag_to_zones: dict[str, list[tuple[str, str, str, dict | None]]] = {}
    # zone_name → vanilla target zone name ("One Way" for one-way zones)
    zone_vanilla_target: dict[str, str] = {}
    # zone_name → (map, bero)
    zone_name_to_map_bero: dict[str, tuple[str, str]] = {}
    # zone_name → src_region tag (only present for one-way zones)
    zone_src_region_tag: dict[str, str] = {}
    # zone_name → frozenset of tags
    zone_name_to_tags: dict[str, frozenset] = {}
    for z in zones:
        key = (z["map"], z["bero"])
        tag = z["region"]
        name = z["name"]
        map_bero_to_tag[key] = tag
        zone_tag = z.get("src_region", tag) if z.get("target") == "One Way" else tag
        tag_to_zones.setdefault(zone_tag, []).append((z["map"], z["bero"], name, z.get("rules")))
        zone_vanilla_target[name] = z["target"]
        zone_name_to_map_bero[name] = key
        zone_name_to_tags[name] = frozenset(z.get("tags", []))
        if "src_region" in z:
            zone_src_region_tag[name] = z["src_region"]

    # (map, bero) → human-readable region name
    map_bero_to_region_name = {k: tag_to_name.get(v, v) for k, v in map_bero_to_tag.items()}

    # region tag → list of location names
    tag_to_locations: dict[str, list[str]] = {}
    for loc in locations:
        for tag in loc.get("tags", []):
            tag_to_locations.setdefault(tag, []).append(loc["name"])

    # map_id → set of region names sharing that map
    map_to_region_names: dict[str, set[str]] = {}
    for (map_id, _), region_name in map_bero_to_region_name.items():
        map_to_region_names.setdefault(map_id, set()).add(region_name)

    # region name → region tag
    region_name_to_tag: dict[str, str] = {}
    for (map_id, bero), region_name in map_bero_to_region_name.items():
        tag = map_bero_to_tag.get((map_id, bero))
        if tag:
            region_name_to_tag[region_name] = tag

    return (map_bero_to_tag, map_bero_to_region_name, tag_to_zones, tag_to_locations,
            map_to_region_names, region_name_to_tag, tag_to_name,
            zone_vanilla_target, zone_name_to_map_bero, zone_src_region_tag,
            zone_name_to_tags)

(MAP_BERO_TO_TAG, MAP_BERO_TO_REGION, REGION_TAG_TO_ZONES, REGION_TAG_TO_LOCATIONS,
 MAP_TO_REGION_NAMES, REGION_NAME_TO_TAG, REGION_TAG_TO_NAME,
 ZONE_VANILLA_TARGET, ZONE_NAME_TO_MAP_BERO, ZONE_SRC_REGION_TAG,
 ZONE_NAME_TO_TAGS) = _build_region_data()

# One-way zone → the human-readable name of its src_region
ZONE_ONE_WAY_SRC_REGION: dict[str, str] = {
    zone_name: REGION_TAG_TO_NAME.get(src_tag, src_tag)
    for zone_name, src_tag in ZONE_SRC_REGION_TAG.items()
}

MAP_BERO_TO_ZONE_NAME: dict[tuple[str, str], str] = {v: k for k, v in ZONE_NAME_TO_MAP_BERO.items()}

# Reverse of ZONE_VANILLA_TARGET: vanilla_target_name → zone_that_targets_it
# Used to identify the source zone from the warp_table key (which stores the vanilla target's position)
VANILLA_TARGET_TO_ZONE: dict[str, str] = {
    v: k for k, v in ZONE_VANILLA_TARGET.items()
    if v and v not in ("One Way", "filler")
}

def _build_location_rules() -> dict[str, dict]:
    raw = pkgutil.get_data(__name__, "json/rules.json")
    return json.loads(raw.decode("utf-8"))

LOCATION_RULES: dict[str, dict] = _build_location_rules()

ZONE_RULES: dict[str, dict | None] = {
    name: rule
    for zones in REGION_TAG_TO_ZONES.values()
    for _, _, name, rule in zones
}

ALL_LOCATION_NAMES: set[str] = {
    name
    for names in REGION_TAG_TO_LOCATIONS.values()
    for name in names
}

_MISSING = object()

GOOMBELLA_LOC_ID: int | None = TTYD_LOCATION_TABLE.get("Rogueport Center: Goombella")

ZONE_TO_REGION: dict[str, str] = {
    name: REGION_TAG_TO_NAME.get(tag, tag)
    for tag, zones in REGION_TAG_TO_ZONES.items()
    for _, _, name, _ in zones
}

LOCATION_TO_REGION: dict[str, str] = {
    name: REGION_TAG_TO_NAME.get(tag, tag)
    for tag, locs in REGION_TAG_TO_LOCATIONS.items()
    for name in locs
}

REGION_NAME_TO_MAP: dict[str, str] = {
    region_name: map_id
    for (map_id, _), region_name in MAP_BERO_TO_REGION.items()
}


def _rule_to_eval_dict(rule) -> "dict | None":
    """Convert a rule_builder Rule object to the eval-dict format used by _eval_rule."""
    cls = type(rule).__name__
    if cls == "True_":
        return None
    if cls == "False_":
        return {"__false__": True}
    if cls == "Has":
        if rule.count == 1:
            return {"has": rule.item_name}
        return {"has": rule.item_name, "count": rule.count}
    if cls in ("And", "NestedRule"):
        parts = [_rule_to_eval_dict(c) for c in rule.children]
        real = [p for p in parts if p is not None]
        if any(p.get("__false__") for p in real):
            return {"__false__": True}
        if not real:
            return None
        if len(real) == 1:
            return real[0]
        return {"and": real}
    if cls == "Or":
        parts = [_rule_to_eval_dict(c) for c in rule.children]
        if any(p is None for p in parts):
            return None
        real = [p for p in parts if not p.get("__false__", False)]
        if not real:
            return {"__false__": True}
        if len(real) == 1:
            return real[0]
        return {"or": real}
    if cls == "CanReachRegion":
        return {"can_reach_region": rule.region_name}
    if cls == "CanReachLocation":
        return {"can_reach": rule.location_name}
    return {"__false__": True}


def _build_intra_room_connections() -> "dict[tuple[str, str], dict | None]":
    """Build intra-room region connections as eval-dicts for client-side reachability."""
    from .Regions import get_region_connections_dict

    class _Opts:
        class _V:
            def __init__(self, v):
                self.value = v
        goal_stars = _V(7)
        star_shuffle = _V(0)

    class _World:
        options = _Opts()
        player = 1

    connections = get_region_connections_dict(_World())
    return {k: _rule_to_eval_dict(v) for k, v in connections.items()}


INTRA_ROOM_CONNECTIONS: dict[tuple[str, str], dict | None] = _build_intra_room_connections()


def _is_valid_loading_zone_transition(
    prev_room: str, prev_bero: str,
    current_room: str, current_bero: str,
    wt_raw: dict,
) -> bool:
    """Return True if any zone on the source map leads to (current_room, current_bero).

    Checks ALL sub-regions of the previous map, not only the sub-region identified by
    prev_bero.  The tracker polls every ~0.5 s, so if the player crosses an intra-map
    sub-region boundary and then exits to a new map within the same poll interval the
    intermediate bero change is never observed.  prev_bero would still point at the
    sub-region they entered from while the exit zone belongs to a different sub-region.
    Checking the entire source map avoids false fast-travel rejections in that case.
    """
    if not prev_room or not prev_bero:
        return True  # first load — no previous position to validate

    all_region_names = MAP_TO_REGION_NAMES.get(prev_room)
    if not all_region_names:
        return True  # map not in zone data — give benefit of the doubt

    current_str = f"{current_room}:{current_bero}"
    for region_name in all_region_names:
        region_tag = REGION_NAME_TO_TAG.get(region_name)
        if region_tag is None:
            continue
        for m, b, zname, _ in REGION_TAG_TO_ZONES.get(region_tag, []):
            vtarget = ZONE_VANILLA_TARGET.get(zname, "")
            if vtarget == "One Way":
                wt_dest = wt_raw.get(f"{m}:{b}")
                if wt_dest == current_str:
                    return True
                elif wt_dest is None and f"{m}:{b}" == current_str:
                    return True
            elif vtarget and vtarget != "filler":
                vtarget_mb = ZONE_NAME_TO_MAP_BERO.get(vtarget)
                if vtarget_mb:
                    wt_dest = wt_raw.get(f"{vtarget_mb[0]}:{vtarget_mb[1]}")
                    if wt_dest == current_str:
                        return True
                    if wt_dest is None and vtarget_mb == (current_room, current_bero):
                        return True  # vanilla (un-randomized) connection
    return False


def _and_rules(a: "dict | None", b: "dict | None") -> "dict | None":
    """Combine two eval-dicts with AND. None represents always-True."""
    if a is None:
        return b
    if b is None:
        return a
    if a.get("__false__") or b.get("__false__"):
        return {"__false__": True}
    return {"and": [a, b]}


def _intra_reachable(start: str, all_regions: "set[str]") -> "dict[str, dict | None]":
    """BFS through intra-room connections from start, returning each reachable sub-region
    mapped to its combined AND-rule (None = always reachable)."""
    result: dict[str, dict | None] = {start: None}
    queue = [start]
    while queue:
        curr = queue.pop(0)
        for (src, dst), rule in INTRA_ROOM_CONNECTIONS.items():
            if src != curr or dst not in all_regions or dst in result:
                continue
            result[dst] = _and_rules(result[curr], rule)
            queue.append(dst)
    return result


_FUNCTION_LABELS: dict[str, str] = {
    "super_hammer": "Has Super Hammer",
    "ultra_hammer": "Has Ultra Hammer",
    "super_boots": "Has Super Boots",
    "ultra_boots": "Has Ultra Boots",
    "tube_curse": "Tube Curse (Paper Mode & Tube Mode)",
    "sewer_westside": "Sewer Westside Access",
    "sewer_westside_ground": "Sewer Westside Ground Access",
    "twilight_town": "Twilight Town Access",
    "fahr_outpost": "Fahr Outpost Access",
    "keelhaul_key": "Keelhaul Key Access",
    "riverside": "Riverside Station Access",
    "pit": "Pit Access (Paper Mode & Plane Mode)",
    "ttyd": "TTYD Access",
    "palace": "Palace Access",
    "PalaceAccess": "Palace Access",
    "riddle_tower": "Riddle Tower Access",
    "key_any": "Any Key (Red Key | Blue Key)",
    "key_both": "Both Keys (Red Key & Blue Key)",
    "chapter_completions": "Chapter Completions",
}


def _explain_rule_json(rule: dict | None, state: "_SimpleState", player: int,
                       slot_data: dict) -> "list[dict]":
    if rule is None:
        return [{"type": "color", "color": "green", "text": "Always accessible"}]
    if "__false__" in rule:
        return [{"type": "color", "color": "salmon", "text": "Unreachable from here"}]
    if "or" in rule:
        parts = [{"text": "("}]
        for i, sub in enumerate(rule["or"]):
            if i > 0:
                parts.append({"text": " | "})
            parts.extend(_explain_rule_json(sub, state, player, slot_data))
        parts.append({"text": ")"})
        return parts
    if "and" in rule:
        parts = [{"text": "("}]
        for i, sub in enumerate(rule["and"]):
            if i > 0:
                parts.append({"text": " & "})
            parts.extend(_explain_rule_json(sub, state, player, slot_data))
        parts.append({"text": ")"})
        return parts
    if "has" in rule:
        val = rule["has"]
        item, count = (val, rule.get("count", 1)) if isinstance(val, str) else (val["item"], val.get("count", 1))
        if item == "Contact Lens" and count == 1 and slot_data.get("westside"):
            return [{"type": "color", "color": "green", "text": "Always accessible (Open Westside)"}]
        met = state.has(item, player, count)
        color = "green" if met else "salmon"
        parts = [{"text": "Has " if met else "Missing "}]
        if count > 1:
            parts.append({"type": "color", "color": "cyan", "text": f"{count}x "})
        parts.append({"type": "color", "color": color, "text": item})
        return parts
    if "function" in rule:
        fn = rule["function"]
        name, count = (fn["name"], fn.get("count")) if isinstance(fn, dict) else (fn, None)
        met = _eval_rule(rule, state, player, slot_data)
        color = "green" if met else "salmon"
        label = _FUNCTION_LABELS.get(name, name)
        if count is not None:
            label = f"{label}({count})"
        return [{"type": "color", "color": color, "text": label}]
    if "can_reach" in rule:
        return [{"text": f"Can reach: {rule['can_reach']}"}]
    if "can_reach_region" in rule:
        return [{"text": f"Can reach region: {rule['can_reach_region']}"}]
    return [{"text": "Unknown rule"}]


class _SimpleState:
    """Minimal CollectionState substitute for client-side reachability checks."""

    def __init__(self, item_counts: dict[str, int], visited_regions: set[str]):
        self._counts = item_counts
        self.visited_regions = visited_regions

    def has(self, item: str, player: int, count: int = 1) -> bool:
        return self._counts.get(item, 0) >= count

    def can_reach(self, *args, **kwargs) -> bool:
        return False  # requires full world graph; conservative fallback


def _eval_rule(rule: dict | None, state: _SimpleState, player: int, slot_data: dict) -> bool:
    if rule is None:
        return True
    if "__false__" in rule:
        return False
    if "or" in rule:
        return any(_eval_rule(r, state, player, slot_data) for r in rule["or"])
    if "and" in rule:
        return all(_eval_rule(r, state, player, slot_data) for r in rule["and"])
    if "has" in rule:
        val = rule["has"]
        if isinstance(val, str):
            if val == "Contact Lens" and rule.get("count", 1) == 1 and slot_data.get("westside"):
                return True
            return state.has(val, player, rule.get("count", 1))
        if val["item"] == "Contact Lens" and val.get("count", 1) == 1 and slot_data.get("westside"):
            return True
        return state.has(val["item"], player, val.get("count", 1))
    if "function" in rule:
        fn = rule["function"]
        name, count = (fn["name"], fn.get("count")) if isinstance(fn, dict) else (fn, None)
        if name == "chapter_completions":
            return False  # requires full world graph
        if name == "PalaceAccess":
            return StateLogic.palace(state, player,
                                     slot_data.get("palace_stars", 7),
                                     slot_data.get("star_shuffle", 0))
        fn_obj = getattr(StateLogic, name, None)
        if fn_obj is None:
            return False
        try:
            return fn_obj(state, player, int(count)) if count is not None else fn_obj(state, player)
        except Exception:
            return False
    if "can_reach_region" in rule:
        return rule["can_reach_region"] in state.visited_regions
    return False  # can_reach / can_reach_entrance — requires full world graph


def _get_item_counts(ctx: "TTYDContext") -> dict[str, int]:
    counts: dict[str, int] = {}
    for net_item in ctx.items_received:
        item_data = items_by_id.get(net_item.item)
        if item_data:
            counts[item_data.item_name] = counts.get(item_data.item_name, 0) + 1

    # Supplement with items from locally-detected game checks (handles the AP round-trip
    # delay between the game setting a location flag and the server sending ReceivedItems back).
    own_locs: dict = (ctx.slot_data or {}).get("own_item_locations", {})
    if own_locs and ctx.locally_checked_location_ids:
        game_counts: dict[str, int] = {}
        for loc_id_raw, item_name in own_locs.items():
            if int(loc_id_raw) in ctx.locally_checked_location_ids:
                game_counts[item_name] = game_counts.get(item_name, 0) + 1
        for item_name, cnt in game_counts.items():
            if cnt > counts.get(item_name, 0):
                counts[item_name] = cnt

    return counts


async def _send_region_visit(ctx: "TTYDContext", region_name: str) -> None:
    """Synthesize a loading-zone visit Bounce for initial region bootstrap (no actual zone transition)."""
    ctx.current_region_name = region_name
    ctx.visited_regions.add(region_name)

    slot_data = ctx.slot_data or {}
    player = ctx.slot or 1
    item_counts = _get_item_counts(ctx)
    state = _SimpleState(item_counts, ctx.visited_regions)

    region_map = REGION_NAME_TO_MAP.get(region_name)
    if not region_map:
        return

    all_map_regions = MAP_TO_REGION_NAMES.get(region_map, set())
    intra_reach = _intra_reachable(region_name, all_map_regions)

    excluded_zone_tags: set[str] = set()
    if not slot_data.get("blue_pipe_toggle"):
        excluded_zone_tags.add("Blue Pipe")
    if slot_data.get("palace_skip"):
        excluded_zone_tags.add("Eight")

    warp_table: dict[tuple[str, str], tuple[str, str]] = {}
    for wk, wv in slot_data.get("warp_table", {}).items():
        wsm, wsb = wk.split(":", 1)
        wdm, wdb = wv.split(":", 1)
        warp_table[(wsm, wsb)] = (wdm, wdb)

    sidebar_zones: list[dict] = []
    sidebar_locs: list[dict] = []

    for other_region in sorted(all_map_regions, key=lambda r: (r != region_name, r)):
        other_tag = REGION_NAME_TO_TAG.get(other_region)
        if other_tag is None:
            continue
        conn_mod = intra_reach.get(other_region, {"__false__": True})
        for m, b, zname, zrule in REGION_TAG_TO_ZONES.get(other_tag, []):
            if excluded_zone_tags & ZONE_NAME_TO_TAGS.get(zname, frozenset()):
                continue
            combined = _and_rules(conn_mod, zrule)
            reachable = _eval_rule(combined, state, player, slot_data)
            vtarget = ZONE_VANILLA_TARGET.get(zname, "")
            if vtarget == "One Way":
                dst_mb = warp_table.get((m, b))
                if dst_mb is None:
                    dst_mb = (m, b)
            else:
                tmb = ZONE_NAME_TO_MAP_BERO.get(vtarget)
                dst_mb = warp_table.get(tmb, tmb) if tmb else None
            dst_tag = MAP_BERO_TO_TAG.get(dst_mb) if dst_mb else None
            dst_reg = REGION_TAG_TO_NAME.get(dst_tag) if dst_tag else None
            sidebar_zones.append({
                "name": zname,
                "reachable": reachable,
                "visited": dst_reg in ctx.visited_regions if dst_reg else False,
                "explain": _explain_rule_json(combined, state, player, slot_data),
            })
        for lname in REGION_TAG_TO_LOCATIONS.get(other_tag, []):
            lrule = LOCATION_RULES.get(lname)
            combined = _and_rules(conn_mod, lrule)
            reachable = _eval_rule(combined, state, player, slot_data)
            lid = TTYD_LOCATION_TABLE.get(lname)
            sidebar_locs.append({
                "name": lname,
                "reachable": reachable,
                "checked": lid in ctx.checked_locations if lid is not None else False,
                "explain": _explain_rule_json(combined, state, player, slot_data),
            })

    await ctx.send_msgs([{
        "cmd": "Bounce",
        "tags": ["Tracker"],
        "data": {
            "type": "ttyd_loading_zone",
            "room": region_map,
            "bero": "start",
            "region": region_name,
            "dst_zone": None,
            "src_zone": None,
            "zones": sidebar_zones,
            "locs": sidebar_locs,
        }
    }])


async def _broadcast_item_update(ctx: "TTYDContext") -> None:
    """Recompute sidebar accessibility for all visited regions and broadcast to the tracker."""
    slot_data = ctx.slot_data or {}
    player = ctx.slot or 1
    item_counts = _get_item_counts(ctx)
    state = _SimpleState(item_counts, ctx.visited_regions)

    excluded_zone_tags: set[str] = set()
    if not slot_data.get("blue_pipe_toggle"):
        excluded_zone_tags.add("Blue Pipe")
    if slot_data.get("palace_skip"):
        excluded_zone_tags.add("Eight")

    warp_table: dict[tuple[str, str], tuple[str, str]] = {}
    for wk, wv in slot_data.get("warp_table", {}).items():
        wsm, wsb = wk.split(":", 1)
        wdm, wdb = wv.split(":", 1)
        warp_table[(wsm, wsb)] = (wdm, wdb)

    updates: dict[str, dict] = {}
    for region_name in sorted(ctx.visited_regions):
        region_map = REGION_NAME_TO_MAP.get(region_name)
        if region_map is None:
            continue
        all_map_regions = MAP_TO_REGION_NAMES.get(region_map, set())
        intra_reach = _intra_reachable(region_name, all_map_regions)
        sidebar_zones: list[dict] = []
        sidebar_locs: list[dict] = []

        for other_region in sorted(all_map_regions, key=lambda r: (r != region_name, r)):
            other_tag = REGION_NAME_TO_TAG.get(other_region)
            if other_tag is None:
                continue
            conn_mod = intra_reach.get(other_region, {"__false__": True})
            for m, b, zname, zrule in REGION_TAG_TO_ZONES.get(other_tag, []):
                if excluded_zone_tags & ZONE_NAME_TO_TAGS.get(zname, frozenset()):
                    continue
                combined = _and_rules(conn_mod, zrule)
                reachable = _eval_rule(combined, state, player, slot_data)
                vtarget = ZONE_VANILLA_TARGET.get(zname, "")
                if vtarget == "One Way":
                    dst_mb = warp_table.get((m, b))
                    if dst_mb is None:
                        dst_mb = (m, b)
                else:
                    tmb = ZONE_NAME_TO_MAP_BERO.get(vtarget)
                    dst_mb = warp_table.get(tmb, tmb) if tmb else None
                dst_tag = MAP_BERO_TO_TAG.get(dst_mb) if dst_mb else None
                dst_reg = REGION_TAG_TO_NAME.get(dst_tag) if dst_tag else None
                sidebar_zones.append({
                    "name": zname,
                    "reachable": reachable,
                    "visited": dst_reg in ctx.visited_regions if dst_reg else False,
                    "explain": _explain_rule_json(combined, state, player, slot_data),
                })
            for lname in REGION_TAG_TO_LOCATIONS.get(other_tag, []):
                lrule = LOCATION_RULES.get(lname)
                combined = _and_rules(conn_mod, lrule)
                reachable = _eval_rule(combined, state, player, slot_data)
                lid = TTYD_LOCATION_TABLE.get(lname)
                sidebar_locs.append({
                    "name": lname,
                    "reachable": reachable,
                    "checked": lid in ctx.checked_locations if lid is not None else False,
                    "explain": _explain_rule_json(combined, state, player, slot_data),
                })

        updates[region_name] = {"zones": sidebar_zones, "locs": sidebar_locs}

    if updates:
        await ctx.send_msgs([{
            "cmd": "Bounce",
            "tags": ["Tracker"],
            "data": {"type": "ttyd_sidebar_update", "updates": updates},
        }])


def _check_universal_tracker_version() -> bool:
    import re
    if tracker_loaded:
        match = re.search(r"v\d+.(\d+).(\d+)", UT_VERSION)
        if len(match.groups()) < 2:
            return False
        if int(match.groups()[0]) < 2:
            return False
        if int(match.groups()[1]) < 12:
            return False
        return True
    return False

tracker_loaded = False
try:
    from worlds.tracker.TrackerClient import TrackerGameContext as cmmCtx, UT_VERSION
    tracker_loaded = True
except ModuleNotFoundError:
    from CommonClient import CommonContext as cmmCtx
    tracker_loaded = False

def validate_connection() -> bool:
    """Verify DME is hooked to TTYD by checking the GameCube disc Game ID in memory."""
    try:
        game_id = dolphin.read_bytes(GAME_ID_ADDRESS, 6)
        return game_id == EXPECTED_GAME_ID
    except Exception:
        return False

def read_string(address: int, length: int):
    try:
        return dolphin.read_bytes(address, length).decode().strip("\0")
    except Exception as e:
        logger.error(f"Error reading string from address {hex(address)}: {e}")
        return ""

def get_rom_item_id(item: NetworkItem):
    return items_by_id[item.item].rom_id

def _get_bit_address(bit_number: int) -> tuple:
    word_index = bit_number >> 5
    bit_position = bit_number & 0x1F
    word_address = GP_BASE + (word_index * 4) + GSWF_BASE
    byte_within_word = 3 - (bit_position >> 3)
    byte_address = word_address + byte_within_word
    bit = bit_position & 0x7
    return byte_address, bit

def gswf_set(bit_number: int):
    result = _get_bit_address(bit_number)
    if not result: return False
    byte_address, bit = result
    current_byte = dolphin.read_byte(byte_address)
    bit_mask = 1 << bit
    new_byte = current_byte | bit_mask
    dolphin.write_byte(byte_address, new_byte)
    return result

def gswf_check(bit_number: int) -> bool:
    result = _get_bit_address(bit_number)
    if not result: return False
    byte_address, bit = result
    current_byte = dolphin.read_byte(byte_address)
    bit_mask = 1 << bit
    return bool(current_byte & bit_mask)

def gsw_set(index, value):
    dolphin.write_word(GP_BASE + GSW0, value) if index == 0 else dolphin.write_byte(GP_BASE + index + GSW_BASE, value)

def gsw_check(index):
    return dolphin.read_word(GP_BASE + GSW0) if index == 0 else dolphin.read_byte(GP_BASE + index + GSW_BASE)


def _find_path_bfs(
    ctx: "TTYDContext", target_location: str
) -> "tuple[list[tuple[str | None, str]] | None, str | None]":
    """
    BFS over the loading-zone graph to find the shortest traversable path from the
    player's current region to the region that contains target_location.

    Returns (path, error). path is a list of (zone_name_or_None, dst_region) steps,
    where zone_name is None for intra-map sub-region transitions (no loading zone used).
    Returns (None, error_msg) on failure and ([], None) if already in the target region.

    Zone connections are read from zones.json vanilla targets, redirected via the
    warp_table in slot_data when loading zone shuffle is active.
    """
    if not ctx.current_region_name:
        return None, "Not in any known region"

    target_region = LOCATION_TO_REGION.get(target_location)
    if not target_region:
        return None, f"Unknown location: {target_location!r}"

    item_counts = _get_item_counts(ctx)
    state = _SimpleState(item_counts, ctx.visited_regions)
    player = ctx.slot or 1
    slot_data = ctx.slot_data or {}

    # Parse warp_table from slot_data if the server sent one (loading zone shuffle)
    warp_table: dict[tuple[str, str], tuple[str, str]] = {}
    for k, v in slot_data.get("warp_table", {}).items():
        sm, sb = k.split(":", 1)
        dm, db = v.split(":", 1)
        warp_table[(sm, sb)] = (dm, db)

    start = ctx.current_region_name
    if start == target_region:
        return [], None

    # Build adjacency list filtered to traversable edges for current items
    adj: dict[str, list[tuple[str | None, str]]] = {}

    excluded_zone_tags: set[str] = set()
    if not slot_data.get("blue_pipe_toggle"):
        excluded_zone_tags.add("Blue Pipe")
    if slot_data.get("palace_skip"):
        excluded_zone_tags.add("Eight")

    for tag, zones_list in REGION_TAG_TO_ZONES.items():
        zone_region = REGION_TAG_TO_NAME.get(tag, tag)
        for map_, bero, zone_name, zone_rule in zones_list:
            if excluded_zone_tags & ZONE_NAME_TO_TAGS.get(zone_name, frozenset()):
                continue
            if not _eval_rule(zone_rule, state, player, slot_data):
                continue

            one_way_src = ZONE_ONE_WAY_SRC_REGION.get(zone_name)
            vanilla_target = ZONE_VANILLA_TARGET.get(zone_name, "")

            if vanilla_target == "One Way":
                # One-way zone: warp_table maps the zone's OWN (map, bero) → destination
                dst_mb = warp_table.get((map_, bero))
                if dst_mb is None:
                    dst_mb = (map_, bero)
                dst_tag = MAP_BERO_TO_TAG.get(dst_mb)
                dst_region = REGION_TAG_TO_NAME.get(dst_tag) if dst_tag else None
                src = one_way_src if one_way_src else zone_region
            else:
                # Bidirectional zone: warp_table may redirect the vanilla target's (map, bero)
                target_mb = ZONE_NAME_TO_MAP_BERO.get(vanilla_target)
                if not target_mb:
                    continue
                actual_mb = warp_table.get(target_mb, target_mb)
                dst_tag = MAP_BERO_TO_TAG.get(actual_mb)
                dst_region = REGION_TAG_TO_NAME.get(dst_tag) if dst_tag else None
                src = zone_region

            if dst_region and dst_region != src:
                adj.setdefault(src, []).append((zone_name, dst_region))

    # Add intra-map sub-region transitions (no loading zone)
    for (region_a, region_b), rule in INTRA_ROOM_CONNECTIONS.items():
        if _eval_rule(rule, state, player, slot_data):
            adj.setdefault(region_a, []).append((None, region_b))

    # BFS
    from collections import deque
    queue: deque[str] = deque([start])
    came_from: dict[str, tuple[str, str | None] | None] = {start: None}

    while queue:
        curr = queue.popleft()
        if curr == target_region:
            break
        for zone_name, dst in adj.get(curr, []):
            if dst not in came_from:
                came_from[dst] = (curr, zone_name)
                queue.append(dst)

    if target_region not in came_from:
        return None, "No path reachable with current items"

    # Reconstruct path back to start
    path: list[tuple[str | None, str]] = []
    curr = target_region
    while came_from[curr] is not None:
        prev, zone_name = came_from[curr]
        path.append((zone_name, curr))
        curr = prev
    path.reverse()
    return path, None


class TTYDCommandProcessor(ClientCommandProcessor):
    def __init__(self, ctx: cmmCtx):
        super().__init__(ctx)

    def _cmd_set_gswf(self, bit_number: int):
        """Used to manually set a GSWF bit."""
        byte_address, bit = gswf_set(int(bit_number))
        logger.info(f"Bit {bit} written at {byte_address}")

    def _cmd_check_gswf(self, bit_number: int):
        """Used to manually check a GSWF bit."""
        result = gswf_check(int(bit_number))
        logger.info(f"GSWF Check: 0x{format(result, 'x')}")

    def _cmd_set_gsw(self, gsw: int, value: int):
        """Used to manually set a GSW flag."""
        gsw_set(int(gsw), int(value))

    def _cmd_check_gsw(self, gsw: int):
        """Used to manually check a GSW flag."""
        result = gsw_check(int(gsw))
        logger.info(f"GSWF Check: {result}")

    def _cmd_toggle_log(self):
        """Toggle automatic room/location logging when entering loading zones."""
        self.ctx.room_logging_enabled = not self.ctx.room_logging_enabled
        state = "enabled" if self.ctx.room_logging_enabled else "disabled"
        logger.info(f"Room logging {state}.")

    @mark_raw
    def _cmd_find_path(self, location: str = ""):
        """Find the shortest path of accessible loading zones to reach a check."""
        location = location.strip()
        if not location:
            logger.info("Usage: /find_path <location name>")
            return
        ctx = self.ctx

        if location not in ALL_LOCATION_NAMES:
            matches = sorted(n for n in ALL_LOCATION_NAMES if location.lower() in n.lower())
            if not matches:
                logger.info(f"No location matching '{location}'.")
                return
            if len(matches) > 1:
                preview = ", ".join(matches[:5])
                suffix = f" (and {len(matches) - 5} more)" if len(matches) > 5 else ""
                logger.info(f"Multiple matches for '{location}': {preview}{suffix}")
                return
            location = matches[0]

        path, error = _find_path_bfs(ctx, location)
        if error:
            logger.info(f"No path to '{location}': {error}")
            return
        if not path:
            logger.info(f"'{location}' is in your current region.")
            return

        parts: list[dict] = [{"text": f"Path to {location}:\n"}]
        for i, (zone_name, dst_region) in enumerate(path, 1):
            parts.append({"text": f"  {i}. "})
            if zone_name:
                parts.append({"type": "color", "color": "cyan", "text": zone_name})
                parts.append({"text": f"\n       → {dst_region}\n"})
            else:
                parts.append({"type": "color", "color": "yellow", "text": f"Move to {dst_region}"})
                parts.append({"text": "\n"})
        ctx.on_print_json({"data": parts})

    @mark_raw
    def _cmd_explain(self, name: str = ""):
        """Explain the access rules for a location or loading zone by name."""
        name = name.strip()
        if not name:
            logger.info("Usage: /explain <location or zone name>")
            return
        ctx = self.ctx
        item_counts = _get_item_counts(ctx)
        state = _SimpleState(item_counts, ctx.visited_regions)
        player = ctx.slot or 1
        slot_data = ctx.slot_data or {}
        if name in LOCATION_RULES:
            rule = LOCATION_RULES[name]
        elif name in ALL_LOCATION_NAMES:
            rule = None
        elif name in ZONE_RULES:
            rule = ZONE_RULES[name]
        else:
            logger.info(f"No location or zone named '{name}' found.")
            return
        parts = [{"text": f"{name}: "}] + _explain_rule_json(rule, state, player, slot_data)
        ctx.on_print_json({"data": parts})
        # Show connection context when the item is in a different sub-region on the same map
        item_region = ZONE_TO_REGION.get(name) or LOCATION_TO_REGION.get(name)
        current_region = ctx.current_region_name
        if item_region and current_region and item_region != current_region:
            current_map = REGION_NAME_TO_MAP.get(current_region)
            item_map = REGION_NAME_TO_MAP.get(item_region)
            if current_map and item_map and current_map == item_map:
                conn = INTRA_ROOM_CONNECTIONS.get((current_region, item_region), _MISSING)
                if conn is _MISSING:
                    ctx.on_print_json({"data": [{"type": "color", "color": "salmon",
                                                 "text": f"[No path from {current_region} to {item_region}]"}]})
                elif conn is not None and conn.get("__false__"):
                    ctx.on_print_json({"data": [{"type": "color", "color": "salmon",
                                                 "text": f"[Cannot reach {item_region} from {current_region}]"}]})
                elif conn is not None:
                    conn_parts = ([{"text": f"[Connection from {current_region}: "}]
                                   + _explain_rule_json(conn, state, player, slot_data)
                                   + [{"text": "]"}])
                    ctx.on_print_json({"data": conn_parts})

    @mark_raw
    def _cmd_warp(self, zone_name: str = ""):
        """Warp to a loading zone by name."""
        zone_name = zone_name.strip()
        if not zone_name:
            logger.info("Usage: /warp <loading zone name>")
            return
        ctx = self.ctx
        if not ctx.dolphin_connected or not dolphin.is_hooked():
            logger.info("Not connected to Dolphin.")
            return
        if not ctx.slot:
            logger.info("Not connected to a server slot.")
            return

        if zone_name not in ZONE_NAME_TO_MAP_BERO:
            matches = sorted(n for n in ZONE_NAME_TO_MAP_BERO if zone_name.lower() in n.lower())
            if not matches:
                logger.info(f"No loading zone matching '{zone_name}'.")
                return
            if len(matches) > 1:
                preview = ", ".join(matches[:5])
                suffix = f" (and {len(matches) - 5} more)" if len(matches) > 5 else ""
                logger.info(f"Multiple matches for '{zone_name}': {preview}{suffix}")
                return
            zone_name = matches[0]

        map_id, bero = ZONE_NAME_TO_MAP_BERO[zone_name]
        dolphin.write_bytes(WARP_MAP, map_id.encode() + b'\x00' * (8 - len(map_id)))
        dolphin.write_bytes(WARP_BERO, bero.encode() + b'\x00' * (32 - len(bero)))
        dolphin.write_byte(WARP_REQUESTED, 1)
        logger.info(f"Warping to {zone_name} ({map_id}:{bero})...")


class TTYDContext(cmmCtx):
    command_processor = TTYDCommandProcessor
    game = "Paper Mario: The Thousand-Year Door"
    tags = {"AP"}
    dolphin_connected: bool = False
    seed_verified: bool = False
    slot_data: dict | None = {}
    checked_locations = set()
    previous_room = None
    previous_bero = None
    visited_regions: set[str] = set()
    current_region_name: str | None = None
    room_logging_enabled: bool = True
    death_sent: bool = False
    locally_checked_location_ids: set[int] = set()

    def __init__(self, server_address, password):
        super().__init__(server_address, password)
        self.items_handling = 0b101

    async def server_auth(self, password_requested: bool = False):
        if password_requested and not self.password:
            await super(TTYDContext, self).server_auth(password_requested)
        await self.get_username()
        await self.send_connect()

    def on_package(self, cmd: str, args: dict):
        super().on_package(cmd, args)
        if cmd in {"Connected"}:
            self.slot = args["slot"]
            self.slot_data = args["slot_data"]
            self.team = args["team"]
            if "death_link" in args["slot_data"]:
                Utils.async_start(self.update_death_link(bool(args["slot_data"]["death_link"])))
        elif cmd == "Retrieved":
            if "keys" not in args:
                logger.warning(f"invalid Retrieved packet to TTYDClient: {args}")
                return
        elif cmd == "RoomInfo":
            self.seed_name = args["seed_name"]

    def on_deathlink(self, data: typing.Dict[str, typing.Any]) -> None:
        super().on_deathlink(data)
        trigger_death(self)

    async def disconnect(self, allow_autoreconnect: bool = False):
        await super().disconnect()
        self.slot = None
        self.slot_data = None
        self.team = None
        self.checked_locations = set()
        self.seed_name = None
        self.seed_verified = False

    def make_gui(self) -> "type[kvui.GameManager]":
        from kvui import GameManager
        class TTYDManager(GameManager):
            logging_pairs = [("Client", "Archipelago")]
            base_title = "Archipelago TTYD Client"
        if not _check_universal_tracker_version():
            return TTYDManager
        class TrackerManager(super().make_gui()):
            logging_pairs = [("Client", "Archipelago")]
            base_title = f"Archipelago TTYD Client with {UT_VERSION}"
        return TrackerManager

    async def receive_items(self):
        current_length = dolphin.read_word(RECEIVED_LENGTH)
        if current_length > 255:
            return  # Garbage data, skip
        if current_length > 0:
            return
        index = dolphin.read_word(RECEIVED_INDEX)
        if index > len(self.items_received):
            return  # Garbage data, skip
        items = min(len(self.items_received) - index, 255)
        if items <= 0:
            return
        item_ids = [get_rom_item_id(self.items_received[i]) for i in range(index, index + items)]
        packed_data = struct.pack(f'>{len(item_ids)}H', *item_ids)
        dolphin.write_bytes(RECEIVED_ITEM_ARRAY, packed_data)
        dolphin.write_word(RECEIVED_LENGTH, items)
        dolphin.write_word(RECEIVED_INDEX, index + items)


    async def check_ttyd_locations(self):
        locations_to_send = set()
        try:
            for location, gsw_info in location_gsw_info.items():
                gsw_type, offset, value = gsw_info
                if offset == 0:
                    continue
                if 78780850 <= location <= 78780973:
                    offset = 0x117A + location_to_unit[location][0]
                if gsw_type.value == 0:
                    if gsw_check(offset) >= value:
                        locations_to_send.add(location)
                elif gsw_type.value == 1:
                    if gswf_check(offset):
                        locations_to_send.add(location)
            self.locally_checked_location_ids = locations_to_send
            if len(locations_to_send) > 0:
                self.checked_locations &= locations_to_send
                await self.send_msgs([{"cmd": 'LocationChecks', "locations": locations_to_send}])
        except Exception as e:
            logger.error(traceback.format_exc())

    async def check_death(self):
        death_byte = dolphin.read_byte(0x80003240)
        if death_byte > 1:
            return  # Garbage data, skip
        if death_byte == 1:
            dolphin.write_byte(0x80003240, 0)
            if not self.death_sent:
                await self.send_death(self.player_names[self.slot] + " had no life shrooms.")
            self.death_sent = False

    def save_loaded(self) -> bool:
        value = dolphin.read_byte(0x80003228)
        if value > 1:
            return False  # Garbage data
        return value > 0


async def _run_game(rom: str):
    import os
    auto_start = settings.get_settings().ttyd_options.rom_start

    if auto_start is True:
        dolphin_path = settings.get_settings().ttyd_options.dolphin_path
        subprocess.Popen(
            [
                dolphin_path,
                f"--exec={os.path.realpath(rom)}",
            ],
            cwd=Utils.local_path("."),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

async def _patch_and_run_game(patch_file: str):
    metadata, output_file = Patch.create_rom_file(patch_file)
    Utils.async_start(_run_game(output_file))
    return metadata


# Sends player items from server
# Checks for player status to see if they are in/loading a level
# Checks location status inside of levels
async def ttyd_sync_task(ctx: TTYDContext):
    logger.info("Starting Dolphin connector...")
    _prev_item_count = 0
    _goombella_bootstrapped = False
    _prev_save_loaded = False
    while not ctx.exit_event.is_set():
        if dolphin.is_hooked() and ctx.dolphin_connected:
            if ctx.slot:
                try:
                    if not validate_connection():
                        logger.info("TTYD is no longer running. Disconnecting from Dolphin.")
                        dolphin.un_hook()
                        ctx.dolphin_connected = False
                        ctx.seed_verified = False
                        await asyncio.sleep(3)
                        continue
                    if not ctx.seed_verified:
                        logger.info("Checking ROM seed...")
                        seed = read_string(SEED, 0x10)
                        if seed not in ctx.seed_name:
                            await ctx.disconnect()
                            logger.info("ROM Seed does not match Room seed. Please make sure you are using the correct patch.")
                            dolphin.un_hook()
                            await asyncio.sleep(3)
                            continue
                        ctx.seed_verified = True
                        logger.info("ROM Seed verified successfully.")
                        dolphin.write_word(FAST_TRAVEL_UNLOCKED,
                                           _compute_fast_travel_bitmask(ctx.visited_regions))
                    if "DeathLink" in ctx.tags:
                        await ctx.check_death()
                    _save_loaded = ctx.save_loaded()
                    if not _save_loaded:
                        _prev_save_loaded = False
                        await asyncio.sleep(0.5)
                        continue
                    if not _prev_save_loaded:
                        dolphin.write_word(FAST_TRAVEL_UNLOCKED,
                                           _compute_fast_travel_bitmask(ctx.visited_regions))
                    _prev_save_loaded = True
                    current_room = read_string(ROOM, 6)
                    current_bero = read_string(BERO, 32)
                    if current_room != ctx.previous_room or current_bero != ctx.previous_bero:
                        key = (current_room, current_bero)
                        region_name = MAP_BERO_TO_REGION.get(key, "Unknown")
                        if region_name != "Unknown":
                            ctx.visited_regions.add(region_name)
                            dolphin.write_word(FAST_TRAVEL_UNLOCKED,
                                               _compute_fast_travel_bitmask(ctx.visited_regions))
                        ctx.current_region_name = region_name if region_name != "Unknown" else None
                        _sidebar_zones: list[dict] = []
                        _sidebar_locs: list[dict] = []
                        _all_map_regions = MAP_TO_REGION_NAMES.get(current_room, set())
                        if region_name != "Unknown" and region_name in _all_map_regions and ctx.slot_data is not None:
                            _item_counts = _get_item_counts(ctx)
                            _state = _SimpleState(_item_counts, ctx.visited_regions)
                            _slot_data = ctx.slot_data or {}
                            _player = ctx.slot or 1
                            _warp_table: dict[tuple[str, str], tuple[str, str]] = {}
                            for _wk, _wv in _slot_data.get("warp_table", {}).items():
                                _wsm, _wsb = _wk.split(":", 1)
                                _wdm, _wdb = _wv.split(":", 1)
                                _warp_table[(_wsm, _wsb)] = (_wdm, _wdb)
                            _excluded_zone_tags: set[str] = set()
                            if not _slot_data.get("blue_pipe_toggle"):
                                _excluded_zone_tags.add("Blue Pipe")
                            if _slot_data.get("palace_skip"):
                                _excluded_zone_tags.add("Eight")
                            _intra_reach = _intra_reachable(region_name, _all_map_regions)
                            for _other_region in sorted(_all_map_regions, key=lambda r: (r != region_name, r)):
                                _other_tag = REGION_NAME_TO_TAG.get(_other_region)
                                if _other_tag is None:
                                    continue
                                _conn_mod = _intra_reach.get(_other_region, {"__false__": True})
                                for _m, _b, _zname, _zrule in REGION_TAG_TO_ZONES.get(_other_tag, []):
                                    if (_m, _b) == key:
                                        continue
                                    if _excluded_zone_tags & ZONE_NAME_TO_TAGS.get(_zname, frozenset()):
                                        continue
                                    _combined = _and_rules(_conn_mod, _zrule)
                                    _reachable = _eval_rule(_combined, _state, _player, _slot_data)
                                    _vtarget = ZONE_VANILLA_TARGET.get(_zname, "")
                                    if _vtarget == "One Way":
                                        _dst_mb = _warp_table.get((_m, _b))
                                        if _dst_mb is None:
                                            _dst_mb = (_m, _b)
                                    else:
                                        _tmb = ZONE_NAME_TO_MAP_BERO.get(_vtarget)
                                        _dst_mb = _warp_table.get(_tmb, _tmb) if _tmb else None
                                    _dst_tag = MAP_BERO_TO_TAG.get(_dst_mb) if _dst_mb else None
                                    _dst_reg = REGION_TAG_TO_NAME.get(_dst_tag) if _dst_tag else None
                                    _sidebar_zones.append({
                                        "name": _zname,
                                        "reachable": _reachable,
                                        "visited": _dst_reg in ctx.visited_regions if _dst_reg else False,
                                        "explain": _explain_rule_json(_combined, _state, _player, _slot_data),
                                    })
                                for _lname in REGION_TAG_TO_LOCATIONS.get(_other_tag, []):
                                    _lrule = LOCATION_RULES.get(_lname)
                                    _combined = _and_rules(_conn_mod, _lrule)
                                    _reachable = _eval_rule(_combined, _state, _player, _slot_data)
                                    _lid = TTYD_LOCATION_TABLE.get(_lname)
                                    _sidebar_locs.append({
                                        "name": _lname,
                                        "reachable": _reachable,
                                        "checked": _lid in ctx.checked_locations if _lid is not None else False,
                                        "explain": _explain_rule_json(_combined, _state, _player, _slot_data),
                                    })
                        _dst_zone = MAP_BERO_TO_ZONE_NAME.get((current_room, current_bero),
                                                               f"{current_room}:{current_bero}")
                        _src_zone = None
                        _wt_raw = (ctx.slot_data or {}).get("warp_table", {})
                        if _wt_raw:
                            _dst_str = f"{current_room}:{current_bero}"
                            for _wk_s, _wv_s in _wt_raw.items():
                                if _wv_s == _dst_str:
                                    _sm, _sb = _wk_s.split(":", 1)
                                    # warp_table keys store the vanilla target's (map, bero),
                                    # not the source zone's own position. Reverse through
                                    # VANILLA_TARGET_TO_ZONE to get the actual source zone name.
                                    _vt_name = MAP_BERO_TO_ZONE_NAME.get((_sm, _sb))
                                    if _vt_name:
                                        _src_zone = VANILLA_TARGET_TO_ZONE.get(_vt_name, _vt_name)
                                    else:
                                        _src_zone = _wk_s
                                    break
                        # Fall back to vanilla pairing for zones not in the warp_table
                        if _src_zone is None:
                            _paired = ZONE_VANILLA_TARGET.get(_dst_zone, "")
                            _src_zone = _paired if _paired and _paired != "One Way" else None
                        _teleport = not (
                            ctx.previous_room and ctx.previous_bero
                            and _is_valid_loading_zone_transition(
                                ctx.previous_room, ctx.previous_bero,
                                current_room, current_bero,
                                _wt_raw,
                            )
                        )
                        if _teleport and ctx.previous_room and ctx.previous_bero:
                            logger.info(f"Fast travel detected: {ctx.previous_room}:{ctx.previous_bero} -> {current_room}:{current_bero} — no edge created")
                        await ctx.send_msgs([{
                            "cmd": "Bounce",
                            "tags": ["Tracker"],
                            "data": {
                                "type": "ttyd_loading_zone",
                                "room": current_room,
                                "bero": current_bero,
                                "region": region_name,
                                "dst_zone": _dst_zone,
                                "src_zone": _src_zone,
                                "zones": _sidebar_zones,
                                "locs": _sidebar_locs,
                                "teleport": _teleport,
                            }
                        }])
                        if ctx.room_logging_enabled:
                            ctx.on_print_json({"data": [{"type": "color", "color": "blue",
                                                         "text": f"{current_room}:{current_bero} - {region_name}"}]})
                            all_map_regions = MAP_TO_REGION_NAMES.get(current_room, set())
                            if region_name != "Unknown" and region_name in all_map_regions:
                                item_counts = _get_item_counts(ctx)
                                state = _SimpleState(item_counts, ctx.visited_regions)
                                slot_data = ctx.slot_data or {}
                                player = ctx.slot or 1
                                all_zone_parts: list[dict] = []
                                all_loc_parts: list[dict] = []
                                sorted_regions = sorted(all_map_regions,
                                                        key=lambda r: (r != region_name, r))
                                excluded_zone_tags: set[str] = set()
                                if not slot_data.get("blue_pipe_toggle"):
                                    excluded_zone_tags.add("Blue Pipe")
                                if slot_data.get("palace_skip"):
                                    excluded_zone_tags.add("Eight")
                                intra_reach_log = _intra_reachable(region_name, all_map_regions)
                                for other_region in sorted_regions:
                                    other_tag = REGION_NAME_TO_TAG.get(other_region)
                                    if other_tag is None:
                                        continue
                                    conn_modifier = intra_reach_log.get(other_region, {"__false__": True})
                                    for map_, bero, name, zone_rule in REGION_TAG_TO_ZONES.get(other_tag, []):
                                        if (map_, bero) == key:
                                            continue  # skip the zone the player just entered
                                        if excluded_zone_tags & ZONE_NAME_TO_TAGS.get(name, frozenset()):
                                            continue
                                        combined = _and_rules(conn_modifier, zone_rule)
                                        if all_zone_parts:
                                            all_zone_parts.append({"text": ", "})
                                        color = "green" if _eval_rule(combined, state, player, slot_data) else "red"
                                        all_zone_parts.append({"type": "color", "color": color, "text": name})
                                    for loc_name in REGION_TAG_TO_LOCATIONS.get(other_tag, []):
                                        loc_rule = LOCATION_RULES.get(loc_name)
                                        combined = _and_rules(conn_modifier, loc_rule)
                                        if all_loc_parts:
                                            all_loc_parts.append({"text": ", "})
                                        color = "green" if _eval_rule(combined, state, player, slot_data) else "red"
                                        all_loc_parts.append({"type": "color", "color": color, "text": loc_name})
                                if all_zone_parts:
                                    logger.info("")
                                    ctx.on_print_json({"data": all_zone_parts})
                                if all_loc_parts:
                                    logger.info("")
                                    ctx.on_print_json({"data": all_loc_parts})
                            logger.info("")
                            logger.info("")
                        ctx.previous_bero = current_bero
                    if ctx.previous_room != current_room:
                        ctx.previous_room = current_room
                        await ctx.send_msgs([{
                            "cmd": "Set",
                            "key": f"ttyd_room_{ctx.team}_{ctx.slot}",
                            "default": 0,
                            "want_reply": False,
                            "operations": [{"operation": "replace", "value": current_room}]
                        }])
                    await ctx.receive_items()
                    _current_item_count = len(ctx.items_received)
                    if _current_item_count != _prev_item_count:
                        _prev_item_count = _current_item_count
                        if ctx.current_region_name and ctx.visited_regions:
                            await _broadcast_item_update(ctx)
                    await ctx.check_ttyd_locations()
                    if (not _goombella_bootstrapped and not ctx.visited_regions
                            and GOOMBELLA_LOC_ID in ctx.locally_checked_location_ids):
                        _goombella_bootstrapped = True
                        await _send_region_visit(ctx, "Rogueport Center")
                    goal = ctx.slot_data.get("goal", 0)
                    if goal == 1: # Shadow Queen
                        if not ctx.finished_game and gsw_check(1708) >= 18:
                            await ctx.send_msgs([{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])
                    elif goal == 2: # Crystal Stars
                        star_count = dolphin.read_byte(0x8000323B)
                        if not ctx.finished_game and star_count <= 7 and star_count >= ctx.slot_data["goal_stars"]:
                            await ctx.send_msgs([{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])
                    else:
                        if not ctx.finished_game and gswf_check(5085):
                            await ctx.send_msgs([{"cmd": "StatusUpdate", "status": ClientStatus.CLIENT_GOAL}])
                    await asyncio.sleep(.5)
                except Exception as e:
                    logger.info(traceback.format_exc())
                    dolphin.un_hook()
                    ctx.dolphin_connected = False
                    await asyncio.sleep(1)
            else:
                await asyncio.sleep(1)
        else:
            try:
                logger.info("Attempting to connect to Dolphin...")
                dolphin.hook()
                if not dolphin.is_hooked():
                    logger.info("Connection to Dolphin failed... Attempting again")
                    ctx.dolphin_connected = False
                    await ctx.disconnect()
                    await asyncio.sleep(3)
                    continue
                if not validate_connection():
                    logger.info("Dolphin hooked but TTYD is not running. "
                                "Please load Paper Mario: The Thousand-Year Door.")
                    dolphin.un_hook()
                    ctx.dolphin_connected = False
                    await asyncio.sleep(5)
                    continue
                logger.info("Dolphin connected successfully.")
                ctx.dolphin_connected = True
            except Exception as e:
                dolphin.un_hook()
                logger.info("Connection to Dolphin failed... Attempting again")
                logger.error(traceback.format_exc())
                ctx.dolphin_connected = False
                await ctx.disconnect()
                await asyncio.sleep(3)
                continue

def trigger_death(ctx: TTYDContext):
    if ctx.slot is not None and dolphin.is_hooked() and ctx.dolphin_connected and validate_connection():
        ctx.death_sent = True
        dolphin.write_byte(0x8000323F, 1)


def launch(*args):
    async def main(args):
        if args.patch_file:
            await asyncio.create_task(_patch_and_run_game(args.patch_file))
        ctx = TTYDContext(args.connect, args.password)
        ctx.server_task = asyncio.create_task(server_loop(ctx), name="ServerLoop")
        if gui_enabled:
            if tracker_loaded:  # UT Connection
                ctx.run_generator()
            ctx.run_gui()
        ctx.run_cli()
        ctx.gl_sync_task = asyncio.create_task(ttyd_sync_task(ctx), name="Gauntlet Legends Sync Task")

        await ctx.exit_event.wait()
        ctx.server_address = None

        await ctx.shutdown()

    parser = get_base_parser()
    parser.add_argument("patch_file", default="", type=str, nargs="?", help="Path to an APTTYD file")
    args = parser.parse_args(args)

    import colorama

    colorama.just_fix_windows_console()
    asyncio.run(main(args))
    colorama.deinit()
