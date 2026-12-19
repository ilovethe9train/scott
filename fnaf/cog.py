from __future__ import annotations

import asyncio
import json
import random
import time
import uuid
from datetime import datetime, timezone
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands
try:
    from PIL import Image, ImageDraw, ImageFilter
except ImportError:  # Pillow is declared in pyproject; keep a safe fallback during upgrades.
    Image = ImageDraw = ImageFilter = None
from discord.ext import commands

ROOT = Path(__file__).parent
EXPORT = ROOT / "assets" / "original_export"
RESOURCE = EXPORT / "resources"
COMMUNITY_NIGHTS_FILE = ROOT / "community_nights.json"
COMMUNITY_MONSTERS_FILE = ROOT / "community_monsters.json"
MONSTER_ASSET_DIR = ROOT / "assets" / "community_monsters"
NIGHT_ASSET_DIR = ROOT / "assets" / "community_nights"
PRIVATE_LIBRARY_DIR = ROOT / "private_libraries"
PRIVATE_MONSTER_ASSET_DIR = ROOT / "assets" / "private_monsters"

# The supplied Clickteam project exposes these concepts by name:
# "bonie AI", "chica AI", "freddy AI", "foxy AI", "fox progress",
# "power left", "usage meter", "time of day", "minute counter",
# "ready to attack left/right", "control room view", "control room follow",
# "freddy got in", "power down", and the camera names.  The event sheet
# itself is serialized, so this file reconstructs the remaining behavior.
NIGHT_SECONDS = 535.0  # 8:55 real-time shift
AI_INTERVAL = 4.97
UI_INTERVAL = 1.25  # Discord message edits emulate a live game screen without hammering rate limits.
DOOR_ATTACK_DELAY = 4.97
DOOR_RETREAT_DELAY = 5.0
FOXY_RUN_SECONDS = 3.0
POWER_OUT_GRACE = (7.0, 18.0)

CAMERAS: dict[str, dict[str, object]] = {
    "1A": {"name": "Show Stage", "base": "0002.png", "frames": {"Bonnie": "0019.png", "Chica": "0068.png", "Freddy": "0223.png"}},
    "1B": {"name": "Dining Area", "base": "0048.png", "frames": {"Bonnie": "0090.png", "Chica": "0215.png", "Freddy": "0120.png"}},
    "1C": {"name": "Pirate Cove", "base": "0066.png", "foxy": ("0066.png", "0211.png", "0240.png", "0338.png")},
    "2A": {"name": "West Hall", "base": "0043.png", "frames": {"Bonnie": "0244.png"}},
    "2B": {"name": "West Hall Corner", "base": "0241.png", "frames": {"Bonnie": ("0284.png", "0286.png", "0288.png", "0290.png")}},
    "3": {"name": "Supply Closet", "base": "0041.png", "frames": {"Bonnie": "0354.png"}},
    "4A": {"name": "East Hall", "base": "0044.png", "frames": {"Chica": "0484.png", "Freddy": "0486.png"}},
    "4B": {"name": "East Hall Corner", "base": "0083.png", "frames": {"Chica": "0493.png", "Freddy": "0485.png"}},
    "5": {"name": "Backstage", "base": "0494.png", "frames": {"Bonnie": "0478.png"}},
    "6": {"name": "Kitchen", "base": "0012.png", "audio_only": True},
    "7": {"name": "Restrooms", "base": "0217.png", "frames": {"Chica": "0220.png", "Freddy": "0219.png"}},
}

# Room graph recovered from the camera labels in the supplied project.
BONNIE_ROUTE = ("1A", "1B", "5", "3", "2A", "2B", "LEFT_DOOR")
CHICA_ROUTE = ("1A", "1B", "7", "6", "4A", "4B", "RIGHT_DOOR")
FREDDY_ROUTE = ("1A", "1B", "7", "6", "4A", "4B")

# Night tables use the familiar 0-20 AI scale. The source itself labels the
# bands as easy (0-2), medium (3-6), hard (7-12), and extreme (12+).
NIGHT_AI: dict[int, dict[str, int]] = {
    1: {"Bonnie": 3, "Chica": 1, "Freddy": 0, "Foxy": 1},
    2: {"Bonnie": 5, "Chica": 3, "Freddy": 1, "Foxy": 2},
    3: {"Bonnie": 7, "Chica": 5, "Freddy": 2, "Foxy": 4},
    4: {"Bonnie": 10, "Chica": 8, "Freddy": 5, "Foxy": 6},
    5: {"Bonnie": 12, "Chica": 10, "Freddy": 7, "Foxy": 8},
    6: {"Bonnie": 15, "Chica": 14, "Freddy": 12, "Foxy": 10},
}

JUMPSCARES = {
    "Bonnie": "0291.png",
    "Chica": "0228.png",
    "Freddy": "0442.png",
    "Foxy": "0440.png",
    "POWER": "0548.png",
    "Golden Freddy": "0555.png",
}

OFFICE_BASE = "0039.png"
OFFICE_BONNIE = "0478.png"
OFFICE_CHICA = "0493.png"
OFFICE_FREDDY = "0489.png"
OFFICE_FOXY = "0396.png"

AUDIO = {
    "run": "run",
    "pirate": "pirate song2",
    "powerdown": "powerdown",
    "door": "DOOR_POUNDING_ME_D0291401",
    "scream": "XSCREAM",
    "static": "static",
}


def now() -> float:
    return time.monotonic()


