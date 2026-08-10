import typing
import json
import pkgutil
from enum import IntEnum

from BaseClasses import Region, EntranceType
from .Locations import TTYDLocation, shadow_queen, LocationData
from . import StateLogic, get_locations_by_tags, Goal
from .Rules import _build_single_rule
from rule_builder.rules import Has, True_, CanReachRegion, CanReachLocation

if typing.TYPE_CHECKING:
    from . import TTYDWorld


class ERGroup(IntEnum):
    GENERIC = 0
    DUNGEON_ENTRANCE = 1
    DUNGEON_EXIT = 2
    ONE_WAY = 3


# ---------------------------------------------------------------------------
# JSON loaders
# ---------------------------------------------------------------------------

def get_region_defs_from_json() -> list[dict]:
    """Load and return the list of region definitions from regions.json."""
    raw = pkgutil.get_data(__name__, "json/regions.json")
    if raw is None:
        raise FileNotFoundError("json/regions.json not found in apworld")
    return json.loads(raw.decode("utf-8"))


def get_zone_dict_from_json() -> dict[str, dict]:
    """Load zones.json and return a dict keyed by zone name."""
    raw = pkgutil.get_data(__name__, "json/zones.json")
    if raw is None:
        raise FileNotFoundError("json/zones.json not found in apworld")
    zone_defs = json.loads(raw.decode("utf-8"))
    return {z["name"]: z for z in zone_defs}


# ---------------------------------------------------------------------------
# Region / connection definitions
# ---------------------------------------------------------------------------

def get_regions_dict() -> dict[str, list[LocationData]]:
    """Return a mapping of region name → list of LocationData for that region."""
    return {
        "Rogueport":                               get_locations_by_tags("rogueport"),
        "Rogueport (Westside)":                    get_locations_by_tags("rogueport_westside"),
        "Rogueport Sewers":                        get_locations_by_tags("sewers"),
        "Rogueport Sewers Westside":               get_locations_by_tags("sewers_westside"),
        "Rogueport Sewers Westside Ground":        get_locations_by_tags("sewers_westside_ground"),
        "Petal Meadows (Left)":                    get_locations_by_tags("petal_left"),
        "Petal Meadows (Right)":                   get_locations_by_tags("petal_right"),
        "Hooktail's Castle":                       get_locations_by_tags("hooktails_castle"),
        "Boggly Woods":                            get_locations_by_tags("boggly_woods"),
        "Great Tree":                              get_locations_by_tags("great_tree"),
        "Glitzville":                              get_locations_by_tags("glitzville"),
        "Twilight Town":                           get_locations_by_tags("twilight_town"),
        "Twilight Trail":                          get_locations_by_tags("twilight_trail"),
        "Creepy Steeple":                          get_locations_by_tags("creepy_steeple"),
        "Keelhaul Key":                            get_locations_by_tags("keelhaul_key"),
        "Pirate's Grotto":                         get_locations_by_tags("pirates_grotto"),
        "Excess Express":                          get_locations_by_tags("excess_express"),
        "Riverside Station":                       get_locations_by_tags("riverside"),
        "Poshley Heights":                         get_locations_by_tags("poshley_heights"),
        "Fahr Outpost":                            get_locations_by_tags("fahr_outpost"),
        "X-Naut Fortress":                         get_locations_by_tags("xnaut_fortress"),
        "Palace of Shadow":                        get_locations_by_tags("palace"),
        "Palace of Shadow (Post-Riddle Tower)":    get_locations_by_tags("riddle_tower"),
        "Pit of 100 Trials":                       get_locations_by_tags("pit"),
        "Shadow Queen":                            shadow_queen,
        "Tattlesanity":                            get_locations_by_tags("tattle"),
    }


