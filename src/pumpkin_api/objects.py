"""Python-friendly views of Pumpkin's WIT resources."""

from math import dist, floor
from typing import NamedTuple

from wit.imports.pumpkin.plugin_v0_2 import (
    command, common, damage_types, entity_types, particles, sounds, status_effect, uuid, world,
)

from .items import Inventory, Item, PlayerInventory, _copy_raw
from .permissions import Permission, permission_level
from .values import enum_value, key, message

GameMode = common.GameMode
EntityType = entity_types.EntityType
DamageType = damage_types.DamageType
Sound = sounds.Sound
SoundCategory = sounds.SoundCategory
Particle = particles.Particle
Effect = status_effect.StatusEffectType
BlockFlags = world.BlockFlags
DEFAULT_BLOCK_FLAGS = BlockFlags.NOTIFY_NEIGHBORS | BlockFlags.NOTIFY_LISTENERS


class Position(NamedTuple):
    x: float
    y: float
    z: float

    def distance(self, other):
        return dist(self, other)

    def offset(self, x=0, y=0, z=0):
        return Position(self.x + x, self.y + y, self.z + z)

    def block(self):
        return BlockPosition(floor(self.x), floor(self.y), floor(self.z))


class BlockPosition(NamedTuple):
    x: int
    y: int
    z: int

    def to_raw(self):
        return common.BlockPos(*self)


def _block_pos(position):
    if isinstance(position, common.BlockPos):
        return position
    return Position(*position).block().to_raw()


def _optional(wrapper, value):
    return None if value is None else wrapper(value)


def _uuid(value):
    parsed = uuid.parse(value) if isinstance(value, str) else value
    if parsed is None:
        raise ValueError("invalid UUID")
    return parsed


