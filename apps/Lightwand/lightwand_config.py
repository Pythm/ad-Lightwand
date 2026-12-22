from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Mapping, Optional, Union
from pydantic import BaseModel

State = Literal['turn_off', 'turn_on', 'adjust', 'lux_controlled', 'manual', 'pass', 'none', 'adaptive', 'set_once', 'remember', 'circadian']

def filter_none(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}

class Sensor(BaseModel):
    sensor: str
    delay: int = 0
    constraints: Optional[str] = None
    handler: Any | None = None
    last_state: bool | None = None
    @classmethod
    def from_yaml(cls, d: Mapping[str, Any]) -> 'Sensor':
        d = dict(d)
        if 'motion_sensor' in d:
            d['sensor'] = d.pop('motion_sensor')
        if 'tracker' in d:
            d['sensor'] = d.pop('tracker')
        if 'motion_constraints' in d:
            d['constraints'] = d.pop('motion_constraints')
        if 'tracker_constraints' in d:
            d['constraints'] = d.pop('tracker_constraints')
        return cls(**d)

@dataclass
class MediaPlayer:
    """ One entry of a room's `mediaplayers` list, and what the room keeps for it while it runs. """
    entity: str
    mode: str
    delay: int = 0                  # seconds the media mode is kept after the player went to an off state
    paused_delay: int = 0           # seconds the media mode is kept after the player went from on to paused / idle
    group: Optional[int] = None     # group of the last state seen (on / paused / off, see lightwand.py)
    handler: Any = None             # timer of the running window, None: no window
    paused_window: bool = False     # the running window is the paused window

    @classmethod
    def from_yaml(cls, d: Mapping[str, Any]) -> 'MediaPlayer':
        return cls(
            entity = d['mediaplayer'],
            mode = d['mode'],
            delay = int(d.get('delay', 0) or 0),
            paused_delay = int(d.get('paused_delay', 0) or 0),
        )

@dataclass
class LightMode:
    mode: str = 'none'
    noMotion: bool = False
    light_properties: Optional[LightProperties] = None
    automations: Optional[List[Automation]] = None
    original_automations: Optional[List[Automation]] = None
    motionlights: Optional[Union[List[Automation], LightProperties]] = None
    original_motionlights: Optional[Union[List[Automation], LightProperties]] = None

@dataclass
class LightProperties:
    offset: int = 0
    state: State = 'none'
    light_data: Optional[Dict[str, Any]] = None
    toggle: Optional[int] = None
    max_brightness_pct: Optional[int] = None
    min_brightness_pct: Optional[int] = None

    def _get_from_light_data(self, *keys: str) -> Any:
        if not self.light_data:
            return None
        for k in keys:
            if k in self.light_data:
                return self.light_data[k]
        return None

    def _set_to_light_data(self, value: Any, *keys: str) -> None:
        if self.light_data is None:
            self.light_data = {}
        for k in keys:
            if k in self.light_data:
                self.light_data[k] = value
                return
        self.light_data[keys[0]] = value

    @property
    def brightness(self) -> Optional[int]:
        raw = self._get_from_light_data('brightness', 'value')
        return int(raw) if raw is not None else None

    @brightness.setter
    def brightness(self, value: int) -> None:
        self._set_to_light_data(value, 'brightness', 'value')

    def brightness_kwargs(self) -> dict:
        return filter_none({
            'max_brightness': self.max_brightness_pct,
            'min_brightness': self.min_brightness_pct,
        })
    def resolve_brightness_to_255(self) -> int:
        """ Helper to convert a brightness into a comparable 0-255 integer. """
        if self.state == 'adaptive' and self.max_brightness_pct is not None:
            return int((self.max_brightness_pct / 100.0) * 255)
        if self.brightness is not None:
            return self.brightness
        return 0

_LIGHT_PROPERTY_KEYS = frozenset(LightProperties.__dataclass_fields__)
_AUTOMATION_DEFAULTS = {
    'time': '00:00:00',
    'orLater': None,
    'stoptime': '00:00:00',
    'dimrate': None,
    'fixed': False,
    'glide': None,
    'direction': None,
}