def get_region_connections_dict(world: "TTYDWorld") -> dict[tuple[str, str], typing.Any]:
    """
    Return all hard-coded region connections and their access rules.

    Keys are (source_region, target_region) tuples. Values are rule objects
    (True_() means always accessible). These connections are independent of
    loading-zone shuffle — they represent in-map traversal logic.
    """
    return {
        # --- Menu / top-level ---
        ("Menu", "Rogueport Center"):                                   True_(),
        ("Menu", "Tattlesanity"):                                       True_(),

        # --- Rogueport West ---
        ("Rogueport West Tall Pipe", "Rogueport West"):                 True_(),

        # --- Rogueport Blimp Pipe Area ---
        ("Rogueport Blimp Pipe Area", "Rogueport Blimp"):   True_(),
        ("Rogueport Blimp", "Rogueport Blimp Pipe Area"):   Has("Blimp Ticket"),

        # --- Rogueport Sewers East ---
        ("Rogueport Sewers East", "Rogueport Sewers East Bobbery Pipe"):        Has("Bobbery"),
        ("Rogueport Sewers East Bobbery Pipe", "Rogueport Sewers East"):        Has("Bobbery"),
        ("Rogueport Sewers East", "Rogueport Sewers East Fortune Pipe"):        Has("Paper Mode"),
        ("Rogueport Sewers East Fortune Pipe", "Rogueport Sewers East"):        True_(),
        ("Rogueport Sewers East", "Rogueport Sewers East Plane Mode"):          Has("Plane Mode"),
        ("Rogueport Sewers East Plane Mode", "Rogueport Sewers East"):          True_(),
        ("Rogueport Sewers East Top", "Rogueport Sewers East"):                 True_(),
        ("Rogueport Sewers East Top", "Rogueport Sewers East Fortune Pipe"):    Has("Yoshi"),
        ("Rogueport Sewers East Top", "Rogueport Sewers East Plane Mode"):      True_(),

        # --- Rogueport Sewers Blooper ---
        ("Rogueport Sewers Blooper", "Rogueport Sewers Blooper Pipe"):          True_(),
        ("Rogueport Sewers Blooper", "Rogueport Sewers Blooper House"):         StateLogic.Rules.ultra_boots(),
        ("Rogueport Sewers Blooper House", "Rogueport Sewers Blooper"):         StateLogic.Rules.ultra_boots(),

        # --- Rogueport Sewers Town ---
        ("Rogueport Sewers Town", "Rogueport Sewers Town Dazzle"):              StateLogic.Rules.fallen_pipe(),
        ("Rogueport Sewers Town Dazzle", "Rogueport Sewers Town"):              StateLogic.Rules.fallen_pipe(),
        ("Rogueport Sewers Town Teleporter", "Rogueport Sewers Town"):          True_(),
        ("Rogueport Sewers Town", "Rogueport Sewers Town Teleporter"):          True_(),

        # --- Rogueport Sewers West ---
        ("Rogueport Sewers West", "Rogueport Sewers West West"):                Has("Yoshi"),
        ("Rogueport Sewers West West", "Rogueport Sewers West"):                Has("Yoshi"),
        ("Rogueport Sewers West", "Rogueport Sewers West Bottom"):              True_(),
        ("Rogueport Sewers West West", "Rogueport Sewers West Bottom"):         True_(),
        ("Rogueport Sewers West Bottom", "Rogueport Sewers West West"):         StateLogic.Rules.ultra_boots(),
        ("Rogueport Sewers West West", "Rogueport Sewers West Fahr"):           StateLogic.Rules.ultra_hammer(),
        ("Rogueport Sewers West Fahr", "Rogueport Sewers West West"):           StateLogic.Rules.ultra_hammer(),

        # --- Rogueport Sewers Enemy Halls ---
        ("Rogueport Sewers East Enemy Hall", "Rogueport Sewers East Enemy Hall Barred Door"):   Has("Paper Mode"),
        ("Rogueport Sewers East Enemy Hall Barred Door", "Rogueport Sewers East Enemy Hall"):   Has("Paper Mode"),
        ("Rogueport Sewers West Enemy Hall", "Rogueport Sewers West Enemy Hall Flurrie"):       Has("Flurrie"),
        ("Rogueport Sewers West Enemy Hall Flurrie", "Rogueport Sewers West Enemy Hall"):       Has("Flurrie"),

        # --- Rogueport Sewers Warp Rooms ---
        # West warp room — Ultra Hammer needed to move between left/right; top always drops down
        ("Rogueport Sewers West Warp Room Left", "Rogueport Sewers West Warp Room Right"):      StateLogic.Rules.ultra_hammer(),
        ("Rogueport Sewers West Warp Room Right", "Rogueport Sewers West Warp Room Left"):      StateLogic.Rules.ultra_hammer(),
        ("Rogueport Sewers West Warp Room Left", "Rogueport Sewers West Warp Room Top"):        StateLogic.Rules.ultra_hammer(),
        ("Rogueport Sewers West Warp Room Top", "Rogueport Sewers West Warp Room Left"):        True_(),
        ("Rogueport Sewers West Warp Room Right", "Rogueport Sewers West Warp Room Top"):       StateLogic.Rules.ultra_hammer(),
        ("Rogueport Sewers West Warp Room Top", "Rogueport Sewers West Warp Room Right"):       True_(),
        # East warp room — identical layout/rules to west
        ("Rogueport Sewers East Warp Room Left", "Rogueport Sewers East Warp Room Right"):      StateLogic.Rules.ultra_hammer(),
        ("Rogueport Sewers East Warp Room Right", "Rogueport Sewers East Warp Room Left"):      StateLogic.Rules.ultra_hammer(),
        ("Rogueport Sewers East Warp Room Left", "Rogueport Sewers East Warp Room Top"):        StateLogic.Rules.ultra_hammer(),
        ("Rogueport Sewers East Warp Room Top", "Rogueport Sewers East Warp Room Left"):        True_(),
        ("Rogueport Sewers East Warp Room Right", "Rogueport Sewers East Warp Room Top"):       StateLogic.Rules.ultra_hammer(),
        ("Rogueport Sewers East Warp Room Top", "Rogueport Sewers East Warp Room Right"):       True_(),

        # --- Rogueport Black Key Room ---
        ("Rogueport Sewers Black Key Room", "Rogueport Sewers Black Key Room Puni Door"):       Has("Paper Mode"),
        ("Rogueport Sewers Black Key Room Puni Door", "Rogueport Sewers Black Key Room"):       Has("Paper Mode"),

        # --- Rogueport Second Chapter Entrance Room ---
        ("Rogueport Sewers Puni Room", "Rogueport Sewers Puni Room Exit"):                      True_(),

        # --- Entering the Pit (Pit not Randomized) ---
        ("Rogueport Sewers Pit Room", "Pit of 100 Trials"):                                     StateLogic.Rules.pit(),

        # --- Petal Meadows ---
        ("Petal Meadows Bridge West", "Petal Meadows Bridge East"):             True_(),

        # --- Hooktail's Castle ---
        # Drawbridge: Yoshi can cross bottom level eastward; plane glides west from top
        ("Hooktail's Castle Drawbridge East Bottom", "Hooktail's Castle Drawbridge West Bottom"):   True_(),
        ("Hooktail's Castle Drawbridge West Bottom", "Hooktail's Castle Drawbridge East Bottom"):   Has("Yoshi"),
        ("Hooktail's Castle Drawbridge East Top", "Hooktail's Castle Drawbridge East Bottom"):      True_(),
        ("Hooktail's Castle Drawbridge East Top", "Hooktail's Castle Drawbridge West Bottom"):      Has("Plane Mode"),
        ("Hooktail's Castle Drawbridge West Top", "Hooktail's Castle Drawbridge West Bottom"):      True_(),
        ("Hooktail's Castle Stair Switch Room Upper Level", "Hooktail's Castle Stair Switch Room"): True_(),
        ("Hooktail's Castle Life Shroom Room", "Hooktail's Castle Life Shroom Room Upper Level"):   StateLogic.Rules.partner_press_switch(),
        ("Hooktail's Castle Life Shroom Room Upper Level", "Hooktail's Castle Life Shroom Room"): True_(),
        ("Hooktail's Castle Central Staircase Upper Level", "Hooktail's Castle Central Staircase"): True_(),

        # --- Boggly Woods ---
        ("Boggly Woods Plane Panel Room", "Boggly Woods Plane Panel Room Upper"):                   Has("Plane Mode"),
        ("Boggly Woods Plane Panel Room Upper", "Boggly Woods Plane Panel Room"):                   True_(),
        ("Boggly Woods Outside Flurrie's House", "Boggly Woods Outside Flurrie's House Grass Area"):       Has("Paper Mode"),
        ("Boggly Woods Outside Flurrie's House Grass Area", "Boggly Woods Outside Flurrie's House"):       Has("Paper Mode"),
        ("Great Tree 100-Puni Pedestal Upper", "Great Tree 100-Puni Pedestal Lower"):       StateLogic.Rules.key_both(),

        # --- Glitzville ---
        ("Glitzville Promoter's Office Vent", "Glitzville Promoter's Office"):  True_(),

        # --- Twilight Trail ---
        ("Twilight Trail Dark Woods First Room North", "Twilight Trail Dark Woods First Room South"): Has("Paper Mode"),
        ("Twilight Trail Dark Woods First Room South", "Twilight Trail Dark Woods First Room North"): Has("Paper Mode"),

        # --- Creepy Steeple ---
        ("Creepy Steeple Main Hall Upper", "Creepy Steeple Main Hall"):         True_(),
        ("Creepy Steeple Main Hall Upper South", "Creepy Steeple Main Hall"):   True_(),
        ("Creepy Steeple Well Buzzy Room", "Creepy Steeple Well Buzzy Room Vivian"): Has("Vivian"),

        # --- Pirate's Grotto ---
        ("Pirate's Grotto Handle Room Canal", "Pirate's Grotto Handle Room"):           Has("Boat Mode"),
        ("Pirate's Grotto Sluice Gate Upper", "Pirate's Grotto Sluice Gate Upper Canal"):       Has("Boat Mode"),
        ("Pirate's Grotto Sluice Gate Upper Canal", "Pirate's Grotto Sluice Gate Upper"):       Has("Boat Mode"),
        ("Pirate's Grotto Sluice Gate Upper Canal", "Pirate's Grotto Sluice Gate Canal"):       True_(),
        ("Pirate's Grotto Toad Boat Room", "Pirate's Grotto Toad Boat Room East"): Has("Boat Mode") & Has("Plane Mode"),
        ("Pirate's Grotto Toad Boat Room East", "Pirate's Grotto Toad Boat Room"):  Has("Boat Mode"),

        # --- Riverside Station ---
        ("Riverside Station Ultra Boots Room Upper", "Riverside Station Ultra Boots Room"): StateLogic.Rules.ultra_boots() & Has("Paper Mode"),

        # --- Excess Express ---
        # Storage Car West is unlocked only after completing a chain of story prerequisites
        ("Excess Express Storage Car", "Excess Express Storage Car West"):
            CanReachRegion("Riverside Station Entrance")
            & Has("Elevator Key (Station)")
            & CanReachRegion("Excess Express Middle Passenger Car")
            & CanReachLocation("Excess Express Middle Passenger Car: Briefcase")
            & CanReachRegion("Excess Express Locomotive")
            & CanReachRegion("Excess Express Back Passenger Car")
            & CanReachRegion("Excess Express Front Passenger Car"),
        ("Excess Express Storage Car West", "Excess Express Storage Car"):  True_(),

        # --- X-Naut Fortress elevators ---
        # Progressive Elevator Key 1 covers floors G/B1/B2; key 2 (count 2) covers B2/B3/B4
        ("X-Naut Fortress Hall Ground Floor", "X-Naut Fortress Hall Sublevel One"):    Has("Progressive Elevator Key", 1),
        ("X-Naut Fortress Hall Sublevel One", "X-Naut Fortress Hall Ground Floor"):    Has("Progressive Elevator Key", 1),
        ("X-Naut Fortress Hall Ground Floor", "X-Naut Fortress Hall Sublevel Two"):    Has("Progressive Elevator Key", 1),
        ("X-Naut Fortress Hall Sublevel One", "X-Naut Fortress Hall Sublevel Two"):    Has("Progressive Elevator Key", 1),
        ("X-Naut Fortress Hall Sublevel Two", "X-Naut Fortress Hall Sublevel One"):    Has("Progressive Elevator Key", 1),
        ("X-Naut Fortress Hall Sublevel Two", "X-Naut Fortress Hall Sublevel Three"):  Has("Progressive Elevator Key", 2),
        ("X-Naut Fortress Hall Sublevel Three", "X-Naut Fortress Hall Sublevel Two"):  Has("Progressive Elevator Key", 2),
        ("X-Naut Fortress Hall Sublevel Two", "X-Naut Fortress Hall Sublevel Four"):   Has("Progressive Elevator Key", 2),
        ("X-Naut Fortress Hall Sublevel Four", "X-Naut Fortress Hall Sublevel Two"):   Has("Progressive Elevator Key", 2),
        ("X-Naut Fortress Hall Sublevel Three", "X-Naut Fortress Hall Sublevel Four"): Has("Progressive Elevator Key", 2),
        ("X-Naut Fortress Hall Sublevel Four", "X-Naut Fortress Hall Sublevel Three"): Has("Progressive Elevator Key", 2),

        # --- Palace of Shadow ---
        # Each Far Hallway has a post Riddle Tower variant
        ("Palace of Shadow Far Hallway One", "Palace of Shadow Far Hallway One Post Riddle Tower"): StateLogic.Rules.riddle_tower(),
        ("Palace of Shadow Far Hallway 2",   "Palace of Shadow Far Hallway 2 Post Riddle"):         StateLogic.Rules.riddle_tower(),
        ("Palace of Shadow Far Hallway 3",   "Palace of Shadow Far Hallway 3 Post Riddle"):         StateLogic.Rules.riddle_tower(),
        ("Palace of Shadow Far Hallway 4",   "Palace of Shadow Far Hallway 4 Post Riddle"):         StateLogic.Rules.riddle_tower(),
        ("Palace of Shadow Far Backroom 2",     "Palace of Shadow Far Backroom 2 Top"):             Has("Bobbery"),
        ("Palace of Shadow Far Backroom 2 Top", "Palace of Shadow Far Backroom 2"):                 True_(),
        # Final staircase → Shadow Queen (standard route)
        ("Palace of Shadow Final Staircase", "Shadow Queen"):
            StateLogic.Rules.PalaceAccess(world.options.goal_stars.value, world.options.star_shuffle.value),
        # Direct TTYD → Shadow Queen shortcut used when palace_skip is enabled
        ("TTYD", "Shadow Queen"):
            StateLogic.Rules.PalaceAccess(world.options.goal_stars.value, world.options.star_shuffle.value),
    }