class Player:
    def __init__(self, raw, server=None):
        self.raw = raw
        self.server = server

    @property
    def name(self):
        return self.raw.get_name()

    @property
    def uuid(self):
        return uuid.to_string(self.raw.get_id())

    @property
    def entity(self):
        return Entity(self.raw.as_entity())

    @property
    def position(self):
        return Position(*self.raw.get_position())

    @property
    def yaw(self):
        return self.raw.get_yaw()

    @property
    def pitch(self):
        return self.raw.get_pitch()

    @property
    def velocity(self):
        return self.entity.velocity

    @velocity.setter
    def velocity(self, value):
        self.raw.set_velocity(tuple(value))

    @property
    def world(self):
        return World(self.raw.get_world())

    @property
    def health(self):
        return self.raw.get_health()

    @health.setter
    def health(self, value):
        self.raw.set_health(value)

    @property
    def max_health(self):
        return self.raw.get_max_health()

    @max_health.setter
    def max_health(self, value):
        self.raw.set_max_health(value)

    @property
    def food(self):
        return self.raw.get_food_level()

    async def set_food(self, value):
        await self.raw.set_food_level(value)

    @property
    def saturation(self):
        return self.raw.get_saturation()

    @saturation.setter
    def saturation(self, value):
        self.raw.set_saturation(value)

    @property
    def experience_level(self):
        return self.raw.get_experience_level()

    @property
    def experience_points(self):
        return self.raw.get_experience_points()

    async def set_experience_level(self, value):
        await self.raw.set_experience_level(value)

    async def add_experience(self, points):
        await self.raw.add_experience_points(points)

    @property
    def gamemode(self):
        return self.raw.get_gamemode()

    async def set_gamemode(self, mode):
        return await self.raw.set_gamemode(enum_value(GameMode, mode))

    @property
    def ping(self):
        return self.raw.get_ping()

    @property
    def locale(self):
        return self.raw.get_locale()

    @property
    def display_name(self):
        return self.raw.get_display_name().get_text()

    @display_name.setter
    def display_name(self, name):
        self.raw.set_display_name(message(name))

    @property
    def flying(self):
        return self.raw.is_flying()

    @flying.setter
    def flying(self, value):
        self.raw.set_flying(value)

    @property
    def allow_flight(self):
        return self.raw.get_abilities().allow_flying

    @allow_flight.setter
    def allow_flight(self, value):
        self.raw.set_allow_flight(value)

    @property
    def sneaking(self):
        return self.raw.is_sneaking()

    @property
    def sprinting(self):
        return self.raw.is_sprinting()

    @property
    def on_ground(self):
        return self.raw.is_on_ground()

    @property
    def inventory(self):
        return PlayerInventory(self.raw.get_inventory())

    @property
    def ender_chest(self):
        return Inventory(self.raw.get_ender_chest())

    def send_message(self, value, **style):
        self.raw.send_system_message(message(value, **style), False)

    def action_bar(self, value, **style):
        self.raw.send_system_message(message(value, **style), True)

    def title(self, title, subtitle=None, *, fade_in=10, stay=70, fade_out=20):
        self.raw.send_title_animation(fade_in, stay, fade_out)
        if subtitle is not None:
            self.raw.show_subtitle(message(subtitle))
        self.raw.show_title(message(title))

    def clear_title(self):
        self.raw.reset_title()

    async def teleport(self, position, *, world=None, yaw=None, pitch=None):
        destination = self.world if world is None else world
        await self.raw.teleport(tuple(position), yaw, pitch, destination.raw)

    def look_at(self, position):
        self.raw.look_at(tuple(position))

    @property
    def permission_level(self):
        return self.raw.get_permission_level().value

    async def set_permission_level(self, level):
        await self.raw.set_permission_level(permission_level(level))

    async def has_permission(self, node):
        return await self.raw.has_permission(node)

    def permission_override(self, node):
        return self.raw.has_permission_set(node)

    def set_permission(self, node, value):
        if type(value) is not bool:
            raise TypeError("permission overrides must be booleans")
        self.raw.set_permission(node, value)

    def grant_permission(self, node):
        self.set_permission(node, True)

    def deny_permission(self, node):
        self.set_permission(node, False)

    def unset_permission(self, node):
        self.raw.unset_permission(node)

    async def heal(self, amount):
        await self.raw.heal(amount)

    async def damage(self, amount, cause=DamageType.GENERIC):
        await self.raw.damage(amount, enum_value(DamageType, cause))

    async def effect(self, effect, *, duration=200, amplifier=0, ambient=False,
                     particles=True, icon=True):
        effect = status_effect.StatusEffectInstance(
            enum_value(Effect, effect), duration, amplifier, ambient, particles, icon
        )
        await self.raw.add_effect(effect)

    def remove_effect(self, effect):
        self.raw.remove_effect(enum_value(Effect, effect))

    def clear_effects(self):
        self.raw.clear_effects()

    def play_sound(self, sound, *, position=None, category="master", volume=1.0, pitch=1.0):
        category = enum_value(SoundCategory, category)
        if isinstance(sound, Sound):
            if position is None:
                self.raw.play_sound(sound, category, volume, pitch)
            else:
                self.raw.play_sound_at(tuple(position), sound, category, volume, pitch)
        elif position is None:
            self.raw.play_custom_sound(key(sound), category, volume, pitch)
        else:
            self.raw.play_custom_sound_at(tuple(position), key(sound), category, volume, pitch)

    def stop_sound(self, sound=None, *, category=None):
        category = None if category is None else enum_value(SoundCategory, category)
        if sound is None or isinstance(sound, Sound):
            self.raw.stop_sound(sound, category)
        else:
            self.raw.stop_custom_sound(key(sound), category)

    def spawn_particles(self, particle, position=None, *, count=1, offset=(0, 0, 0), speed=0.0):
        position = self.position if position is None else position
        self.raw.spawn_particles(
            enum_value(Particle, particle), tuple(position), count, tuple(offset), speed
        )

    async def give(self, item, *, drop_leftover=False):
        return await self.inventory.give(item, drop_leftover=drop_leftover)

    async def open_menu(self, menu):
        await self.raw.open_gui(menu.raw)

    async def close_menu(self):
        await self.raw.close_inventory()