@dataclass(init=False)
class Automation:
    """ One entry of an automations / motionlights list. The YAML entry mixes the keys of the entry
    itself (time, orLater, dimrate, fixed, glide) with the keys of LightProperties (state, light_data, offset, ...).
    Unknown keys are ignored. """

    time: str = '00:00:00'
    orLater: Optional[str] = None
    stoptime: str = '00:00:00'      # accepted, never read
    dimrate: Optional[int] = None
    fixed: bool = False
    # 'hue': a 'circadian' entry glides to the next one round the colour wheel
    glide: Optional[str] = field(default = None, repr = False)
    # With 'glide: hue': 'forward' (the hue goes up) or 'reverse' (down) instead of the shorter way
    direction: Optional[str] = field(default = None, repr = False)

    light_properties: LightProperties = field(default_factory=LightProperties, init=False)

    def __init__(self, **kwargs):
        for name, default in _AUTOMATION_DEFAULTS.items():
            setattr(self, name, kwargs.get(name, default))
        self.light_properties = LightProperties(
            **{k: v for k, v in kwargs.items() if k in _LIGHT_PROPERTY_KEYS}
        )

    @property
    def state(self) -> State:
        """ The state of the entry. Stored once, in light_properties. """
        return self.light_properties.state

@dataclass
class LightSpec:
    lights: List[str]
    automations: List[Automation] = field(default_factory=list)
    motionlights: Optional[Union[List[Automation], LightProperties]] = None
    light_modes: Optional[List[LightMode]] = None
    lux_constraint: Optional[float] = None
    room_lux_constraint: Optional[float] = None
    conditions: Optional[List[str]] = None
    keep_on_conditions: Optional[List[str]] = None
    # night_motion, dim_while_motion, take_manual_control, verify_if_executed.
    # A list in YAML; the builder turns it into {option: True}.
    options: Optional[Dict[str, Any]] = None
    adaptive_switch: Optional[str] = None
    adaptive_sleep_mode: Optional[str] = None
    settle_time: int = 15                 # seconds the on/off state must be stable before it is trusted
    # Circadian curve: the settings of this light (a list of keys). False: the light never follows the
    # curve of the room by itself.
    circadian: Any = None
    # ToggleLights only. Set by the room, not read from the light dict by the builder.
    toggle: Optional[int] = None
    num_dim_steps: Optional[int] = None
    toggle_speed: Optional[float] = None
    prewait_toggle: Optional[float] = None

@dataclass
class RoomOptions:
    """ What every light of a room gets from the configuration of the room. """

    hass_namespace: str = 'default'
    mqtt_namespace: str = 'mqtt'
    night_motion: bool = False
    dim_while_motion: bool = False
    take_manual_control: bool = False
    verify_if_executed: bool = False
    random_turn_on_delay: int = 0
    adaptive_switch: Optional[str] = None
    adaptive_sleep_mode: Optional[str] = None
    hold_off_by_hand: bool = False        # roomtype bedroom: a light turned off by hand stays off
    circadian: Optional[dict] = None      # the 'circadian' block of the room. None: the room has no block

@dataclass
class LightConfig:
    """ Everything one light is built from: its LightSpec with the options of the light applied
    over the options of the room. Made by lightwand_factory.resolve_light_config. """

    lights: List[str]
    light_modes: Optional[List[LightMode]] = None
    automations: Optional[List[Automation]] = None
    motionlight: Optional[Union[List[Automation], LightProperties]] = None
    lux_constraint: Optional[float] = None
    room_lux_constraint: Optional[float] = None
    conditions: Optional[List[str]] = None
    keep_on_conditions: Optional[List[str]] = None
    HASS_namespace: str = 'default'
    MQTT_namespace: Optional[str] = None
    night_motion: bool = False
    dim_while_motion: bool = False
    take_manual_control: bool = False
    verify_if_executed: bool = False
    random_turn_on_delay: int = 0
    adaptive_switch: Optional[str] = None
    adaptive_sleep_mode: Optional[str] = None
    settle_time: int = 15
    hold_off_by_hand: bool = False        # from the room (bedroom), not an option of the light
    circadian: Optional[tuple] = None     # ('circadian' block of the room, 'circadian' of the light)
    # ToggleLights only
    toggle: Optional[int] = None
    num_dim_steps: int = 3
    toggle_speed: float = 1
    prewait_toggle: float = 0