# ---------------------------------------------------------------------------
# Region creation
# ---------------------------------------------------------------------------

def create_regions(world: "TTYDWorld") -> None:
    """
    Create all Archipelago Region objects for the TTYD world.

    The Menu region is always created. All other regions come from regions.json.
    Regions belonging to excluded chapters (or chapter 8 when palace_skip is on)
    are skipped and their locations added to disabled_locations instead.
    """
    menu_region = Region("Menu", world.player, world.multiworld)
    world.multiworld.regions.append(menu_region)

    for region in get_region_defs_from_json():
        name = region["name"]
        tag = region["tag"]
        locations = get_locations_by_tags(tag)

        skip = name in world.excluded_regions or (world.options.palace_skip and region["chapter"] == "Eight")
        if skip:
            # Collect disabled locations so items are not placed here
            world.disabled_locations.update(
                loc.name for loc in locations if loc.name not in world.disabled_locations
            )
        else:
            create_region(world, name, locations)


def create_region(world: "TTYDWorld", name: str, locations: list[LocationData]) -> None:
    """Create a single Region and register it with the multiworld."""
    reg = Region(name, world.player, world.multiworld)
    reg.add_locations(
        {loc.name: loc.id for loc in locations if loc.name not in world.disabled_locations},
        TTYDLocation,
    )
    world.multiworld.regions.append(reg)