class Entity:
    def __init__(self, raw):
        self.raw = raw

    @property
    def id(self):
        return self.raw.get_id()

    @property
    def uuid(self):
        return uuid.to_string(self.raw.get_uuid())

    @property
    def type(self):
        return self.raw.get_type()

    @property
    def name(self):
        return self.raw.get_name().get_text()

    @property
    def custom_name(self):
        value = self.raw.get_custom_name()
        return None if value is None else value.get_text()

    @custom_name.setter
    def custom_name(self, value):
        if value is None:
            self.raw.clear_custom_name()
        else:
            self.raw.set_custom_name(message(value))

    @property
    def name_visible(self):
        return self.raw.is_custom_name_visible()

    @name_visible.setter
    def name_visible(self, value):
        self.raw.set_custom_name_visible(value)

    @property
    def position(self):
        return Position(*self.raw.get_position())

    @property
    def world(self):
        return World(self.raw.get_world())

    @property
    def yaw(self):
        return self.raw.get_yaw()

    @property
    def pitch(self):
        return self.raw.get_pitch()

    @property
    def velocity(self):
        return Position(*self.raw.get_velocity())

    @velocity.setter
    def velocity(self, value):
        self.raw.set_velocity(tuple(value))

    @property
    def living(self):
        return _optional(LivingEntity, self.raw.as_living())

    @property
    def mob(self):
        return _optional(Mob, self.raw.as_mob())

    @property
    def valid(self):
        return self.raw.is_valid()

    @property
    def dead(self):
        return self.raw.is_dead()

    @property
    def glowing(self):
        return self.raw.is_glowing()

    @glowing.setter
    def glowing(self, value):
        self.raw.set_glowing(value)

    @property
    def invisible(self):
        return self.raw.is_invisible()

    @invisible.setter
    def invisible(self, value):
        self.raw.set_invisible(value)

    @property
    def invulnerable(self):
        return self.raw.is_invulnerable()

    @invulnerable.setter
    def invulnerable(self, value):
        self.raw.set_invulnerable(value)

    @property
    def gravity(self):
        return self.raw.has_gravity()

    @gravity.setter
    def gravity(self, value):
        self.raw.set_has_gravity(value)

    @property
    def tags(self):
        return set(self.raw.get_scoreboard_tags())

    def add_tag(self, tag):
        return self.raw.add_scoreboard_tag(tag)

    def remove_tag(self, tag):
        return self.raw.remove_scoreboard_tag(tag)

    def nearby(self, radius):
        return [Entity(value) for value in self.raw.get_nearby_entities(radius, radius, radius)]

    async def teleport(self, position, *, world=None, yaw=None, pitch=None):
        destination = self.world if world is None else world
        if yaw is None and pitch is None:
            await self.raw.teleport(tuple(position), destination.raw)
        else:
            await self.raw.teleport_with_rotation(
                tuple(position), self.yaw if yaw is None else yaw,
                self.pitch if pitch is None else pitch, destination.raw
            )

    def remove(self):
        self.raw.remove()


class LivingEntity:
    def __init__(self, raw):
        self.raw = raw

    @property
    def entity(self):
        return Entity(self.raw.as_entity())

    @property
    def health(self):
        return self.raw.get_health()

    @health.setter
    def health(self, value):
        self.raw.set_health(value)

    @property
    def max_health(self):
        return self.raw.get_max_health()

    @max_health.setter
    def max_health(self, value):
        self.raw.set_max_health(value)

    async def heal(self, amount):
        await self.raw.heal(amount)

    async def damage(self, amount, cause=DamageType.GENERIC):
        await self.raw.damage(amount, enum_value(DamageType, cause))

    def equipment(self, slot):
        value = self.raw.get_equipment(enum_value(world.EquipmentSlot, slot))
        return Item.from_raw(value)

    async def set_equipment(self, slot, item):
        await self.raw.set_equipment(enum_value(world.EquipmentSlot, slot),
                                     await _copy_raw(item))


class Mob:
    def __init__(self, raw):
        self.raw = raw

    @property
    def entity(self):
        return Entity(self.raw.as_entity())

    @property
    def living(self):
        return LivingEntity(self.raw.as_living())

    @property
    def ai(self):
        return not self.raw.is_ai_disabled()

    @ai.setter
    def ai(self, value):
        self.raw.set_ai_disabled(not value)

    @property
    def target(self):
        return _optional(Entity, self.raw.get_target())

    @target.setter
    def target(self, value):
        self.raw.set_target(None if value is None else value.raw)

    def navigate(self, position, *, speed=1.0):
        return self.raw.navigate_to_pos(tuple(position), speed)

    def stop_navigation(self):
        self.raw.stop_navigation()


class Sender:
    def __init__(self, raw, server):
        self.raw = raw
        self.server = server

    @property
    def name(self):
        return self.raw.get_name()

    @property
    def player(self):
        value = self.raw.as_player()
        return Player(value, self.server) if value is not None else None

    @property
    def is_player(self):
        return self.raw.is_player()

    @property
    def is_console(self):
        return self.raw.is_console()

    @property
    def permission_level(self):
        return self.raw.permission_level().value

    async def has_permission(self, node):
        return await self.raw.has_permission(node)

    def has_permission_level(self, level):
        return self.raw.has_permission_level(command.PermissionLevel(permission_level(level).value))

    def send_message(self, value, **style):
        self.raw.send_message(message(value, **style))

    def send_error(self, value, **style):
        self.raw.send_error(message(value, **style))


