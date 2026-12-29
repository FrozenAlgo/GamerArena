from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Station:
    id: str
    display_name: str
    rate: int
    billing_unit: str
    capacity: int
    description: str
    accent: str
    tagline: str


@dataclass(frozen=True)
class GameTitle:
    title: str
    genre: str
    platforms: tuple[str, ...]


STATIONS: tuple[Station, ...] = (
    Station(
        id="ps5",
        display_name="PlayStation 5",
        rate=500,
        billing_unit="hour",
        capacity=6,
        description="4K HDR couch gaming with DualSense controllers and local co-op favorites.",
        accent="indigo",
        tagline="Console Lounge",
    ),
    Station(
        id="xbox",
        display_name="Xbox Series X",
        rate=450,
        billing_unit="hour",
        capacity=4,
        description="High-refresh racing, sports, and Game Pass matchups on big screens.",
        accent="emerald",
        tagline="Console Lounge",
    ),
    Station(
        id="pc gaming",
        display_name="PC Gaming Rig",
        rate=400,
        billing_unit="hour",
        capacity=12,
        description="Esports-ready desktops built for competitive FPS, MOBA, and ranked squads.",
        accent="cyan",
        tagline="Esports Arena",
    ),
    Station(
        id="vr",
        display_name="VR Pod",
        rate=700,
        billing_unit="session",
        capacity=3,
        description="Immersive room-scale virtual reality with dedicated motion tracking space.",
        accent="violet",
        tagline="Immersive Zone",
    ),
    Station(
        id="arcade",
        display_name="Arcade Zone",
        rate=200,
        billing_unit="session",
        capacity=8,
        description="Classic fighters, retro cabinets, and quick head-to-head challenges.",
        accent="amber",
        tagline="Retro Corner",
    ),
)

STATION_BY_ID: dict[str, Station] = {station.id: station for station in STATIONS}

GAMES: dict[str, int] = {station.id: station.rate for station in STATIONS}

STATION_ALIASES: dict[str, str] = {
    "ps5": "ps5",
    "playstation 5": "ps5",
    "playstation": "ps5",
    "ps 5": "ps5",
    "xbox": "xbox",
    "xbox series x": "xbox",
    "pc gaming": "pc gaming",
    "pc": "pc gaming",
    "pc gaming rig": "pc gaming",
    "gaming pc": "pc gaming",
    "vr": "vr",
    "vr pod": "vr",
    "virtual reality": "vr",
    "arcade": "arcade",
    "arcade zone": "arcade",
}

GAME_LIBRARY: tuple[GameTitle, ...] = (
    GameTitle("Minecraft", "Sandbox", ("PC", "PS5", "Xbox")),
    GameTitle("Fortnite", "Battle Royale", ("PC", "PS5", "Xbox")),
    GameTitle("Grand Theft Auto V", "Action", ("PC", "PS5", "Xbox")),
    GameTitle("EA Sports FC 26", "Sports", ("PS5", "Xbox", "PC")),
    GameTitle("Call of Duty: Black Ops 7", "FPS", ("PS5", "Xbox", "PC")),
    GameTitle("Roblox", "Sandbox", ("PC", "Xbox", "PS5")),
    GameTitle("Rocket League", "Sports", ("PC", "PS5", "Xbox")),
    GameTitle("Valorant", "FPS", ("PC",)),
    GameTitle("Counter-Strike 2", "FPS", ("PC",)),
    GameTitle("League of Legends", "MOBA", ("PC",)),
    GameTitle("Apex Legends", "Battle Royale", ("PC", "PS5", "Xbox")),
    GameTitle("Overwatch 2", "FPS", ("PC", "PS5", "Xbox")),
    GameTitle("Forza Horizon 5", "Racing", ("Xbox", "PC")),
    GameTitle("Rainbow Six Siege", "FPS", ("PC", "PS5", "Xbox")),
    GameTitle("Elden Ring", "RPG", ("PC", "PS5", "Xbox")),
    GameTitle("Red Dead Redemption 2", "Action", ("PC", "PS5", "Xbox")),
    GameTitle("Marvel's Spider-Man 2", "Action", ("PS5", "PC")),
    GameTitle("God of War Ragnarök", "Action", ("PS5", "PC")),
    GameTitle("Tekken 8", "Fighting", ("PS5", "Xbox", "PC")),
    GameTitle("Mortal Kombat 1", "Fighting", ("PS5", "Xbox", "PC")),
)

GAME_TITLES: list[str] = [game.title for game in GAME_LIBRARY]


def resolve_station_id(raw_name: str) -> str | None:
    """Resolve user or model text into a canonical station ID."""
    normalized = " ".join(raw_name.strip().lower().split())
    return STATION_ALIASES.get(normalized)