# ---------------------------------------------------------------------------
# Region connections (loading-zone graph)
# ---------------------------------------------------------------------------

# Chapter names in order; index corresponds to chapter number (0 = Prologue)
_CHAPTERS = ["Prologue", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight"]

# Palace of Shadow sub-regions that must be bypassed when palace_skip is active
_PALACE_REGIONS = [
    "Palace of Shadow Far Hallway One", "Palace of Shadow Far Hallway One Post Riddle Tower",
    "Palace of Shadow Far Hallway 2",   "Palace of Shadow Far Hallway 2 Post Riddle",
    "Palace of Shadow Far Hallway 3",   "Palace of Shadow Far Hallway 3 Post Riddle",
    "Palace of Shadow Far Hallway 4",   "Palace of Shadow Far Hallway 4 Post Riddle",
    "Palace of Shadow Far Backroom 2",  "Palace of Shadow Far Backroom 2 Top",
    "Palace of Shadow Final Staircase",
]


def connect_regions(world: "TTYDWorld") -> None:
    """
    Build the full loading-zone connection graph for the TTYD world.

    Connections fall into four categories processed in order:
      1. Vanilla  — fixed connections unchanged by loading-zone shuffle.
      2. One-way  — cyclic chain of one-directional warps (e.g. grates).
      3. Dungeon  — paired entrance/exit swaps when dungeon_shuffle is on.
      4. Generic  — bidirectional zone pairs handed to AP's entrance randomizer.

    Generic zones have their ER exits and ER targets created here; the actual
    randomization and warp_table population happens in World.connect_entrances.
    """
    zones = get_zone_dict_from_json()
    tag_to_region = get_region_name_by_tag()

    one_way: list[dict] = []
    vanilla: list[dict] = []
    dungeon_entrance: list[dict] = []
    dungeon_exit: list[dict] = []
    generic: list[dict] = []

    connections_dict = get_region_connections_dict(world)

    # ------------------------------------------------------------------
    # Step 1 — Wire up hard-coded (non-zone) region connections
    # ------------------------------------------------------------------
    for (source, target), rule in connections_dict.items():
        # Skip connections involving excluded regions
        if source in world.excluded_regions or target in world.excluded_regions:
            continue
        # TTYD → Shadow Queen shortcut is only used when palace_skip is enabled
        if source == "TTYD" and target == "Shadow Queen" and not world.options.palace_skip:
            continue
        # Palace sub-regions are bypassed entirely when palace_skip is on
        if world.options.palace_skip and (source in _PALACE_REGIONS or target in _PALACE_REGIONS):
            continue

        source_region = world.multiworld.get_region(source, world.player)
        target_region = world.multiworld.get_region(target, world.player)
        world.create_entrance(source_region, target_region, rule)

    # ------------------------------------------------------------------
    # Step 2 — Categorise zones from zones.json
    # ------------------------------------------------------------------
    for z in zones.values():
        if world.options.palace_skip and any(tag == "Eight" for tag in z["tags"]):
            continue  # Entire palace chapter omitted for palace skip

        if (not world.options.blue_pipe_toggle) and any(tag == "Blue Pipe" for tag in z["tags"]):
            continue  # Skip blue pipe zones when blue_pipe_toggle is off


        limited_zone = any(
            tag in _CHAPTERS and _CHAPTERS.index(tag) in world.limited_chapters
            for tag in z["tags"]
        )

        is_vanilla = "vanilla" in z["tags"] or not world.options.loading_zone_shuffle or limited_zone
        if is_vanilla:
            vanilla.append(z)
        elif world.options.dungeon_shuffle and any(tag == "Dungeon Entrance" for tag in z["tags"]):
            dungeon_entrance.append(z)
        elif world.options.dungeon_shuffle and any(tag == "Dungeon Exit" for tag in z["tags"]):
            dungeon_exit.append(z)
        elif z["target"] == "One Way":
            one_way.append(z)
        else:
            generic.append(z)

    # ------------------------------------------------------------------
    # Step 3 — Wire vanilla connections
    # ------------------------------------------------------------------
    for src in vanilla:
        if src["target"] not in ("", "One Way", "filler"):
            dst = zones[src["target"]]
            src_region = tag_to_region[src["region"]]
            dst_region = tag_to_region[dst["region"]]
            rules_json = src.get("rules")
            rule = build_rule_lambda(rules_json, world)
            source_region = world.multiworld.get_region(src_region, world.player)
            target_region = world.multiworld.get_region(dst_region, world.player)
            ent = world.create_entrance(source_region, target_region, rule, src["name"])
            if ent and rules_json and world.explicit_indirect_conditions:
                for region in _collect_region_deps_from_rule(rules_json, world):
                    world.multiworld.register_indirect_condition(region, ent)
        elif src["target"] == "One Way":
            # One-way vanilla connections go from src_region → region (not dst)
            source = tag_to_region.get(src["src_region"])
            target = tag_to_region.get(src["region"])
            rules_json = src.get("rules")
            rule = build_rule_lambda(rules_json, world)
            source_region = world.multiworld.get_region(source, world.player)
            target_region = world.multiworld.get_region(target, world.player)
            ent = world.create_entrance(source_region, target_region, rule, src["name"])
            if ent and rules_json and world.explicit_indirect_conditions:
                for region in _collect_region_deps_from_rule(rules_json, world):
                    world.multiworld.register_indirect_condition(region, ent)

    # ------------------------------------------------------------------
    # Step 4 — Create ER exits and targets for all randomizable zones
    # ------------------------------------------------------------------
    for zone in one_way:
        _setup_er_zone_one_way(world, zone, tag_to_region, ERGroup.ONE_WAY)
    for zone in dungeon_entrance:
        _setup_er_zone(world, zone, tag_to_region, ERGroup.DUNGEON_ENTRANCE)
    for zone in dungeon_exit:
        _setup_er_zone(world, zone, tag_to_region, ERGroup.DUNGEON_EXIT)
    for zone in generic:
        _setup_er_zone(world, zone, tag_to_region, ERGroup.GENERIC)


def _setup_er_zone(world: "TTYDWorld", zone: dict, tag_to_region: dict[str, str], group: int) -> None:
    """
    Create a paired TWO_WAY ER exit and ER target for a zone to be randomized.

    The exit carries the zone's access rule. Both exit and target are named after
    the zone so that coupled mode can find the reverse pairing.
    """
    region_name = tag_to_region[zone["region"]]
    region = world.multiworld.get_region(region_name, world.player)

    exit_ent = region.create_exit(zone["name"])
    _apply_zone_rule(world, zone, exit_ent)
    exit_ent.randomization_type = EntranceType.TWO_WAY
    exit_ent.randomization_group = group

    er_target = region.create_er_target(zone["name"])
    er_target.randomization_type = EntranceType.TWO_WAY
    er_target.randomization_group = group


def _setup_er_zone_one_way(world: "TTYDWorld", zone: dict, tag_to_region: dict[str, str], group: int) -> None:
    """
    Create a ONE_WAY ER exit and ER target for a zone to be randomized.

    The exit is placed in the zone's source region; the ER target is placed in
    the zone's landing region (where the player arrives). Coupling does not apply
    to ONE_WAY entrances, so naming conventions differ from TWO_WAY.
    """
    src_region_name = tag_to_region[zone["src_region"]]
    src_region = world.multiworld.get_region(src_region_name, world.player)
    landing_region_name = tag_to_region[zone["region"]]
    landing_region = world.multiworld.get_region(landing_region_name, world.player)

    exit_ent = src_region.create_exit(zone["name"])
    _apply_zone_rule(world, zone, exit_ent)
    exit_ent.randomization_type = EntranceType.ONE_WAY
    exit_ent.randomization_group = group

    er_target = landing_region.create_er_target(zone["name"])
    er_target.randomization_type = EntranceType.ONE_WAY
    er_target.randomization_group = group


def register_indirect_connections(world: "TTYDWorld") -> None:
    """Indirect conditions are auto-registered by create_entrance when explicit_indirect_conditions is True."""
    pass


# ---------------------------------------------------------------------------
# Zone / rule helpers
# ---------------------------------------------------------------------------

def _collect_region_deps_from_rule(rule_json: dict, world: "TTYDWorld") -> list[Region]:
    """Recursively collect Regions referenced by can_reach_region in a rule JSON."""
    result = []
    if "can_reach_region" in rule_json:
        result.append(world.multiworld.get_region(rule_json["can_reach_region"], world.player))
    for key in ("and", "or"):
        for sub in rule_json.get(key, []):
            result.extend(_collect_region_deps_from_rule(sub, world))
    return result


def _apply_zone_rule(world: "TTYDWorld", zone: dict, exit_ent) -> None:
    """Set zone access rule on exit_ent and register region indirect conditions."""
    rules = zone.get("rules")
    if not rules:
        return
    exit_ent.access_rule = build_rule_lambda(rules, world)
    if world.explicit_indirect_conditions:
        for region in _collect_region_deps_from_rule(rules, world):
            world.multiworld.register_indirect_condition(region, exit_ent)


def build_rule_lambda(rule_json: dict | None, world: "TTYDWorld"):
    """Convert a JSON rule dict into a callable rule object (True_() if None)."""
    if rule_json is None or (rule_json == {"Has": "Contact Lens"} and world.options.open_westside):
        return True_()
    return _build_single_rule(rule_json, world)


def get_region_name_by_tag() -> dict[str, str]:
    """Return a mapping of region tag → region name from regions.json."""
    return {r["tag"]: r["name"] for r in get_region_defs_from_json()}