class Server:
    def __init__(self, raw):
        self.raw = raw

    @property
    def players(self):
        return [Player(value, self) for value in self.raw.get_all_players()]

    @property
    def player_count(self):
        return self.raw.get_player_count()

    @property
    def worlds(self):
        return [World(value) for value in self.raw.get_all_worlds()]

    @property
    def permissions(self):
        return {value.node: Permission.from_raw(value) for value in self.raw.get_all_permissions()}

    @property
    def tps(self):
        return self.raw.get_tps()

    @property
    def mspt(self):
        return self.raw.get_mspt()

    def player(self, name):
        value = self.raw.get_player_by_name(name)
        return Player(value, self) if value is not None else None

    def player_by_uuid(self, value):
        player = self.raw.get_player_by_uuid(_uuid(value))
        return Player(player, self) if player is not None else None

    def world(self, name):
        return _optional(World, self.raw.get_world_by_name(name))

    def broadcast(self, value, **style):
        if not isinstance(value, str):
            raise TypeError("broadcast expects a string")
        for player in self.players:
            player.send_message(value, **style)


class World:
    def __init__(self, raw):
        self.raw = raw

    @property
    def name(self):
        return self.raw.get_name()

    @property
    def dimension(self):
        return self.raw.get_dimension()

    @property
    def seed(self):
        return self.raw.get_seed()

    @property
    def time(self):
        return self.raw.get_time_of_day()

    @time.setter
    def time(self, value):
        self.raw.set_time_of_day(value)

    @property
    def spawn(self):
        value = self.raw.get_spawn_location().pos
        return BlockPosition(value.x, value.y, value.z)

    def set_spawn(self, position, *, yaw=0.0, pitch=0.0):
        self.raw.set_spawn_location(world.WorldSpawnLocation(_block_pos(position), yaw, pitch))

    @property
    def raining(self):
        return self.raw.is_raining()

    @property
    def thundering(self):
        return self.raw.is_thundering()

    async def set_weather(self, *, raining, thundering=False):
        if thundering and not raining:
            raise ValueError("thunder requires rain")
        await self.raw.set_raining(raining)
        await self.raw.set_thundering(thundering)

    @property
    def entities(self):
        return [Entity(value) for value in self.raw.get_entities()]

    def entity(self, entity_id):
        return _optional(Entity, self.raw.get_entity_by_id(entity_id))

    def entity_by_uuid(self, value):
        return _optional(Entity, self.raw.get_entity_by_uuid(_uuid(value)))

    def entities_in(self, minimum, maximum):
        return [Entity(value) for value in self.raw.get_entities_in_box(tuple(minimum), tuple(maximum))]

    async def spawn_entity(self, entity_type, position):
        return Entity(await self.raw.spawn_entity(enum_value(EntityType, entity_type), tuple(position)))

    def block(self, position):
        return self.raw.get_block_state(_block_pos(position))

    async def set_block(self, position, name, *, properties=None, flags=DEFAULT_BLOCK_FLAGS):
        pos = _block_pos(position)
        if properties is None:
            return await self.raw.set_block_by_name(pos, key(name), flags)
        state = world.resolve_block_state(key(name), list(properties.items()))
        if state is None:
            return False
        if properties:
            resolved = dict(world.get_block_properties(state))
            if any(resolved.get(name) != value for name, value in properties.items()):
                return False
        await self.raw.set_block_state(pos, state, flags)
        return True

    async def break_block(self, position, *, drops=True, flags=DEFAULT_BLOCK_FLAGS):
        return await self.raw.break_block(_block_pos(position), drops, flags)

    def highest_y(self, x, z):
        return self.raw.get_top_block_y(x, z)

    def chunk_loaded(self, x, z):
        return self.raw.is_chunk_loaded(x, z)

    async def drop_item(self, position, item, *, naturally=False):
        drop = self.raw.drop_item_naturally if naturally else self.raw.drop_item
        return Entity(await drop(tuple(position), await item.raw.clone()))

    async def strike_lightning(self, position, *, effect_only=False):
        await self.raw.strike_lightning(tuple(position), effect_only)

    async def save(self):
        await self.raw.save()

    def play_sound(self, sound, position, *, category="master", volume=1.0, pitch=1.0):
        category = enum_value(SoundCategory, category)
        if isinstance(sound, Sound):
            self.raw.play_sound(sound, category, tuple(position), volume, pitch)
        else:
            self.raw.play_custom_sound(key(sound), category, tuple(position), volume, pitch)

    def spawn_particles(self, particle, position, *, count=1, offset=(0, 0, 0), speed=0.0):
        self.raw.spawn_particle(
            enum_value(Particle, particle), tuple(position), tuple(offset), speed, count
        )