@dataclass
class Night:
    owner_id: int
    night: int = 1
    custom_ai: Optional[dict[str, int]] = None
    custom_power: float = 99.0
    power_drain_multiplier: float = 1.0
    custom_duration: float = NIGHT_SECONDS
    custom_monsters: list[dict] = field(default_factory=list)
    custom_monster_mode: str = "add"
    custom_background_path: Optional[str] = None
    danger_message: str = ""
    custom_monster_positions: dict[str, int] = field(default_factory=dict)
    custom_monster_arrivals: dict[str, float] = field(default_factory=dict)
    started: float = field(default_factory=now)
    last_ai: float = field(default_factory=now)
    last_power: float = field(default_factory=now)
    last_render: float = 0.0
    power: float = 99.0
    left_door: bool = False
    right_door: bool = False
    left_light: bool = False
    right_light: bool = False
    monitor: bool = False
    camera: str = "1A"
    positions: dict[str, int] = field(default_factory=lambda: {"Bonnie": 0, "Chica": 0, "Freddy": 0})
    door_arrival: dict[str, float] = field(default_factory=dict)
    door_checked_at: dict[str, float] = field(default_factory=dict)
    last_move: dict[str, float] = field(default_factory=dict)
    foxy_last_run: float = 0.0
    foxy_stage: int = 0
    foxy_run_at: float = 0.0
    foxy_hits: int = 0
    power_out_at: float = 0.0
    power_out_deadline: float = 0.0
    over: bool = False
    won: bool = False
    reason: str = ""
    attacker: str = ""
    cue: str = "The office fan hums quietly."
    last_freddy_room: str = "1A"
    golden_freddy: bool = False
    golden_freddy_chance: float = 0.0
    last_camera_before_lower: str = "1A"
    left_light_until: float = 0.0
    right_light_until: float = 0.0
    golden_freddy_triggered: bool = False
    last_cue_key: str = ""
    message: Optional[discord.Message] = None
    task: Optional[asyncio.Task] = None

    @property
    def elapsed(self) -> float:
        return max(0.0, now() - self.started)

    @property
    def hour(self) -> int:
        return min(6, int(self.elapsed / (self.custom_duration / 6)))

    @property
    def clock(self) -> str:
        return "12 AM" if self.hour == 0 else f"{self.hour} AM"

    @property
    def usage(self) -> int:
        return 1 + int(self.left_door) + int(self.right_door) + int(self.left_light) + int(self.right_light) + int(self.monitor)

    def ai_level(self, character: str) -> int:
        if self.custom_monster_mode == "replace":
            if character == "Bonnie" and any(m.get("route") == "left" for m in self.custom_monsters):
                return 0
            if character == "Chica" and any(m.get("route") == "right" for m in self.custom_monsters):
                return 0
        if self.custom_ai is not None:
            return max(0, min(20, self.custom_ai.get(character, 0)))
        # The original project stores a separate AI value for each character.
        # These per-night defaults are reconstructed estimates; Custom Night
        # values are supplied directly by the player on the original 0–20 scale.
        return NIGHT_AI[min(6, max(1, self.night))][character]

    def roll_ai(self, character: str) -> bool:
        level = self.ai_level(character)
        return level > 0 and random.randint(1, 20) <= level

    def finish(self, won: bool, reason: str, attacker: str = "") -> None:
        if self.over:
            return
        self.over, self.won = True, won
        self.reason, self.attacker = reason, attacker

    def current_room(self, character: str) -> str:
        route = {"Bonnie": BONNIE_ROUTE, "Chica": CHICA_ROUTE, "Freddy": FREDDY_ROUTE}[character]
        return route[self.positions[character]]

    def move_character(self, character: str) -> None:
        route = {"Bonnie": BONNIE_ROUTE, "Chica": CHICA_ROUTE, "Freddy": FREDDY_ROUTE}[character]
        pos = self.positions[character]
        if pos >= len(route) - 1:
            return
        self.positions[character] = pos + 1
        self.cue = {
            "Bonnie": "A faint movement comes from the west side.",
            "Chica": "A distant metallic sound comes from the east side.",
            "Freddy": "Something heavy moved somewhere in the building.",
        }[character]
        room = route[self.positions[character]]
        if room in ("LEFT_DOOR", "RIGHT_DOOR"):
            self.door_arrival[character] = now()

    def retreat(self, character: str) -> None:
        self.positions[character] = max(0, self.positions[character] - 1)
        self.door_arrival.pop(character, None)

    def drain_power(self, stamp: float) -> None:
        if self.left_light and stamp >= self.left_light_until:
            self.left_light = False
        if self.right_light and stamp >= self.right_light_until:
            self.right_light = False
        dt = min(8.0, max(0.0, stamp - self.last_power))
        self.last_power = stamp
        # FNAF's usage meter is additive: each active bar increases the drain.
        # One bar is approximately 0.11 percentage points/second; additional
        # bars add approximately the same amount. This is an approximation of
        # the serialized project's power-left/per-second event logic.
        drain_per_second = 0.11 * max(1, self.usage) * self.power_drain_multiplier
        self.power = max(0.0, self.power - drain_per_second * dt)
        if self.power <= 0 and not self.power_out_at and not self.over:
            self.left_door = self.right_door = False
            self.left_light = self.right_light = self.monitor = False
            self.power_out_at = stamp
            self.power_out_deadline = stamp + random.uniform(*POWER_OUT_GRACE)
            self.cue = "POWER OUT. The office falls silent."

    def _move_to(self, character: str, next_position: int) -> None:
        route = {"Bonnie": BONNIE_ROUTE, "Chica": CHICA_ROUTE, "Freddy": FREDDY_ROUTE}[character]
        self.positions[character] = max(0, min(len(route) - 1, next_position))
        room = route[self.positions[character]]
        self.last_move[character] = now()
        if room in ("LEFT_DOOR", "RIGHT_DOOR"):
            self.door_arrival[character] = now()
            self.door_checked_at[character] = now()
        self.cue = {
            "Bonnie": "A faint movement comes from the west side.",
            "Chica": "A metallic movement echoes from the east side.",
            "Freddy": "A heavy movement can be heard somewhere in the restaurant.",
        }[character]

    def _advance_route(self, character: str) -> None:
        route = {"Bonnie": BONNIE_ROUTE, "Chica": CHICA_ROUTE, "Freddy": FREDDY_ROUTE}[character]
        pos = self.positions[character]
        if pos < len(route) - 1:
            self._move_to(character, pos + 1)

    def _at_door(self, character: str) -> bool:
        room = self.current_room(character)
        return room in ("LEFT_DOOR", "RIGHT_DOOR")

    def move_bonnie(self) -> None:
        if self._at_door("Bonnie") or not self.roll_ai("Bonnie"):
            return
        room = self.current_room("Bonnie")
        if room == "1B":
            # The backstage/closet branch is the west-side route. The other
            # branch proceeds through the west hall and its corner.
            if random.random() < 0.55:
                self._move_to("Bonnie", 2)  # Backstage
            else:
                self._move_to("Bonnie", 4)  # West Hall
            return
        self._advance_route("Bonnie")

    def move_chica(self) -> None:
        if self._at_door("Chica") or not self.roll_ai("Chica"):
            return
        self._advance_route("Chica")

    def move_freddy(self) -> None:
        room = self.current_room("Freddy")
        # Freddy's east-corner state is special: watching his camera holds him,
        # while lowering the monitor with the right door open gives him a move.
        if self.monitor and self.camera == room:
            return
        if not self.roll_ai("Freddy"):
            return
        if room == "4B":
            if self.right_door:
                self.cue = "Freddy is waiting at the East Hall Corner."
                return
            if not self.monitor:
                self.finish(False, "Freddy entered the office from the East Hall Corner.", "Freddy")
            return
        self._advance_route("Freddy")

    def move_foxy(self, stamp: float) -> None:
        if self.foxy_run_at:
            return
        # Foxy is more likely to progress when the player neglects Pirate Cove.
        # The original project exposes a separate fox-progress/activity pair.
        if self.foxy_stage < 3 and self.roll_ai("Foxy"):
            watching_cove = self.monitor and self.camera == "1C"
            if not watching_cove:
                self.foxy_stage = min(3, self.foxy_stage + 1)
                self.cue = ("The Pirate Cove curtains have shifted.",
                            "Foxy is leaning out of the curtains.",
                            "Foxy has left Pirate Cove.")[min(2, self.foxy_stage - 1)]
        if self.foxy_stage >= 3:
            self.foxy_run_at = stamp + FOXY_RUN_SECONDS
            self.cue = "FOOTSTEPS! Foxy is sprinting down the West Hall!"

    def resolve_doors(self, stamp: float) -> None:
        for character, side in (("Bonnie", "left"), ("Chica", "right")):
            door_room = "LEFT_DOOR" if side == "left" else "RIGHT_DOOR"
            if self.current_room(character) != door_room:
                continue
            closed = self.left_door if side == "left" else self.right_door
            arrived = self.door_arrival.setdefault(character, stamp)
            if not closed and stamp - arrived >= DOOR_ATTACK_DELAY:
                self.finish(False, f"{character} entered through the open {side} doorway.", character)
                return
            if closed and stamp - arrived >= DOOR_RETREAT_DELAY:
                self.retreat(character)
                self.cue = f"{character} moved away from the {side} door."

        if self.current_room("Freddy") == "4B":
            if self.right_door:
                self.cue = "Freddy is waiting at the East Hall Corner."
            elif not self.monitor:
                self.finish(False, "Freddy entered the office from the East Hall Corner.", "Freddy")

    def resolve_foxy(self, stamp: float) -> None:
        if not self.foxy_run_at or stamp < self.foxy_run_at:
            return
        self.foxy_run_at = 0.0
        self.foxy_stage = 0
        self.foxy_last_run = stamp
        if self.left_door:
            damage = min(10.0, 5.0 + self.foxy_hits * 1.5)
            self.foxy_hits += 1
            self.power = max(0.0, self.power - damage)
            self.cue = f"BANG! Foxy struck the left door. {damage:.1f}% power lost."
        else:
            self.finish(False, "Foxy sprinted through the open left doorway.", "Foxy")

    def maybe_golden_freddy(self) -> None:
        if self.golden_freddy_triggered or not self.monitor or self.camera != "2B":
            return
        if random.random() < 0.002:
            self.golden_freddy_triggered = True
            self.cue = "The East Hall Corner image flickers into an unfamiliar yellow face."

    def tick_custom_monsters(self, stamp: float) -> None:
        for monster in self.custom_monsters:
            mid = str(monster.get("id", ""))
            if not mid or self.over:
                continue
            level = max(0, min(20, int(monster.get("ai", 0))))
            route = monster.get("route", "left")
            door_room = "LEFT_DOOR" if route == "left" else "RIGHT_DOOR"
            position = self.custom_monster_positions.get(mid, 0)
            if position < 3 and level and random.randint(1, 20) <= level:
                position += 1
                self.custom_monster_positions[mid] = position
                if position == 3:
                    self.custom_monster_arrivals[mid] = stamp
                    warning = str(monster.get("danger_message", "")).strip()[:100]
                    self.cue = warning or f"You hear {monster.get('name', 'something')} approaching the {route} doorway."
            if position >= 3:
                closed = self.left_door if route == "left" else self.right_door
                arrived = self.custom_monster_arrivals.setdefault(mid, stamp)
                if closed and stamp - arrived >= DOOR_RETREAT_DELAY:
                    self.custom_monster_positions[mid] = 1
                    self.custom_monster_arrivals.pop(mid, None)
                elif not closed and stamp - arrived >= max(1.0, min(20.0, float(monster.get("attack_delay", DOOR_ATTACK_DELAY)))):
                    self.finish(False, f"{monster.get('name', 'A custom monster')} entered through the {route} doorway.", f"CUSTOM:{mid}")
                    return

    def tick_ai(self, stamp: float) -> None:
        if self.over:
            return
        if self.power_out_at:
            if stamp >= self.power_out_deadline:
                self.finish(False, "The power ran out. The office went silent.", "POWER")
            return
        self.move_bonnie()
        self.move_chica()
        self.move_freddy()
        self.move_foxy(stamp)
        self.resolve_doors(stamp)
        self.resolve_foxy(stamp)
        self.maybe_golden_freddy()
        self.tick_custom_monsters(stamp)
        if self.elapsed >= self.custom_duration and not self.over:
            self.finish(True, "6 AM — you survived the night!")


