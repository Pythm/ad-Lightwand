""" What Zigbee2MQTT tells about its devices and groups, as data. Nothing here talks to AppDaemon.

Zigbee2MQTT keeps two retained messages: '<base>/bridge/devices' with every device and what it exposes, and
'<base>/bridge/groups' with the members of every group. From them follows what a light can do: a frozenset of
'brightness', 'color_temp' and 'color' (empty: only on / off). None means that the lists do not tell. """

from __future__ import annotations

import json
from typing import Dict, FrozenSet, List, Optional, Tuple

Abilities = Optional[FrozenSet[str]]

DEVICES = 'bridge/devices'
GROUPS = 'bridge/groups'

def bases(topic: str) -> List[str]:
    """ Every base topic the light *topic* can belong to. The name of a device may contain '/' and so may
    the base topic, so each split of the topic is one. """

    parts = topic.split('/')
    return ['/'.join(parts[:n]) for n in range(1, len(parts))]

def _ability(feature: dict) -> Optional[str]:
    """ The ability one exposed feature stands for, None when it is not one of a light. """

    name = feature.get('name')
    if name in ('brightness', 'color_temp'):
        return name
    if feature.get('type') == 'composite' and (feature.get('property') == 'color' or name in ('color_xy', 'color_hs')):
        return 'color'
    return None

def _abilities(definition) -> Abilities:
    """ What a device can do, from its 'exposes' and the features inside them. None when that is not known:
    no definition, nothing that turns on and off, or features per endpoint (each endpoint then has its own
    topic and keys). """

    if not isinstance(definition, dict) or not isinstance(definition.get('exposes'), list):
        return None
    found = set()
    has_state = False
    waiting = list(definition['exposes'])
    while waiting:
        feature = waiting.pop()
        if not isinstance(feature, dict):
            continue
        ability = _ability(feature)
        is_state = feature.get('name') == 'state'
        nested = feature.get('features') if feature.get('type') != 'composite' else None
        if (ability is not None or is_state or nested) and feature.get('endpoint'):
            return None
        if ability is not None:
            found.add(ability)
        has_state = has_state or is_state
        if isinstance(nested, list):
            waiting.extend(nested)
    return frozenset(found) if found or has_state else None

def _entries(payload) -> list:
    """ The dicts of a list message. Raises ValueError for a payload that is not a list. """

    entries = json.loads(payload)
    if not isinstance(entries, list):
        raise ValueError(f"expected a list, got {type(entries).__name__}")
    return [entry for entry in entries if isinstance(entry, dict)]

def read_devices(payload) -> Tuple[Dict[str, Abilities], Dict[str, Abilities]]:
    """ (abilities per friendly name, abilities per ieee address) of a '<base>/bridge/devices' message. """

    by_name: Dict[str, Abilities] = {}
    by_address: Dict[str, Abilities] = {}
    for device in _entries(payload):
        abilities = _abilities(device.get('definition'))
        by_name[str(device.get('friendly_name'))] = abilities
        by_address[str(device.get('ieee_address'))] = abilities
    return by_name, by_address

def read_groups(payload) -> Dict[str, List[str]]:
    """ The ieee addresses of the members per friendly name, of a '<base>/bridge/groups' message. """

    groups: Dict[str, List[str]] = {}
    for group in _entries(payload):
        members = group.get('members')
        groups[str(group.get('friendly_name'))] = [
            str(member.get('ieee_address')) if isinstance(member, dict) else ''
            for member in (members if isinstance(members, list) else [])
        ]
    return groups

class Bridge:
    """ The last lists of one Zigbee2MQTT (one base topic). """

    def __init__(self, base: str):

        self.base = base
        self._by_name: Dict[str, Abilities] = {}
        self._by_address: Dict[str, Abilities] = {}
        self._groups: Dict[str, List[str]] = {}
        self._last: dict = {}           # list -> hash of its last payload

    def update(self, kind: str, payload) -> bool:
        """ Takes a new message of the list *kind* (DEVICES / GROUPS). False when it is the same message
        again: it is retained, so it comes again whenever something subscribes to it. Raises when the
        message can not be read; the lists are then kept as they were. """

        mark = hash(payload)
        if self._last.get(kind) == mark:
            return False
        if kind == DEVICES:
            self._by_name, self._by_address = read_devices(payload)
        else:
            self._groups = read_groups(payload)
        self._last[kind] = mark
        return True

    def abilities(self, topic: str) -> Abilities:
        """ What the light with this state *topic* can do. A group can do what all its members can. None when
        the lists do not tell: not a device or group of this Zigbee2MQTT, or a device / member that is not
        known. """

        prefix = self.base + '/'
        if not topic.startswith(prefix):
            return None
        name = topic[len(prefix):]
        if name in self._by_name:
            return self._by_name[name]
        members = [self._by_address.get(address) for address in self._groups.get(name, [])]
        if not members or None in members:
            return None
        return frozenset.intersection(*members)