class CustomNightView(discord.ui.View):
    def __init__(self, cog: "FNAFCog", owner_id: int):
        super().__init__(timeout=600)
        self.cog = cog
        self.owner_id = owner_id
        self.values = {"Bonnie": 10, "Chica": 10, "Freddy": 10, "Foxy": 10}
        self.settings = {"starting_power": 99, "power_drain": 100, "duration": 535}
        self.danger_message = ""
        self.background_path: Optional[str] = None
        self.icon_path: Optional[str] = None
        self.selected_monsters: list[str] = []
        self.monster_mode = "add"
        self.night_name = "My Custom Night"
        self.description = ""
        self.cog.custom_editors[owner_id] = self
        self.build()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This custom night belongs to someone else.", ephemeral=True)
            return False
        return True

    def build(self) -> None:
        self.clear_items()
        for name in ("Bonnie", "Chica", "Freddy", "Foxy"):
            select = discord.ui.Select(
                placeholder=f"{name}: AI {self.values[name]}",
                options=[discord.SelectOption(label=f"AI {i}", value=f"{name}:{i}", default=(i == self.values[name])) for i in range(21)],
                row=(0 if name == "Bonnie" else 1 if name == "Chica" else 2 if name == "Freddy" else 3),
            )
            async def callback(interaction: discord.Interaction, select=select):
                value = select.values[0]
                name, number = value.split(":")
                self.values[name] = int(number)
                self.build()
                await interaction.response.edit_message(embed=self.embed(), view=self)
            select.callback = callback
            self.add_item(select)
        # Character selection is a separate ephemeral picker so the builder stays within Discord's five-row component limit.
        characters = discord.ui.Button(label="Choose Characters", style=discord.ButtonStyle.secondary, row=4)
        async def choose_characters(interaction: discord.Interaction):
            records = self.cog.available_monsters_sync(self.owner_id)
            if not records:
                await interaction.response.send_message("No custom characters yet. Use /fnaf character-create for private or /fnaf clanker-create for community characters.", ephemeral=True)
                return
            picker = CharacterPickerView(self, records)
            await interaction.response.send_message("Choose up to five characters for this night:", view=picker, ephemeral=True)
        characters.callback = choose_characters
        self.add_item(characters)
        advanced = discord.ui.Button(label="Advanced", style=discord.ButtonStyle.secondary, row=4)
        advanced.callback = self.advanced
        self.add_item(advanced)
        start = discord.ui.Button(label="Start Custom Night", style=discord.ButtonStyle.success, row=4)
        start.callback = self.start
        self.add_item(start)
        publish = discord.ui.Button(label="Publish", style=discord.ButtonStyle.primary, row=4)
        publish.callback = self.publish
        self.add_item(publish)
        save = discord.ui.Button(label="Save to My Library", style=discord.ButtonStyle.success, row=4)
        save.callback = self.save_to_library
        self.add_item(save)

    def embed(self) -> discord.Embed:
        text = "\n".join(f"**{k}:** AI {v}" for k, v in self.values.items())
        settings = (f"\n\n**Starting power:** {self.settings['starting_power']}%"
                    f"\n**Power drain:** {self.settings['power_drain']}%"
                    f"\n**Night length:** {self.settings['duration']} seconds")
        chosen = [m["name"] + (" " if m.get("private") else "") for m in self.cog.available_monsters_sync(self.owner_id) if m["id"] in self.selected_monsters]
        monster_text = "\n\n**Custom monsters:** " + (", ".join(chosen) if chosen else "None selected")
        monster_text += f"\n**Monster mode:** {self.monster_mode.title()}"
        art_text = f"\n**Office background:** {'Custom' if self.background_path else 'Default'}"
        art_text += f"\n**Night icon:** {'Uploaded' if self.icon_path else 'Default'}"
        art_text += f"\n**Danger banner:** {self.danger_message or 'Not set'}"
        description = f"\n\n**Description:** {self.description or 'No description set.'}"
        return discord.Embed(title=f"CUSTOM NIGHT BUILDER — {self.night_name}", description=text + "\n\nChoose each AI level from 0–20." + settings + monster_text + art_text + description, color=0x222222)

    async def start(self, interaction: discord.Interaction) -> None:
        await self.cog.stop_session(self.owner_id)
        n = Night(self.owner_id, night=6, custom_ai=dict(self.values), custom_power=float(self.settings["starting_power"]), power=self.settings["starting_power"], power_drain_multiplier=self.settings["power_drain"] / 100, custom_duration=float(self.settings["duration"]), custom_monsters=[m for m in self.cog.available_monsters_sync(self.owner_id) if m["id"] in self.selected_monsters], custom_monster_mode=self.monster_mode, custom_background_path=self.background_path, danger_message=self.danger_message)
        self.cog.sessions[self.owner_id] = n
        view = FNAFView(self.cog, self.owner_id, n, "office")
        await interaction.response.edit_message(embed=self.cog.embed(n, "office"), view=view, attachments=[discord.File(self.cog.image_for(n, "office"), filename="fnaf-screen.png")])
        n.message = await interaction.original_response()
        n.task = asyncio.create_task(self.cog.run_night(n, view))

    async def save_to_library(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(SaveNightModal(self))

    async def publish(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(PublishNightModal(self.cog, dict(self.values), dict(self.settings), list(self.selected_monsters), self.monster_mode, self.background_path, self.icon_path, self.danger_message, self.description))

    async def advanced(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(CustomNightSettingsModal(self))

    async def edit_description(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(CustomNightDescriptionModal(self))

    async def back(self, interaction: discord.Interaction) -> None:
        self.cog.custom_editors.pop(self.owner_id, None)
        view = FNAFView(self.cog, self.owner_id)
        await interaction.response.edit_message(embed=self.cog.menu_embed(), view=view, attachments=[discord.File(self.cog.menu_image, filename="fnaf-screen.png")])


class CustomNightSettingsModal(discord.ui.Modal, title="Advanced Custom Night Settings"):
    starting_power = discord.ui.TextInput(label="Starting power (1–100)", default="99", max_length=3)
    power_drain = discord.ui.TextInput(label="Power drain percent (25–300)", default="100", max_length=3)
    duration = discord.ui.TextInput(label="Night length in seconds (180–900)", default="535", max_length=3)
    danger_message = discord.ui.TextInput(label="Top danger banner (optional)", required=False, max_length=100, style=discord.TextStyle.paragraph)
    monster_mode = discord.ui.TextInput(label="Custom character mode: add or replace", default="add", max_length=7, required=True)

    def __init__(self, editor: CustomNightView):
        super().__init__()
        self.editor = editor
        self.starting_power.default = str(editor.settings["starting_power"])
        self.power_drain.default = str(editor.settings["power_drain"])
        self.duration.default = str(editor.settings["duration"])
        self.danger_message.default = editor.danger_message
        self.monster_mode.default = editor.monster_mode

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            values = {
                "starting_power": int(str(self.starting_power)),
                "power_drain": int(str(self.power_drain)),
                "duration": int(str(self.duration)),
            }
        except ValueError:
            await interaction.response.send_message("Enter whole numbers for all advanced settings.", ephemeral=True)
            return
        limits = {"starting_power": (1, 100), "power_drain": (25, 300), "duration": (180, 900)}
        for key, value in values.items():
            low, high = limits[key]
            if not low <= value <= high:
                await interaction.response.send_message(f"{key.replace('_', ' ').title()} must be between {low} and {high}.", ephemeral=True)
                return
        self.editor.settings.update(values)
        mode = str(self.monster_mode).strip().lower()
        if mode not in ("add", "replace"):
            await interaction.response.send_message("Character mode must be add or replace.", ephemeral=True)
            return
        self.editor.monster_mode = mode
        self.editor.danger_message = str(self.danger_message).strip()
        self.editor.build()
        await interaction.response.send_message("Advanced settings and danger banner saved.", ephemeral=True)


class CustomNightDescriptionModal(discord.ui.Modal, title="Custom Night Description"):
    description = discord.ui.TextInput(label="Description", required=False, max_length=300, style=discord.TextStyle.paragraph)

    def __init__(self, editor: CustomNightView):
        super().__init__()
        self.editor = editor
        self.description.default = editor.description[:200]

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.editor.description = str(self.description).strip()
        await interaction.response.edit_message(embed=self.editor.embed(), view=self.editor)


class SaveNightModal(discord.ui.Modal, title="Save Custom Night to My Library"):
    name = discord.ui.TextInput(label="Night name", max_length=40, default="My Custom Night")
    description = discord.ui.TextInput(label="Notes / description", required=False, max_length=200, style=discord.TextStyle.paragraph)

    def __init__(self, editor: CustomNightView):
        super().__init__()
        self.editor = editor
        self.name.default = editor.night_name
        self.description.default = editor.description

    async def on_submit(self, interaction: discord.Interaction) -> None:
        e = self.editor
        record = {"id": uuid.uuid4().hex[:10], "name": str(self.name).strip() or "Untitled Night",
                  "description": (str(self.description).strip() or e.description), "author_id": interaction.user.id,
                  "ai": dict(e.values), "settings": dict(e.settings), "monster_ids": list(e.selected_monsters),
                  "monster_mode": e.monster_mode, "background_path": e.background_path,
                  "icon_path": e.icon_path, "danger_message": e.danger_message,
                  "created_at": datetime.now(timezone.utc).isoformat(), "visibility": "private", "invited_users": []}
        try:
            await self.editor.cog.save_private_night(interaction.user.id, record)
        except (OSError, ValueError) as exc:
            await interaction.response.send_message(f"Could not save night: {exc}", ephemeral=True)
            return
        e.night_name = record["name"]
        e.description = record["description"]
        await interaction.response.send_message(f"**{record['name']}** saved to your private library. Only you can see it.", ephemeral=True)


class PublishNightModal(discord.ui.Modal, title="Publish Custom Night"):
    name = discord.ui.TextInput(label="Night name", placeholder="e.g. Maximum Overdrive", max_length=40)
    description = discord.ui.TextInput(label="Description (optional)", required=False, max_length=100, style=discord.TextStyle.paragraph)

    def __init__(self, cog: "FNAFCog", values: dict[str, int], settings: dict[str, int], monster_ids: list[str], monster_mode: str, background_path: Optional[str], icon_path: Optional[str], danger_message: str, draft_description: str = ""):
        super().__init__()
        self.cog = cog
        self.values = values
        self.settings = settings
        self.monster_ids = monster_ids
        self.monster_mode = monster_mode
        self.background_path = background_path
        self.icon_path = icon_path
        self.danger_message = danger_message
        self.draft_description = draft_description
        self.description.default = draft_description[:100]

    async def on_submit(self, interaction: discord.Interaction) -> None:
        title = str(self.name).strip()
        if not title:
            await interaction.response.send_message("Please enter a name for this night.", ephemeral=True)
            return
        public_ids = {str(m.get("id")) for m in self.cog.load_monsters_sync() if m.get("visibility", "public") == "public"}
        if {str(x) for x in self.monster_ids} - public_ids:
            await interaction.response.send_message("This night includes private or unlisted characters. Only public characters can be included in a public night. Replace them or save the night privately.", ephemeral=True)
            return
        record = {
            "id": uuid.uuid4().hex[:8],
            "name": title,
            "description": str(self.description).strip(),
            "author_id": interaction.user.id,
            "author": str(interaction.user),
            "ai": self.values,
            "settings": self.settings,
            "monster_ids": list(self.monster_ids),
            "monster_mode": self.monster_mode,
            "background_path": self.background_path,
            "icon_path": self.icon_path,
            "danger_message": self.danger_message,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "visibility": "public", "invited_users": [],
        }
        try:
            await self.cog.save_community_night(record)
        except (OSError, ValueError) as exc:
            await interaction.response.send_message(f"Could not publish this night: {exc}", ephemeral=True)
            return
        embed = self.cog.community_embed(record)
        icon_path = Path(record.get("icon_path") or "")
        if icon_path.is_file():
            embed.set_thumbnail(url="attachment://night-icon.png")
            await interaction.response.send_message(embed=embed, file=discord.File(icon_path, filename="night-icon.png"), ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)


class CommunityNightView(discord.ui.View):
    def __init__(self, cog: "FNAFCog", owner_id: int, records: list[dict]):
        super().__init__(timeout=300)
        self.cog, self.owner_id, self.records = cog, owner_id, records
        options = [discord.SelectOption(label=r["name"][:100], description=f"By {r.get('author', 'Unknown')} • " + " / ".join(f"{k[0]} {v}" for k, v in r["ai"].items())[:90], value=r["id"]) for r in records[:25]]
        select = discord.ui.Select(placeholder="Choose a community night", options=options)
        select.callback = self.choose
        self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return True

    async def choose(self, interaction: discord.Interaction) -> None:
        record = next((r for r in self.records if r["id"] == interaction.data["values"][0]), None)
        if not record:
            await interaction.response.send_message("That custom night is no longer available.", ephemeral=True)
            return
        embed = self.cog.community_embed(record)
        embed.description = (record.get("description") or "No description provided.") + "\n\nSelect Play to start this night, or Expand for the complete configuration."
        await interaction.response.edit_message(embed=embed, view=NightDetailView(self.cog, self.owner_id, record))


class NightDetailView(discord.ui.View):
    def __init__(self, cog: "FNAFCog", owner_id: int, record: dict):
        super().__init__(timeout=300)
        self.cog, self.owner_id, self.record = cog, owner_id, record

    @discord.ui.button(label="Play", style=discord.ButtonStyle.success)
    async def play(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.start_custom_from_interaction(interaction, self.record)

    @discord.ui.button(label="Expand Details", style=discord.ButtonStyle.secondary)
    async def expand(self, interaction: discord.Interaction, button: discord.ui.Button):
        r = self.record
        ai = r.get("ai", {})
        settings = r.get("settings", {})
        monsters = [m.get("name", "Unknown") for m in self.cog.available_monsters_sync(self.owner_id) if str(m.get("id")) in {str(x) for x in r.get("monster_ids", [])}]
        embed = discord.Embed(title=f"{r.get('name', 'Custom Night')} — Full Details", description=r.get("description") or "No description provided.", color=0x5865F2)
        embed.add_field(name="Character AI", value="\n".join(f"{name}: {int(ai.get(name, 0))}/20" for name in ("Bonnie", "Chica", "Freddy", "Foxy")), inline=True)
        embed.add_field(name="Night Settings", value=f"Starting power: {settings.get('starting_power', 99)}%\nPower drain: {settings.get('power_drain', 100)}%\nDuration: {settings.get('duration', 535)} seconds", inline=True)
        embed.add_field(name="Custom Characters", value=", ".join(monsters) if monsters else "None", inline=False)
        embed.add_field(name="Character Mode", value=str(r.get("monster_mode", "add")).title(), inline=True)
        embed.add_field(name="Background", value="Custom" if r.get("background_path") else "Default", inline=True)
        embed.add_field(name="Night Icon", value="Custom" if r.get("icon_path") else "Default", inline=True)
        embed.add_field(name="Danger Message", value=r.get("danger_message") or "Not set", inline=False)
        embed.add_field(name="Content ID", value=f"{r.get('id', 'unknown')}", inline=True)
        await interaction.response.edit_message(embed=embed, view=self)


class CharacterBrowserView(discord.ui.View):
    def __init__(self, cog: "FNAFCog", owner_id: int, records: list[dict]):
        super().__init__(timeout=300)
        self.cog, self.owner_id, self.records = cog, owner_id, records
        options = [discord.SelectOption(label=str(r.get("name", "Unnamed"))[:100], description=f"AI {r.get('ai', 0)}/20 | {r.get('route', 'left').title()} route"[:100], value=str(r.get("id"))) for r in records[:25]]
        if options:
            select = discord.ui.Select(placeholder="Select a character to inspect", options=options)
            select.callback = self.choose
            self.add_item(select)

    async def choose(self, interaction: discord.Interaction):
        record = next((r for r in self.records if str(r.get("id")) == interaction.data["values"][0]), None)
        if not record:
            await interaction.response.send_message("That character could not be found.", ephemeral=True)
            return
        embed = character_detail_embed(record)
        files = []
        main = Path(record.get("image_path", ""))
        scare = Path(record.get("jumpscare_path", ""))
        if main.is_file():
            embed.set_image(url="attachment://character-main.png")
            files.append(discord.File(main, filename="character-main.png"))
        if scare.is_file():
            embed.set_thumbnail(url="attachment://character-jumpscare.png")
            files.append(discord.File(scare, filename="character-jumpscare.png"))
        await interaction.response.edit_message(embed=embed, view=CharacterDetailView(self.cog, self.owner_id, record), attachments=files)


def character_detail_embed(record: dict) -> discord.Embed:
    embed = discord.Embed(title=f"{record.get('name', 'Custom Character')} — Details", description=record.get("description") or "No description provided.", color=0x5865F2)
    embed.add_field(name="Creator", value=record.get("author", "Private character"), inline=True)
    embed.add_field(name="AI Level", value=f"{record.get('ai', 0)}/20", inline=True)
    embed.add_field(name="Route", value=str(record.get("route", "left")).title(), inline=True)
    embed.add_field(name="Attack Delay", value=f"{record.get('attack_delay', 5)} seconds", inline=True)
    embed.add_field(name="Door Warning", value=record.get("danger_message") or "Not set", inline=False)
    embed.add_field(name="Visibility", value=str(record.get("visibility", "private")).title(), inline=True)
    embed.add_field(name="Content ID", value=f"{record.get('id', 'unknown')}", inline=True)
    return embed


class CharacterDetailView(discord.ui.View):
    def __init__(self, cog: "FNAFCog", owner_id: int, record: dict):
        super().__init__(timeout=300)
        self.cog, self.owner_id, self.record = cog, owner_id, record

    @discord.ui.button(label="Expand Details", style=discord.ButtonStyle.secondary)
    async def expand(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = character_detail_embed(self.record)
        embed.add_field(name="Main Image", value="Uploaded" if Path(self.record.get("image_path", "")).is_file() else "Unavailable", inline=True)
        embed.add_field(name="Jumpscare Image", value="Uploaded" if Path(self.record.get("jumpscare_path", "")).is_file() else "Unavailable", inline=True)
        embed.add_field(name="Created", value=str(self.record.get("created_at", "Unknown"))[:100], inline=False)
        files = []
        main = Path(self.record.get("image_path", ""))
        scare = Path(self.record.get("jumpscare_path", ""))
        if main.is_file():
            embed.set_image(url="attachment://character-main.png")
            files.append(discord.File(main, filename="character-main.png"))
        if scare.is_file():
            embed.set_thumbnail(url="attachment://character-jumpscare.png")
            files.append(discord.File(scare, filename="character-jumpscare.png"))
        await interaction.response.edit_message(embed=embed, view=self, attachments=files)


class UnifiedLibraryView(discord.ui.View):
    def __init__(self, cog: "FNAFCog", owner_id: int, nights: list[dict], characters: list[dict]):
        super().__init__(timeout=300)
        self.cog, self.owner_id = cog, owner_id
        self.nights, self.characters = nights, characters
        night_options = [discord.SelectOption(label=str(r.get("name", "Untitled Night"))[:100], description=(r.get("description") or "No description")[:100], value=str(r.get("id"))) for r in nights[:25]]
        character_options = [discord.SelectOption(label=str(r.get("name", "Unnamed Character"))[:100], description=f"AI {r.get('ai', 0)}/20 | {r.get('route', 'left').title()} route"[:100], value=str(r.get("id"))) for r in characters[:25]]
        if night_options:
            select = discord.ui.Select(placeholder="Select a saved or shared night", options=night_options, row=0)
            select.callback = self.choose_night
            self.add_item(select)
        if character_options:
            select = discord.ui.Select(placeholder="Select a character in your library", options=character_options, row=1)
            select.callback = self.choose_character
            self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id

    async def choose_night(self, interaction: discord.Interaction):
        record = next((r for r in self.nights if str(r.get("id")) == interaction.data["values"][0]), None)
        if not record:
            await interaction.response.send_message("That night is no longer in your library.", ephemeral=True)
            return
        embed = self.cog.community_embed(record)
        embed.title = f"MY LIBRARY — {record.get('name', 'Custom Night')}"
        embed.description = (record.get("description") or "No description provided.") + "\n\nUse the buttons to play, expand, edit, or delete this night."
        await interaction.response.edit_message(embed=embed, view=PrivateNightActionView(self.cog, self.owner_id, record))

    async def choose_character(self, interaction: discord.Interaction):
        record = next((r for r in self.characters if str(r.get("id")) == interaction.data["values"][0]), None)
        if not record:
            await interaction.response.send_message("That character is no longer in your library.", ephemeral=True)
            return
        await interaction.response.edit_message(embed=character_detail_embed(record), view=CharacterDetailView(self.cog, self.owner_id, record))


class PrivateNightLibraryView(discord.ui.View):
    def __init__(self, cog: "FNAFCog", owner_id: int, records: list[dict]):
        super().__init__(timeout=300)
        self.cog, self.owner_id, self.records = cog, owner_id, records
        options = [discord.SelectOption(label=r.get("name", "Untitled")[:100], description=(r.get("description") or "Private custom night")[:100], value=r["id"]) for r in records[:25]]
        if options:
            select = discord.ui.Select(placeholder="Select one of your saved nights", options=options)
            select.callback = self.choose
            self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This is someone else's private library.", ephemeral=True)
            return False
        return True

    async def choose(self, interaction: discord.Interaction):
        record = next((r for r in self.records if r["id"] == interaction.data["values"][0]), None)
        if not record:
            await interaction.response.send_message("That saved night could not be found.", ephemeral=True)
            return
        embed = self.cog.community_embed(record)
        embed.title = f" MY NIGHT — {record['name']}"
        embed.description = (record.get("description") or "Your private custom night.") + "\n\nUse **Play** to start it, or **Delete** to remove it from your library."
        view = PrivateNightActionView(self.cog, self.owner_id, record)
        await interaction.response.edit_message(embed=embed, view=view)


class PrivateNightActionView(discord.ui.View):
    def __init__(self, cog: "FNAFCog", owner_id: int, record: dict):
        super().__init__(timeout=180)
        self.cog, self.owner_id, self.record = cog, owner_id, record

    @discord.ui.button(label="Expand Details", style=discord.ButtonStyle.secondary)
    async def expand(self, interaction: discord.Interaction, button: discord.ui.Button):
        r = self.record
        ai = r.get("ai", {})
        settings = r.get("settings", {})
        monsters = [m.get("name", "Unknown") for m in self.cog.available_monsters_sync(self.owner_id) if str(m.get("id")) in {str(x) for x in r.get("monster_ids", [])}]
        embed = discord.Embed(title=f"{r.get('name', 'Custom Night')} — Full Details", description=r.get("description") or "No description provided.", color=0x5865F2)
        embed.add_field(name="Character AI", value="\n".join(f"{name}: {int(ai.get(name, 0))}/20" for name in ("Bonnie", "Chica", "Freddy", "Foxy")), inline=True)
        embed.add_field(name="Night Settings", value=f"Starting power: {settings.get('starting_power', 99)}%\nPower drain: {settings.get('power_drain', 100)}%\nDuration: {settings.get('duration', 535)} seconds", inline=True)
        embed.add_field(name="Custom Characters", value=", ".join(monsters) if monsters else "None", inline=False)
        embed.add_field(name="Character Mode", value=str(r.get("monster_mode", "add")).title(), inline=True)
        embed.add_field(name="Background", value="Custom" if r.get("background_path") else "Default", inline=True)
        embed.add_field(name="Danger Message", value=r.get("danger_message") or "Not set", inline=False)
        embed.add_field(name="Content ID", value=f"{r.get('id', 'unknown')}", inline=True)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Play", style=discord.ButtonStyle.success)
    async def play(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.start_custom_from_interaction(interaction, self.record)

    @discord.ui.button(label="Edit", style=discord.ButtonStyle.primary)
    async def edit(self, interaction: discord.Interaction, button: discord.ui.Button):
        editor = CustomNightView(self.cog, self.owner_id)
        editor.values.update({k: max(0, min(20, int(v))) for k, v in self.record.get("ai", {}).items() if k in editor.values})
        editor.settings.update(self.record.get("settings", {}))
        editor.selected_monsters = list(self.record.get("monster_ids", []))
        editor.monster_mode = self.record.get("monster_mode", "add")
        editor.background_path = self.record.get("background_path")
        editor.icon_path = self.record.get("icon_path")
        editor.danger_message = str(self.record.get("danger_message", ""))
        editor.night_name = self.record.get("name", "My Custom Night")
        editor.description = self.record.get("description", "")
        editor.build()
        await interaction.response.edit_message(content="Editing your saved custom night. Use /fnaf night-assets to change its artwork.", embed=editor.embed(), view=editor)

    @discord.ui.button(label="Delete", style=discord.ButtonStyle.danger)
    async def delete(self, interaction: discord.Interaction, button: discord.ui.Button):
        records = await self.cog.load_private_nights(self.owner_id)
        records = [r for r in records if r.get("id") != self.record.get("id")]
        await self.cog.write_private_json(self.owner_id, "nights", records)
        await interaction.response.edit_message(content="Deleted from your private library.", embed=None, view=None)


class FNAFView(discord.ui.View):
    def __init__(self, cog: "FNAFCog", owner_id: int, night: Optional[Night] = None, screen: str = "menu"):
        super().__init__(timeout=3600)
        self.cog, self.owner_id, self.night, self.screen = cog, owner_id, night, screen
        self.build()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This FNAF session belongs to someone else.", ephemeral=True)
            return False
        return True

    def button(self, label, style, callback, row=0, disabled=False):
        item = discord.ui.Button(label=label, style=style, row=row, disabled=disabled)
        item.callback = callback
        self.add_item(item)

    def build(self):
        self.clear_items()
        n = self.night
        if self.screen == "menu" or n is None:
            self.button("New Game", discord.ButtonStyle.success, self.start_game)
            self.button("6th Night", discord.ButtonStyle.primary, self.start_sixth)
            self.button("7th Night / Custom", discord.ButtonStyle.primary, self.custom_night)
            self.button("How to Play", discord.ButtonStyle.secondary, self.how_to)
            return
        if n.over:
            self.button("Main Menu", discord.ButtonStyle.secondary, self.main_menu)
            if n.won and n.night < 6 and n.custom_ai is None:
                self.button("Next Night", discord.ButtonStyle.success, self.next_night)
            return
        if self.screen == "camera":
            for i, key in enumerate(CAMERAS):
                style = discord.ButtonStyle.success if n.camera == key else discord.ButtonStyle.secondary
                self.button(f"CAM {key}", style, self.select_camera(key), row=i // 4)
            self.button("Lower Monitor", discord.ButtonStyle.danger, self.lower_monitor, row=3)
            return
        self.button("Left Light", discord.ButtonStyle.primary if n.left_light else discord.ButtonStyle.secondary, self.toggle_left_light)
        self.button("Left Door", discord.ButtonStyle.danger if n.left_door else discord.ButtonStyle.secondary, self.toggle_left_door)
        self.button("Cameras", discord.ButtonStyle.success, self.raise_monitor)
        self.button("Right Door", discord.ButtonStyle.danger if n.right_door else discord.ButtonStyle.secondary, self.toggle_right_door)
        self.button("Right Light", discord.ButtonStyle.primary if n.right_light else discord.ButtonStyle.secondary, self.toggle_right_light)
        self.button("Main Menu", discord.ButtonStyle.secondary, self.main_menu, row=1)

    async def redraw(self, interaction):
        self.build()
        await interaction.response.edit_message(embed=self.cog.embed(self.night, self.screen), view=self, attachments=[discord.File(self.cog.image_for(self.night, self.screen), filename="fnaf-screen.png")])

    async def start_game(self, interaction):
        await self.cog.start_night_from_interaction(interaction, 1)

    async def start_sixth(self, interaction):
        await self.cog.start_night_from_interaction(interaction, 6)

    async def custom_night(self, interaction):
        custom = CustomNightView(self.cog, self.owner_id)
        await interaction.response.edit_message(embed=custom.embed(), view=custom)

    async def how_to(self, interaction):
        embed = discord.Embed(title="HOW TO PLAY", description=(
            "Survive from **12 AM to 6 AM**. A full shift lasts **8:55**.\n\n"
            "• Watch the cameras and track movement.\n"
            "• Use the hallway lights only when needed.\n"
            "• Shut the matching door when an animatronic reaches it.\n"
            "• Foxy can run from Pirate Cove down the West Hall.\n"
            "• Every active system increases the usage meter and power drain.\n"
            "• CAM 6 / Kitchen is audio-only in the source export.\n"
            "• Survive Nights 1–5, then tackle the 6th Night. Custom Night uses individual 0–20 AI settings."
        ), color=0x222222)
        embed.set_image(url="attachment://fnaf-screen.png")
        await interaction.response.edit_message(embed=embed, view=FNAFView(self.cog, self.owner_id), attachments=[discord.File(self.cog.menu_image, filename="fnaf-screen.png")])

    async def raise_monitor(self, interaction):
        self.night.monitor, self.screen = True, "camera"
        await self.redraw(interaction)

    async def lower_monitor(self, interaction):
        self.night.last_camera_before_lower = self.night.camera
        self.night.monitor, self.screen = False, "office"
        if self.night.golden_freddy_triggered and not self.night.over:
            self.night.golden_freddy = True
            self.night.finish(False, "A strange yellow figure appeared in the office.", "Golden Freddy")
        await self.redraw(interaction)

    def select_camera(self, key):
        async def callback(interaction):
            self.night.camera = key
            await self.redraw(interaction)
        return callback

    async def toggle_left_door(self, interaction):
        self.night.left_door = not self.night.left_door
        await self.redraw(interaction)

    async def toggle_right_door(self, interaction):
        self.night.right_door = not self.night.right_door
        await self.redraw(interaction)

    async def toggle_left_light(self, interaction):
        stamp = now()
        self.night.left_light = True
        self.night.left_light_until = stamp + 2.25
        await self.redraw(interaction)

    async def toggle_right_light(self, interaction):
        stamp = now()
        self.night.right_light = True
        self.night.right_light_until = stamp + 2.25
        await self.redraw(interaction)

    async def main_menu(self, interaction):
        await self.cog.stop_session(self.owner_id)
        self.night, self.screen = None, "menu"
        self.build()
        await interaction.response.edit_message(embed=self.cog.menu_embed(), view=self, attachments=[discord.File(self.cog.menu_image, filename="fnaf-screen.png")])

    async def next_night(self, interaction):
        await self.cog.start_night_from_interaction(interaction, min(6, self.night.night + 1))


class FNAFCog(commands.Cog):
    fnaf = app_commands.Group(name="fnaf", description="Five Nights at Freddy's")

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.sessions: dict[int, Night] = {}
        self.custom_editors: dict[int, CustomNightView] = {}
        self.menu_image = self.asset("0000.png")

    def asset(self, filename: str) -> Path:
        path = RESOURCE / filename
        return path if path.exists() else RESOURCE / "0039.png"

    async def load_community_nights(self) -> list[dict]:
        if not COMMUNITY_NIGHTS_FILE.exists():
            return []
        data = await asyncio.to_thread(COMMUNITY_NIGHTS_FILE.read_text, encoding="utf-8")
        records = json.loads(data or "[]")
        return records if isinstance(records, list) else []

    async def save_community_night(self, record: dict) -> None:
        records = await self.load_community_nights()
        if len(records) >= 500:
            raise ValueError("The community library is full (500 nights).")
        records.insert(0, record)
        payload = json.dumps(records, ensure_ascii=False, indent=2)
        temporary = COMMUNITY_NIGHTS_FILE.with_suffix(".tmp")
        await asyncio.to_thread(temporary.write_text, payload, encoding="utf-8")
        await asyncio.to_thread(temporary.replace, COMMUNITY_NIGHTS_FILE)

    def load_monsters_sync(self) -> list[dict]:
        try:
            records = json.loads(COMMUNITY_MONSTERS_FILE.read_text(encoding="utf-8")) if COMMUNITY_MONSTERS_FILE.exists() else []
            return records if isinstance(records, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    async def load_monsters(self) -> list[dict]:
        return await asyncio.to_thread(self.load_monsters_sync)

    async def save_monster(self, record: dict) -> None:
        records = await self.load_monsters()
        if len(records) >= 200:
            raise ValueError("The community monster library is full (200 monsters).")
        records.insert(0, record)
        payload = json.dumps(records, ensure_ascii=False, indent=2)
        MONSTER_ASSET_DIR.mkdir(parents=True, exist_ok=True)
        tmp = COMMUNITY_MONSTERS_FILE.with_suffix(".tmp")
        await asyncio.to_thread(tmp.write_text, payload, encoding="utf-8")
        await asyncio.to_thread(tmp.replace, COMMUNITY_MONSTERS_FILE)

    def private_file(self, user_id: int, kind: str) -> Path:
        PRIVATE_LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
        return PRIVATE_LIBRARY_DIR / f"{user_id}_{kind}.json"

    async def read_private_json(self, user_id: int, kind: str) -> list[dict]:
        path = self.private_file(user_id, kind)
        try:
            raw = await asyncio.to_thread(path.read_text, encoding="utf-8")
            data = json.loads(raw or "[]")
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    async def write_private_json(self, user_id: int, kind: str, records: list[dict]) -> None:
        path = self.private_file(user_id, kind)
        tmp = path.with_suffix(".tmp")
        await asyncio.to_thread(tmp.write_text, json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        await asyncio.to_thread(tmp.replace, path)

    async def load_private_nights(self, user_id: int) -> list[dict]:
        return await self.read_private_json(user_id, "nights")

    async def save_private_night(self, user_id: int, record: dict) -> None:
        records = await self.load_private_nights(user_id)
        if len(records) >= 100:
            raise ValueError("Your private library is full (100 nights).")
        records.insert(0, record)
        await self.write_private_json(user_id, "nights", records)

    def load_private_monsters_sync(self, user_id: int) -> list[dict]:
        path = self.private_file(user_id, "monsters")
        try:
            records = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
            return [{**m, "private": True} for m in records if isinstance(m, dict)] if isinstance(records, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def available_monsters_sync(self, user_id: int) -> list[dict]:
        private = self.load_private_monsters_sync(user_id)
        community = []
        for monster in self.load_monsters_sync():
            visibility = monster.get("visibility", "public")
            invited = {str(x) for x in monster.get("invited_users", [])}
            if visibility == "public" or self._owner_matches(monster, user_id) or (visibility == "unlisted" and str(user_id) in invited):
                community.append({**monster, "private": False})
        # Shared unlisted characters are stored in the recipient's inventory.
        return private + community

    @staticmethod
    def _owner_matches(record: dict, user_id: int) -> bool:
        return str(record.get("author_id", record.get("owner_id", ""))) == str(user_id)

    async def _owned_content(self, kind: str, content_id: str, owner_id: int):
        if kind == "night":
            personal = await self.load_private_nights(owner_id)
            global_records = await self.load_community_nights()
        else:
            personal = await self.read_private_json(owner_id, "monsters")
            global_records = await self.load_monsters()
        record = next((r for r in personal if str(r.get("id")) == content_id and self._owner_matches(r, owner_id)), None)
        if record is not None:
            return record, "personal", personal, global_records
        record = next((r for r in global_records if str(r.get("id")) == content_id and self._owner_matches(r, owner_id)), None)
        if record is not None:
            return record, "global", personal, global_records
        return None, None, personal, global_records

    async def _save_global_records(self, kind: str, records: list[dict]) -> None:
        path = COMMUNITY_NIGHTS_FILE if kind == "night" else COMMUNITY_MONSTERS_FILE
        if kind == "monster":
            MONSTER_ASSET_DIR.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        await asyncio.to_thread(tmp.write_text, json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        await asyncio.to_thread(tmp.replace, path)

    async def _save_personal_records(self, user_id: int, kind: str, records: list[dict]) -> None:
        await self.write_private_json(user_id, "nights" if kind == "night" else "monsters", records)

    async def set_content_visibility(self, kind: str, content_id: str, owner_id: int, visibility: str):
        record, location, personal, global_records = await self._owned_content(kind, content_id, owner_id)
        if record is None:
            return None
        # A shared night must not silently expose a creator's private characters.
        if kind == "night" and visibility in ("public", "unlisted"):
            selected_ids = {str(x) for x in record.get("monster_ids", [])}
            public_ids = {str(m.get("id")) for m in await self.load_monsters() if m.get("visibility", "public") == "public"}
            if selected_ids - public_ids:
                raise ValueError("This night uses private or unlisted characters. Replace them with public characters before making the night public or unlisted.")
        record = dict(record)
        record["visibility"] = visibility
        record["author_id"] = int(owner_id)
        record.setdefault("author", str(owner_id))
        record["invited_users"] = [] if visibility == "private" else list(record.get("invited_users", []))
        # Remove all copies from other users when made private.
        if visibility == "private":
            for path in PRIVATE_LIBRARY_DIR.glob(f"*_{'nights' if kind == 'night' else 'monsters'}.json"):
                try:
                    data = json.loads(path.read_text(encoding="utf-8") or "[]")
                    if not isinstance(data, list):
                        continue
                    filtered = [r for r in data if str(r.get("id")) != content_id or self._owner_matches(r, owner_id)]
                    if filtered != data:
                        tmp = path.with_suffix(".tmp")
                        tmp.write_text(json.dumps(filtered, ensure_ascii=False, indent=2), encoding="utf-8")
                        tmp.replace(path)
                except (OSError, json.JSONDecodeError):
                    continue
            global_records = [r for r in global_records if str(r.get("id")) != content_id]
            personal = [r for r in personal if str(r.get("id")) != content_id]
            personal.insert(0, record)
            await self._save_global_records(kind, global_records)
            await self._save_personal_records(owner_id, kind, personal)
        else:
            global_records = [r for r in global_records if str(r.get("id")) != content_id]
            global_records.insert(0, record)
            personal = [r for r in personal if str(r.get("id")) != content_id]
            await self._save_global_records(kind, global_records)
            await self._save_personal_records(owner_id, kind, personal)
        return record

    async def invite_content(self, kind: str, content_id: str, owner_id: int, target_id: int):
        record, location, personal, global_records = await self._owned_content(kind, content_id, owner_id)
        if record is None or record.get("visibility", "private") != "unlisted":
            return False, "Only your unlisted content can be invited."
        record = dict(record)
        invited = {str(x) for x in record.get("invited_users", [])}
        invited.add(str(target_id))
        record["invited_users"] = sorted(invited)
        if kind == "night":
            records = await self.load_private_nights(target_id)
        else:
            records = await self.read_private_json(target_id, "monsters")
        if not any(str(r.get("id")) == content_id for r in records):
            shared_copy = {**record, "shared": True, "owner_id": int(owner_id)}
            records.insert(0, shared_copy)
            await self._save_personal_records(target_id, kind, records)
        # Persist the access list on the canonical owner/global record.
        if location == "global":
            updated = [record if str(r.get("id")) == content_id else r for r in global_records]
            await self._save_global_records(kind, updated)
        else:
            updated = [record if str(r.get("id")) == content_id else r for r in personal]
            await self._save_personal_records(owner_id, kind, updated)
        return True, "Invitation added to their library."

    def community_embed(self, record: dict) -> discord.Embed:
        ai = record.get("ai", {})
        embed = discord.Embed(title=record['name'], description=record.get("description") or "Community-created FNAF custom night.", color=0x5865F2)
        embed.add_field(name="AI Levels", value="\n".join(f"**{name}:** {int(ai.get(name, 0))}/20" for name in ("Bonnie", "Chica", "Freddy", "Foxy")), inline=True)
        embed.add_field(name="Published by", value=record.get("author", "Unknown"), inline=True)
        selected = [m.get("name", "Unknown") for m in self.load_monsters_sync() if m.get("id") in record.get("monster_ids", [])]
        if selected:
            embed.add_field(name="Custom monsters", value=", ".join(selected) + f"\nMode: {str(record.get('monster_mode', 'add')).title()}", inline=False)
        settings = record.get("settings", {})
        embed.add_field(name="Challenge settings", value=(f"Starting power: {settings.get('starting_power', 99)}%\nPower drain: {settings.get('power_drain', 100)}%\nNight length: {settings.get('duration', 535)} sec"), inline=False)
        if record.get("danger_message"):
            embed.add_field(name="Danger banner", value=str(record["danger_message"])[:100], inline=False)
        embed.set_footer(text=f"Community Night ID: {record['id']}")
        return embed

    async def start_custom_from_interaction(self, interaction: discord.Interaction, record: dict) -> None:
        await self.stop_session(interaction.user.id)
        ai = {name: max(0, min(20, int(record.get("ai", {}).get(name, 0)))) for name in ("Bonnie", "Chica", "Freddy", "Foxy")}
        settings = record.get("settings", {})
        starting_power = max(1, min(100, int(settings.get("starting_power", 99))))
        drain = max(25, min(300, int(settings.get("power_drain", 100))))
        duration = max(180, min(900, int(settings.get("duration", 535))))
        n = Night(interaction.user.id, night=6, custom_ai=ai, power=float(starting_power), custom_power=float(starting_power), power_drain_multiplier=drain / 100, custom_duration=float(duration), custom_monsters=[m for m in self.available_monsters_sync(interaction.user.id) if m["id"] in record.get("monster_ids", [])], custom_monster_mode=record.get("monster_mode", "add"), custom_background_path=record.get("background_path"), danger_message=str(record.get("danger_message", ""))[:100])
        self.sessions[interaction.user.id] = n
        view = FNAFView(self, interaction.user.id, n, "office")
        await interaction.response.edit_message(embed=self.embed(n, "office"), view=view, attachments=[discord.File(self.image_for(n, "office"), filename="fnaf-screen.png")])
        n.message = await interaction.original_response()
        n.task = asyncio.create_task(self.run_night(n, view))

    def menu_embed(self):
        embed = discord.Embed(title="FIVE NIGHTS AT FREDDY'S", description=(
            "**FREDDY FAZBEAR'S PIZZA**\n\n"
            "Watch the cameras. Manage the doors. Conserve your power.\n\n"
            "**12:00 AM — Night 1**"
        ), color=0x202020)
        embed.set_image(url="attachment://fnaf-screen.png")
        embed.set_footer(text="FNAF 1 — reconstructed from supplied HTML5 export • v10")
        return embed

    def camera_image(self, n: Night) -> str:
        camera = CAMERAS[n.camera]
        if n.camera == "1C":
            frames = camera["foxy"]
            return frames[min(3, n.foxy_stage)]
        if camera.get("audio_only"):
            return str(camera["base"])
        # Prefer the exported still for the exact character/camera pair. The
        # resource set contains several animation frames; where a sequence is
        # known, select a stable frame instead of fabricating a composite.
        filename = str(camera["base"])
        for character in ("Bonnie", "Chica", "Freddy"):
            if n.current_room(character) != n.camera:
                continue
            frame = camera.get("frames", {}).get(character)
            if isinstance(frame, tuple):
                filename = frame[(int(n.elapsed / 0.55) % len(frame))]
            elif isinstance(frame, str):
                filename = frame
        return filename

    def _lit_office_image(self, side: str) -> Path:
        """Render a visible hallway-light flash over the actual office still."""
        base = self.asset(OFFICE_BASE)
        if Image is None:
            return base
        cache = Path("/tmp/ballsdex_fnaf_render")
        cache.mkdir(parents=True, exist_ok=True)
        target = cache / f"office_{side}_lit.png"
        if target.exists() and target.stat().st_mtime >= base.stat().st_mtime:
            return target
        with Image.open(base).convert("RGB") as source:
            width, height = source.size
            # FNAF's side lights illuminate the doorway edge, not the whole room.
            mask = Image.new("L", (width, height), 0)
            draw = ImageDraw.Draw(mask)
            if side == "left":
                bounds = (0, int(height * .12), int(width * .34), int(height * .98))
                glow = (255, 238, 178)
            else:
                bounds = (int(width * .66), int(height * .12), width, int(height * .98))
                glow = (255, 238, 178)
            draw.ellipse(bounds, fill=150)
            mask = mask.filter(ImageFilter.GaussianBlur(radius=max(18, width // 28)))
            overlay = Image.new("RGB", (width, height), glow)
            lit = Image.composite(overlay, source, mask)
            # Slight contrast keeps the hallway readable while preserving the dark office mood.
            lit.save(target, format="PNG", optimize=True)
        return target

    def _image_for_source(self, n: Optional[Night], screen: str) -> Path:
        if n is None or screen == "menu":
            return self.menu_image
        if n.over:
            if n.attacker.startswith("CUSTOM:"):
                mid = n.attacker.split(":", 1)[1]
                monster = next((m for m in n.custom_monsters if m.get("id") == mid), None)
                if monster:
                    path = Path(monster.get("jumpscare_path", ""))
                    if path.is_file():
                        return path
            return self.asset(JUMPSCARES.get(n.attacker, "0548.png"))
        if n.power_out_at:
            return self.asset(JUMPSCARES["POWER"])
        if screen == "camera":
            for monster in n.custom_monsters:
                mid = str(monster.get("id", ""))
                pos = n.custom_monster_positions.get(mid, 0)
                route_room = ("2A" if monster.get("route") == "left" else "4A")
                if pos in (1, 2) and n.camera == route_room:
                    custom_image = Path(monster.get("image_path", ""))
                    if custom_image.is_file():
                        return custom_image
            return self.asset(self.camera_image(n))
        if n.left_light:
            for monster in n.custom_monsters:
                mid = str(monster.get("id", ""))
                if monster.get("route") == "left" and n.custom_monster_positions.get(mid, 0) >= 3:
                    custom_image = Path(monster.get("image_path", ""))
                    if custom_image.is_file():
                        return custom_image
            if n.current_room("Bonnie") == "LEFT_DOOR":
                return self.asset(OFFICE_BONNIE)
            if n.foxy_run_at:
                return self.asset(OFFICE_FOXY)
        if n.right_light:
            for monster in n.custom_monsters:
                mid = str(monster.get("id", ""))
                if monster.get("route") == "right" and n.custom_monster_positions.get(mid, 0) >= 3:
                    custom_image = Path(monster.get("image_path", ""))
                    if custom_image.is_file():
                        return custom_image
            if n.current_room("Chica") == "RIGHT_DOOR":
                return self.asset(OFFICE_CHICA)
            if n.current_room("Freddy") == "RIGHT_DOOR":
                return self.asset(OFFICE_FREDDY)
        if n.left_light:
            return self._lit_office_image("left")
        if n.right_light:
            return self._lit_office_image("right")
        custom_background = Path(n.custom_background_path) if n.custom_background_path else None
        if custom_background and custom_background.is_file():
            return custom_background
        return self.asset(OFFICE_BASE)

    def image_for(self, n: Optional[Night], screen: str) -> Path:
        """Return a high-resolution game frame for Discord to display."""
        source = self._image_for_source(n, screen)
        if Image is None or not source.exists():
            return source
        cache = Path("/tmp/ballsdex_fnaf_render")
        cache.mkdir(parents=True, exist_ok=True)
        target = cache / f"display_{source.stem}_{source.stat().st_mtime_ns}.png"
        if target.exists():
            return target
        with Image.open(source) as original:
            frame = original.convert("RGB")
            # Render at 1280px wide (or 2x the original if larger), preserving
            # the source aspect ratio so the game view stays crisp when enlarged.
            target_width = max(1280, frame.width * 2)
            target_height = round(frame.height * target_width / frame.width)
            frame = frame.resize((target_width, target_height), Image.Resampling.LANCZOS)
            frame.save(target, format="PNG", optimize=True)
        return target

    def embed(self, n: Night, screen: str):
        if n.over:
            title = "6 AM — NIGHT COMPLETE" if n.won else "GAME OVER"
            embed = discord.Embed(title=title, description=n.reason, color=discord.Color.green() if n.won else discord.Color.red())
            embed.add_field(name="NIGHT", value="7TH / CUSTOM" if n.custom_ai is not None else str(n.night), inline=True)
            embed.add_field(name="FINAL POWER", value=f"{n.power:.0f}%", inline=True)
            embed.set_image(url="attachment://fnaf-screen.png")
            return embed
        if n.power_out_at:
            desc = "The office is dark. The systems have shut down."
            embed = discord.Embed(title="POWER OUT", description=desc, color=0x111111)
        elif screen == "camera":
            camera = CAMERAS[n.camera]
            present = []
            for character in ("Bonnie", "Chica", "Freddy"):
                if n.current_room(character) == n.camera:
                    present.append(character)
            if n.camera == "1C":
                present.append(("Curtains closed", "Foxy peeking out", "Foxy is watching", "PIRATE COVE IS EMPTY")[n.foxy_stage])
            if camera.get("audio_only"):
                desc = "**CAM 6 — KITCHEN**\n*Audio-only feed. You can hear movement, but the camera provides no picture.*"
            else:
                desc = "\n".join(f"• {x}" for x in present) if present else "*No movement detected.*"
            embed = discord.Embed(title=f"CAM {n.camera} — {str(camera['name']).upper()}", description=desc, color=0x222222)
        else:
            left = " CLOSED" if n.left_door else (" LIGHT ON" if n.left_light else " OPEN")
            right = " CLOSED" if n.right_door else (" LIGHT ON" if n.right_light else " OPEN")
            embed = discord.Embed(title="SECURITY OFFICE", description=f"*{n.cue}*", color=0x222222)
            embed.add_field(name="LEFT", value=left, inline=True)
            embed.add_field(name="RIGHT", value=right, inline=True)
            if n.left_light:
                west_threats = [x for x in ("Bonnie", "Foxy") if (x == "Bonnie" and n.current_room(x) == "LEFT_DOOR") or (x == "Foxy" and bool(n.foxy_run_at))]
                embed.add_field(name="WEST HALL — LIGHT ACTIVE", value=("️ " + ", ".join(west_threats) + " at the doorway!" if west_threats else "The west doorway is clear."), inline=False)
            if n.right_light:
                threats = [x for x in ("Chica", "Freddy") if n.current_room(x) == "RIGHT_DOOR"]
                embed.add_field(name="EAST HALL — LIGHT ACTIVE", value=("️ " + ", ".join(threats) + " at the doorway!" if threats else "The east doorway is clear."), inline=False)
        if n.danger_message and n.custom_ai is not None:
            embed.description = f" **{n.danger_message[:100]}**\n\n" + (embed.description or "")
        embed.set_image(url="attachment://fnaf-screen.png")
        embed.add_field(name="TIME", value=n.clock, inline=True)
        embed.add_field(name="POWER", value=f"{n.power:.0f}%", inline=True)
        usage_bars = min(6, n.usage)
        embed.add_field(name="USAGE", value="" * usage_bars + "" * (6 - usage_bars), inline=True)
        mode = "7TH NIGHT / CUSTOM" if n.custom_ai is not None else f"NIGHT {n.night}"
        embed.set_footer(text=f"{mode} • 12 AM–6 AM • {n.custom_duration:.0f}s shift")
        return embed

    async def start_night_from_interaction(self, interaction: discord.Interaction, number: int):
        await self.stop_session(interaction.user.id)
        n = Night(interaction.user.id, night=number)
        self.sessions[interaction.user.id] = n
        view = FNAFView(self, interaction.user.id, n, "office")
        await interaction.response.edit_message(embed=self.embed(n, "office"), view=view, attachments=[discord.File(self.image_for(n, "office"), filename="fnaf-screen.png")])
        n.message = await interaction.original_response()
        n.task = asyncio.create_task(self.run_night(n, view))

    async def run_night(self, n: Night, view: FNAFView):
        try:
            while not n.over and self.sessions.get(n.owner_id) is n:
                await asyncio.sleep(0.25)
                stamp = now()
                n.drain_power(stamp)
                if stamp - n.last_ai >= AI_INTERVAL:
                    n.last_ai = stamp
                    n.tick_ai(stamp)
                if n.elapsed >= n.custom_duration and not n.over:
                    n.finish(True, "6 AM — you survived the night!")
                # Discord cannot stream a continuously changing image. Re-upload the
                # current rendered frame at a steady cadence so the office, camera
                # feeds, clock, power meter, and animatronic positions behave like
                # a live game display. Keep this above one second to avoid edit spam.
                refresh_interval = 1.0 if view.screen == "camera" else UI_INTERVAL
                if n.message and (stamp - n.last_render >= refresh_interval or n.over):
                    n.last_render = stamp
                    view.build()
                    try:
                        await n.message.edit(embed=self.embed(n, view.screen), view=view, attachments=[discord.File(self.image_for(n, view.screen), filename="fnaf-screen.png")])
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        break
                if n.over:
                    break
        except asyncio.CancelledError:
            pass

    async def stop_session(self, user_id: int):
        previous = self.sessions.pop(user_id, None)
        if previous and previous.task and previous.task is not asyncio.current_task():
            previous.task.cancel()

    @fnaf.command(name="start", description="Open the FNAF 1 main menu")
    async def start(self, interaction: discord.Interaction):
        view = FNAFView(self, interaction.user.id)
        await interaction.response.send_message(embed=self.menu_embed(), view=view, file=discord.File(self.menu_image, filename="fnaf-screen.png"), ephemeral=True)

    @fnaf.command(name="create-night", description="Open the full custom night builder")
    async def create_night(self, interaction: discord.Interaction):
        editor = CustomNightView(self, interaction.user.id)
        await interaction.response.send_message(embed=editor.embed(), view=editor, ephemeral=True)

    @fnaf.command(name="library", description="Open your nights and custom characters")
    async def library(self, interaction: discord.Interaction):
        nights = await self.load_private_nights(interaction.user.id)
        characters = self.available_monsters_sync(interaction.user.id)
        embed = discord.Embed(title="YOUR FNAF LIBRARY", description=(
            f"**Saved nights:** {len(nights)} / 100\n"
            f"**Available characters:** {len(characters)}\n\n"
            "Use the first selector to inspect saved nights and the second selector to inspect characters. "
            "Select an item to see its description and expanded settings.\n\n"
            "Create a night with `/fnaf create-night`; create a private character with `/fnaf character-create`. "
            "Use `/fnaf visibility` to manage sharing and `/fnaf invite` to invite users to unlisted content."
        ), color=0x5865F2)
        view = UnifiedLibraryView(self, interaction.user.id, nights, characters)
        await interaction.response.send_message(embed=embed, view=view if nights or characters else None, ephemeral=True)

    @fnaf.command(name="character-create", description="Create a private character for your own custom nights")
    @app_commands.describe(name="Character name", image="Character image", jumpscare="Jumpscare image", route="Doorway route", ai="Default AI level", attack_delay="Attack delay in seconds", danger_message="Warning shown at the door", description="Character description shown in expanded details")
    @app_commands.choices(route=[app_commands.Choice(name="West / Left", value="left"), app_commands.Choice(name="East / Right", value="right")])
    async def character_create(self, interaction: discord.Interaction, name: str, image: discord.Attachment, jumpscare: discord.Attachment, route: app_commands.Choice[str], ai: app_commands.Range[int, 0, 20] = 10, attack_delay: app_commands.Range[int, 1, 20] = 5, danger_message: Optional[str] = None, description: Optional[str] = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        allowed = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
        if not name.strip() or len(name) > 32 or image.content_type not in allowed or jumpscare.content_type not in allowed or image.size > 8*1024*1024 or jumpscare.size > 8*1024*1024:
            await interaction.followup.send("Use a 1–32 character name and PNG/JPG/WEBP images up to 8 MB each.", ephemeral=True)
            return
        if Image is None:
            await interaction.followup.send("Pillow is required for character uploads.", ephemeral=True)
            return
        try:
            from io import BytesIO
            main_raw, scare_raw = await image.read(), await jumpscare.read()
            for raw in (main_raw, scare_raw):
                with Image.open(BytesIO(raw)) as check: check.verify()
            PRIVATE_MONSTER_ASSET_DIR.mkdir(parents=True, exist_ok=True)
            mid = uuid.uuid4().hex[:12]
            main_path = PRIVATE_MONSTER_ASSET_DIR / f"{interaction.user.id}_{mid}_main{allowed[image.content_type]}"
            scare_path = PRIVATE_MONSTER_ASSET_DIR / f"{interaction.user.id}_{mid}_scare{allowed[jumpscare.content_type]}"
            await asyncio.to_thread(main_path.write_bytes, main_raw)
            await asyncio.to_thread(scare_path.write_bytes, scare_raw)
            record = {"id": mid, "name": name.strip(), "author_id": interaction.user.id, "author": str(interaction.user), "ai": int(ai), "route": route.value, "image_path": str(main_path), "jumpscare_path": str(scare_path), "danger_message": (danger_message or "").strip()[:100], "description": (description or "").strip()[:300], "attack_delay": int(attack_delay), "created_at": datetime.now(timezone.utc).isoformat(), "private": True, "visibility": "private", "invited_users": []}
            records = await self.read_private_json(interaction.user.id, "monsters")
            if len(records) >= 100: raise ValueError("Your private character library is full (100 characters).")
            records.insert(0, record)
            await self.write_private_json(interaction.user.id, "monsters", records)
        except Exception as exc:
            await interaction.followup.send(f"Could not create private character: {exc}", ephemeral=True)
            return
        await interaction.followup.send(f" **{name}** created privately. It is now available in /fnaf create-night and your /fnaf library.", ephemeral=True)

    @fnaf.command(name="community", description="Browse and play custom nights published by everyone")
    async def community(self, interaction: discord.Interaction):
        records = [r for r in await self.load_community_nights() if r.get("visibility", "public") == "public" or str(interaction.user.id) in {str(x) for x in r.get("invited_users", [])}]
        if not records:
            await interaction.response.send_message("No public or invited custom nights are available. Open /fnaf start, choose Custom Night, then Publish.", ephemeral=True)
            return
        records.sort(key=lambda r: r.get("created_at", ""), reverse=True)
        view = CommunityNightView(self, interaction.user.id, records)
        embed = discord.Embed(title="COMMUNITY CUSTOM NIGHTS", description=f"{len(records)} published night(s). Select one to play.", color=0x5865F2)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


    @fnaf.command(name="night-description", description="Set the description for your active Custom Night draft")
    @app_commands.describe(description="Description shown when people inspect the night")
    async def night_description(self, interaction: discord.Interaction, description: str):
        editor = self.custom_editors.get(interaction.user.id)
        if editor is None:
            await interaction.response.send_message("Open `/fnaf create-night` before setting a night description.", ephemeral=True)
            return
        editor.description = description.strip()[:300]
        await interaction.response.send_message(f"Night description updated: {editor.description or 'No description.'}", ephemeral=True)

    @fnaf.command(name="night-assets", description="Upload a custom office background or night icon")
    @app_commands.describe(background="Office background image", icon="Custom Night icon", danger_message="Top-of-screen danger warning")
    async def night_assets(self, interaction: discord.Interaction, background: Optional[discord.Attachment] = None, icon: Optional[discord.Attachment] = None, danger_message: Optional[str] = None):
        editor = self.custom_editors.get(interaction.user.id)
        if editor is None:
            await interaction.response.send_message("Open /fnaf start and enter the Custom Night editor first.", ephemeral=True)
            return
        if background is None and icon is None and danger_message is None:
            await interaction.response.send_message("Attach a background or icon, or enter a danger message.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        allowed = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
        NIGHT_ASSET_DIR.mkdir(parents=True, exist_ok=True)
        try:
            for attachment, kind, limit in ((background, "background", 8 * 1024 * 1024), (icon, "icon", 4 * 1024 * 1024)):
                if attachment is None:
                    continue
                if attachment.content_type not in allowed or attachment.size > limit:
                    raise ValueError(f"{kind} must be PNG/JPG/WEBP and within the upload size limit.")
                raw = await attachment.read()
                if Image is None:
                    raise ValueError("Pillow is required to validate image uploads.")
                from io import BytesIO
                with Image.open(BytesIO(raw)) as image_check:
                    image_check.verify()
                path = NIGHT_ASSET_DIR / f"{interaction.user.id}_{kind}_{uuid.uuid4().hex[:8]}{allowed[attachment.content_type]}"
                await asyncio.to_thread(path.write_bytes, raw)
                if kind == "background":
                    editor.background_path = str(path)
                else:
                    editor.icon_path = str(path)
            if danger_message is not None:
                editor.danger_message = danger_message.strip()[:100]
        except Exception as exc:
            await interaction.followup.send(f"Could not update night assets: {exc}", ephemeral=True)
            return
        await interaction.followup.send("Custom Night assets/settings updated. Start or publish the night to apply them.", ephemeral=True)

    @fnaf.command(name="clanker-create", description="Upload a custom monster and its jumpscare for the community library")
    @app_commands.describe(name="Monster name", image="Main monster image", jumpscare="Jumpscare image", route="Which doorway it attacks", ai="AI level from 0 to 20", icon="Optional monster icon", danger_message="Warning displayed when it reaches the doorway", attack_delay="Seconds before attack if door stays open (1–20)", description="Character description shown in expanded details")
    @app_commands.choices(route=[app_commands.Choice(name="West / Left", value="left"), app_commands.Choice(name="East / Right", value="right")])
    async def monster_create(self, interaction: discord.Interaction, name: str, image: discord.Attachment, jumpscare: discord.Attachment, route: app_commands.Choice[str], ai: app_commands.Range[int, 0, 20] = 10, icon: Optional[discord.Attachment] = None, danger_message: Optional[str] = None, attack_delay: app_commands.Range[int, 1, 20] = 5, description: Optional[str] = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not name.strip() or len(name) > 32:
            await interaction.followup.send("Clanker names must be 1–32 characters.", ephemeral=True)
            return
        allowed = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
        if image.content_type not in allowed or jumpscare.content_type not in allowed:
            await interaction.followup.send("Both uploads must be PNG, JPG, or WEBP images.", ephemeral=True)
            return
        if image.size > 8 * 1024 * 1024 or jumpscare.size > 8 * 1024 * 1024 or (icon and icon.size > 4 * 1024 * 1024):
            await interaction.followup.send("Main/jumpscare images must be 8 MB or smaller; icon must be 4 MB or smaller.", ephemeral=True)
            return
        if icon and icon.content_type not in allowed:
            await interaction.followup.send("Monster icon must be PNG, JPG, or WEBP.", ephemeral=True)
            return
        try:
            MONSTER_ASSET_DIR.mkdir(parents=True, exist_ok=True)
            mid = uuid.uuid4().hex[:10]
            main_path = MONSTER_ASSET_DIR / f"{mid}_main{allowed[image.content_type]}"
            scare_path = MONSTER_ASSET_DIR / f"{mid}_scare{allowed[jumpscare.content_type]}"
            icon_path = MONSTER_ASSET_DIR / f"{mid}_icon{allowed[icon.content_type]}" if icon else None
            main_bytes = await image.read()
            scare_bytes = await jumpscare.read()
            icon_bytes = await icon.read() if icon else None
            if Image is None:
                raise ValueError("Pillow is required to validate uploaded images.")
            from io import BytesIO
            for raw in (main_bytes, scare_bytes, *([icon_bytes] if icon_bytes else [])):
                with Image.open(BytesIO(raw)) as check:
                    check.verify()
            await asyncio.to_thread(main_path.write_bytes, main_bytes)
            await asyncio.to_thread(scare_path.write_bytes, scare_bytes)
            if icon_path and icon_bytes:
                await asyncio.to_thread(icon_path.write_bytes, icon_bytes)
            record = {"id": mid, "name": name.strip(), "author_id": interaction.user.id, "author": str(interaction.user), "ai": int(ai), "route": route.value, "image_path": str(main_path), "jumpscare_path": str(scare_path), "icon_path": str(icon_path) if icon_path else "", "danger_message": (danger_message or "").strip()[:100], "description": (description or "").strip()[:300], "attack_delay": int(attack_delay), "created_at": datetime.now(timezone.utc).isoformat(), "visibility": "public", "invited_users": []}
            await self.save_monster(record)
        except Exception as exc:
            for candidate in (locals().get("main_path"), locals().get("scare_path"), locals().get("icon_path")):
                if isinstance(candidate, Path):
                    candidate.unlink(missing_ok=True)
            await interaction.followup.send(f"Could not publish clanker: {exc}", ephemeral=True)
            return
        embed = discord.Embed(title=f"Clanker published: {record['name']}", description=f"Creator: {record['author']}\nAI: {ai}/20\nRoute: {route.name}\nThis monster is now available in Custom Night.", color=0x5865F2)
        embed.set_image(url=image.url)
        if icon_path and icon_path.is_file():
            embed.set_thumbnail(url="attachment://monster-icon.png")
            await interaction.followup.send(embed=embed, file=discord.File(icon_path, filename="monster-icon.png"), ephemeral=True)
        else:
            await interaction.followup.send(embed=embed, ephemeral=True)

    @fnaf.command(name="character-edit", description="Change settings for one of your private custom characters")
    @app_commands.describe(name="Exact character name", ai="New default AI (0–20)", attack_delay="Seconds before attack (1–20)", danger_message="New doorway warning")
    async def character_edit(self, interaction: discord.Interaction, name: str, ai: Optional[app_commands.Range[int, 0, 20]] = None, attack_delay: Optional[app_commands.Range[int, 1, 20]] = None, danger_message: Optional[str] = None, description: Optional[str] = None):
        records = await self.read_private_json(interaction.user.id, "monsters")
        record = next((m for m in records if m.get("name", "").casefold() == name.casefold()), None)
        if not record:
            await interaction.response.send_message("I couldn't find that character in your private library. Names must match exactly.", ephemeral=True)
            return
        if ai is None and attack_delay is None and danger_message is None and description is None:
            await interaction.response.send_message("Provide at least one setting to change: AI, attack delay, or danger message.", ephemeral=True)
            return
        if ai is not None: record["ai"] = int(ai)
        if attack_delay is not None: record["attack_delay"] = int(attack_delay)
        if danger_message is not None: record["danger_message"] = danger_message.strip()[:100]
        if description is not None: record["description"] = description.strip()[:300]
        await self.write_private_json(interaction.user.id, "monsters", records)
        await interaction.response.send_message(f"Updated private character **{record['name']}**. New defaults: AI {record.get('ai', 0)}/20, attack delay {record.get('attack_delay', 5)}s.", ephemeral=True)

    @fnaf.command(name="character-delete", description="Delete one of your private custom characters")
    async def character_delete(self, interaction: discord.Interaction, name: str):
        records = await self.read_private_json(interaction.user.id, "monsters")
        target = next((m for m in records if m.get("name", "").casefold() == name.casefold()), None)
        if not target:
            await interaction.response.send_message("That private character wasn't found.", ephemeral=True)
            return
        records = [m for m in records if m.get("id") != target.get("id")]
        await self.write_private_json(interaction.user.id, "monsters", records)
        for key in ("image_path", "jumpscare_path"):
            path = Path(target.get(key, ""))
            if path.is_file(): path.unlink(missing_ok=True)
        await interaction.response.send_message(f"Deleted **{target['name']}** from your private character library.", ephemeral=True)

    @fnaf.command(name="monsters", description="Browse clankers published to this server's library")
    async def monsters(self, interaction: discord.Interaction):
        records = self.available_monsters_sync(interaction.user.id)
        if not records:
            await interaction.response.send_message("No public, invited, or private custom characters are available. Use /fnaf clanker-create to publish one.", ephemeral=True)
            return
        view = CharacterBrowserView(self, interaction.user.id, records)
        await interaction.response.send_message(embed=discord.Embed(title="AVAILABLE CUSTOM CHARACTERS", description=f"{len(records)} character(s) available. Select one to view its description and settings.", color=0x5865F2), view=view, ephemeral=True)

    @fnaf.command(name="visibility", description="Set one of your nights or characters to public, unlisted, or private")
    @app_commands.choices(kind=[app_commands.Choice(name="Custom Night", value="night"), app_commands.Choice(name="Character", value="monster")], visibility=[app_commands.Choice(name="Public — everyone can find it", value="public"), app_commands.Choice(name="Unlisted — invite-only", value="unlisted"), app_commands.Choice(name="Private — only you", value="private")])
    @app_commands.describe(kind="Which type of content", content_id="The content ID shown in your library/community details", visibility="Who can access it")
    async def visibility(self, interaction: discord.Interaction, kind: app_commands.Choice[str], content_id: str, visibility: app_commands.Choice[str]):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            record = await self.set_content_visibility(kind.value, content_id.strip(), interaction.user.id, visibility.value)
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        if record is None:
            await interaction.followup.send("I couldn't find content with that ID owned by you. Check the ID in /fnaf library or the published content details.", ephemeral=True)
            return
        explanations = {"public": "Everyone can discover and use it.", "unlisted": "It won't appear in public browsing. You and people you invite can access it.", "private": "It is removed from other users' inventories and only you can access it."}
        await interaction.followup.send(f"**{record.get('name', 'Content')}** is now **{visibility.value.upper()}**. {explanations[visibility.value]}", ephemeral=True)

    @fnaf.command(name="invite", description="Invite someone to one of your unlisted nights or characters")
    @app_commands.choices(kind=[app_commands.Choice(name="Custom Night", value="night"), app_commands.Choice(name="Character", value="monster")])
    @app_commands.describe(kind="Content type", content_id="Your unlisted content ID", member="Person to add to its inventory")
    async def invite(self, interaction: discord.Interaction, kind: app_commands.Choice[str], content_id: str, member: discord.Member):
        if member.bot:
            await interaction.response.send_message("You can't invite bots to a private content inventory.", ephemeral=True)
            return
        if member.id == interaction.user.id:
            await interaction.response.send_message("You already own this content.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        ok, message = await self.invite_content(kind.value, content_id.strip(), interaction.user.id, member.id)
        if not ok:
            await interaction.followup.send(message, ephemeral=True)
            return
        await interaction.followup.send(f"Added **{member.display_name}** to the unlisted content's access list and placed it in their library. {message}", ephemeral=True)

    @fnaf.command(name="content-info", description="View the ID, visibility, owner and sharing status of custom content")
    @app_commands.choices(kind=[app_commands.Choice(name="Custom Night", value="night"), app_commands.Choice(name="Character", value="monster")])
    async def content_info(self, interaction: discord.Interaction, kind: app_commands.Choice[str], content_id: str):
        record = None
        if kind.value == "night":
            candidates = await self.load_private_nights(interaction.user.id) + await self.load_community_nights()
        else:
            candidates = self.load_private_monsters_sync(interaction.user.id) + await self.load_monsters()
        for item in candidates:
            if str(item.get("id")) == content_id.strip():
                visibility = item.get("visibility", "private" if item.get("private") else "public")
                if visibility == "public" or self._owner_matches(item, interaction.user.id) or str(interaction.user.id) in {str(x) for x in item.get("invited_users", [])} or item.get("shared"):
                    record = item
                    break
        if record is None:
            await interaction.response.send_message("That content isn't visible to you.", ephemeral=True)
            return
        invited = record.get("invited_users", [])
        embed = discord.Embed(title=record.get("name", "Custom content"), description=f"**ID:** {record.get('id')}\n**Type:** {kind.name}\n**Visibility:** {record.get('visibility', 'private').title()}\n**Creator:** {record.get('author', 'Unknown')}\n**Invited users:** {len(invited)}", color=0x5865F2)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @fnaf.command(name="stop", description="Stop your current FNAF night")
    async def stop(self, interaction: discord.Interaction):
        await self.stop_session(interaction.user.id)
        await interaction.response.send_message("Your FNAF session has been stopped.", ephemeral=True)

    async def cog_unload(self):
        for user_id in list(self.sessions):
            await self.stop_session(user_id)
