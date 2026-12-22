from __future__ import annotations

from dataclasses import replace
from datetime import timedelta, datetime, time as dt_time
import json
import bisect
import math
import copy
import zlib

from typing import List, Tuple, Optional, Set

from translations_lightmodes import translations
from lightwand_config import LightMode, Automation, LightProperties, LightConfig
from lightwand_target import Conditions, Curve, DimPlan, Target
from lightwand_utils import cancel_timer_handler
import lightwand_curve

from ast_evaluator import safe_eval_logged

_CONDITION_MARKERS = ('any', 'all')

def _split_condition_marker(conditions, default_any: bool) -> Tuple[bool, list]:
    """ Return (match_any, conditions) with an optional leading 'any'/'all' marker removed. """

    if conditions is None:
        return default_any, []
    if isinstance(conditions, str):
        conditions = [conditions]
    items = list(conditions)
    if items and isinstance(items[0], str) and items[0].strip().lower() in _CONDITION_MARKERS:
        return items.pop(0).strip().lower() == 'any', items
    return default_any, items

# Attribute groups for lights that take one attribute per command (IKEA). Keys not listed here
# (state, effect, ON, ...) are sent with the first step.
_BRIGHTNESS_KEYS = frozenset((
    'brightness', 'brightness_pct', 'brightness_step', 'brightness_step_pct', 'value',
))
_COLOUR_KEYS = frozenset((
    'color_temp', 'color_temp_kelvin', 'kelvin', 'xy_color', 'hs_color', 'rgb_color',
    'rgbw_color', 'rgbww_color', 'color_name', 'color', 'white',
))

def _split_light_data(light_data: dict) -> List[dict]:
    """ Splits light_data into one dict per attribute group (brightness, colour), in the order the
    groups first appear in light_data. 'transition' is added to every step, other keys ride with
    the first step. Data with at most one group is returned as one step, unchanged. """

    groups: List[Tuple[str, dict]] = []
    extra: dict = {}
    for key, value in light_data.items():
        if key == 'transition':
            continue
        if key in _BRIGHTNESS_KEYS:
            group = 'brightness'
        elif key in _COLOUR_KEYS:
            group = 'colour'
        else:
            extra[key] = value
            continue
        for name, data in groups:
            if name == group:
                data[key] = value
                break
        else:
            groups.append((group, {key: value}))

    if len(groups) <= 1:
        return [light_data]

    steps: List[dict] = []
    for i, (_, data) in enumerate(groups):
        step = dict(extra) if i == 0 else {}
        step.update(data)
        if 'transition' in light_data:
            step['transition'] = light_data['transition']
        steps.append(step)
    return steps

# ---- States 'set_once' and 'remember'
_ONCE_STATES = ('set_once', 'remember')
# Keys of a reported light state that 'remember' stores. Colour keys replace each other and the effect.
_REMEMBER_COLOUR_KEYS = frozenset((
    'color', 'color_temp', 'gradient', 'gradient_scene',                        # Zigbee2MQTT
    'xy_color', 'hs_color', 'rgb_color', 'rgbw_color', 'rgbww_color', 'color_temp_kelvin',  # Home Assistant
))
# Effect values that mean 'no effect running'
_NO_EFFECT = (None, '', 'none', 'None', 'off', 'stop_effect', 'finish_effect', 'stop_hue_effect')

# 'remember' and the look lock on a light that shows a gradient (Hue gradient strips through Zigbee2MQTT)
# How far the reported 'color' may be from the first colour of the reported gradient when that gradient is what
# the light shows, CIE x and y each. The two are encoded differently, which gives about 0.01 in y.
_GRADIENT_SHOWN_TOLERANCE = 0.02
# Shortest time after a command with a look in which what the light reports is that command's own result.
# A strip reports up to about 11 seconds after it is turned on.
_OWN_LOOK_SECONDS = 15

def _gradient_shown(payload: dict) -> Optional[bool]:
    """ True when a Zigbee2MQTT light shows the gradient in its state payload. False when that gradient is an
    old one: Zigbee2MQTT keeps it after the light got a colour, a colour temperature or an effect. While the
    light shows a gradient its 'color' is the first colour of it. None: the payload does not tell. """

    colours, color = payload.get('gradient_xy'), payload.get('color')
    if not payload.get('gradient') or not isinstance(colours, list) or not colours:
        return None
    if payload.get('color_mode') == 'color_temp':
        return False
    try:
        return _numbers_close(
            (color['x'], color['y']), (colours[0]['x'], colours[0]['y']), _GRADIENT_SHOWN_TOLERANCE
        )
    except (TypeError, ValueError, KeyError):
        return None

def _same_gradient(a, b) -> bool:
    """ True when two lists of hex colours are the same gradient in the same order. The light rounds the
    colours it is sent. """

    try:
        return len(a) == len(b) and all(
            _numbers_close(
                [int(x[i:i + 2], 16) for i in (1, 3, 5)], [int(y[i:i + 2], 16) for i in (1, 3, 5)],
                _LOOK_TOLERANCE['rgb']
            )
            for x, y in zip(a, b)
        )
    except (TypeError, ValueError):
        return a == b

def _remember_from_mqtt(payload: dict) -> dict:
    """ The settable look of a Zigbee2MQTT light from its state payload: brightness, effect, gradient and
    the colour of its colour mode. Link quality, update info and the like are left out. A gradient that is
    shown is the whole colour part ('color' only repeats its first colour), an old one is left out. """

    shown = _gradient_shown(payload)
    if shown is not None:
        left_out = _REMEMBER_COLOUR_KEYS - {'gradient'} if shown else ('gradient', 'gradient_scene')
        payload = {key: value for key, value in payload.items() if key not in left_out}

    look: dict = {}
    for key in ('brightness', 'effect', 'gradient', 'gradient_scene'):
        if payload.get(key) is not None:
            look[key] = payload[key]
    color_mode = payload.get('color_mode')
    if payload.get('color_temp') is not None and color_mode in (None, 'color_temp'):
        look['color_temp'] = payload['color_temp']
    color = payload.get('color')
    if isinstance(color, dict) and color_mode != 'color_temp':
        if 'x' in color and 'y' in color:
            look['color'] = {'x': color['x'], 'y': color['y']}
        elif 'hue' in color and 'saturation' in color:
            look['color'] = {'hue': color['hue'], 'saturation': color['saturation']}
    return look

def _remember_from_hass(attributes: dict) -> dict:
    """ The settable look of a Home Assistant light from its attributes, as light.turn_on keys:
    brightness, effect and the colour of its colour mode. """

    look: dict = {}
    if attributes.get('brightness') is not None:
        look['brightness'] = attributes['brightness']
    if attributes.get('effect') is not None:
        look['effect'] = attributes['effect']
    color_key = {
        'color_temp': 'color_temp_kelvin',
        'xy': 'xy_color',
        'hs': 'hs_color',
        'rgb': 'rgb_color',
        'rgbw': 'rgbw_color',
        'rgbww': 'rgbww_color',
    }.get(attributes.get('color_mode'))
    if color_key is not None and attributes.get(color_key) is not None:
        value = attributes[color_key]
        look[color_key] = list(value) if isinstance(value, (list, tuple)) else value
    return look

def _remember_merge(stored: dict, previous: dict, new: dict) -> Tuple[dict, Set[str]]:
    """ Applies what changed between two reported looks (*previous* -> *new*) to *stored*.
    Returns (new stored data, changed keys). """

    changed: Set[str] = {k for k in set(previous) | set(new) if previous.get(k) != new.get(k)}
    return _look_apply(stored, new, changed), changed

def _look_apply(stored: dict, new: dict, changed: Set[str]) -> dict:
    """ Applies the *changed* keys of a reported look (*new*) to *stored* light_data.
    Brightness is stored on its own. A new effect replaces the colour keys; a colour / gradient change with
    the same effect replaces the colour keys and drops the effect. """

    result = copy.deepcopy(stored)
    if 'brightness' in changed and 'brightness' in new:
        result['brightness'] = new['brightness']
    colour_changed = changed & _REMEMBER_COLOUR_KEYS
    if 'effect' in changed and new.get('effect') not in _NO_EFFECT:
        result['effect'] = new['effect']
        for key in _REMEMBER_COLOUR_KEYS:
            result.pop(key, None)
    elif 'effect' in changed or colour_changed:
        result.pop('effect', None)
        if colour_changed:
            for key in _REMEMBER_COLOUR_KEYS:
                result.pop(key, None)
            # Always in the same order, the gradient last: the light shows the last colour it is sent
            for key in sorted(colour_changed, key = lambda k: (k == 'gradient', k)):
                if key in new:
                    result[key] = copy.deepcopy(new[key])
    return result

# ---- Manual control (take_manual_control)
# A reported brightness more than this from the commanded one, after the light had followed the command,
# was set by hand.
_MANUAL_BRIGHTNESS_THRESHOLD = 10
# How far a reported colour may be from the previous settled value, or from the value Lightwand sent, and
# still be the same colour. Lamps report rounded values and show the nearest colour they can; a colour
# picked by hand is far outside these.
_LOOK_TOLERANCE = {
    'xy': 0.01,         # CIE x and y, each. Zigbee stores them in 1/65535 steps, integrations round to 3-4
                        # decimals (about 0.001); neighbouring colours of a colour wheel are 0.02 or more apart
    'mired': 5,         # colour temperature. Kelvin is compared as mireds (1 000 000 / K), the unit the lamps
                        # use: 5 mired is 36 K at 2700 K and 210 K at 6500 K. Covers the kelvin <-> mired
                        # rounding (under 1 mired) and lamps that step by a few mireds
    'hue': 5,           # hue in degrees, around the circle. Zigbee hue has 1.4 degree steps
    'saturation': 5,    # saturation in percent. Zigbee saturation has 0.4 percent steps
    'rgb': 10,          # each of r, g, b (and w) from 0 to 255. Integrations calculate rgb from xy / hs,
                        # which rounds more than the lamp's own values
}

def _numbers_close(a, b, tolerance: float) -> bool:
    return len(a) == len(b) and all(abs(float(x) - float(y)) <= tolerance for x, y in zip(a, b))

def _hue_saturation_close(hue_a, sat_a, hue_b, sat_b) -> bool:
    hue = abs(float(hue_a) - float(hue_b)) % 360
    return (
        min(hue, 360 - hue) <= _LOOK_TOLERANCE['hue']
        and abs(float(sat_a) - float(sat_b)) <= _LOOK_TOLERANCE['saturation']
    )

def _look_value_equal(key: str, a, b) -> bool:
    """ True when two values of a look key (reported or sent) are the same effect / colour within
    _LOOK_TOLERANCE. Values that can not be compared as numbers are compared as they are. """

    if key == 'effect':
        return (None if a in _NO_EFFECT else a) == (None if b in _NO_EFFECT else b)
    if a is None or b is None:
        return a is None and b is None
    try:
        if key in ('color_temp_kelvin', 'kelvin'):
            return abs(1000000 / float(a) - 1000000 / float(b)) <= _LOOK_TOLERANCE['mired']
        if key == 'color_temp':
            return abs(float(a) - float(b)) <= _LOOK_TOLERANCE['mired']
        if key == 'xy_color':
            return _numbers_close(a, b, _LOOK_TOLERANCE['xy'])
        if key == 'hs_color':
            return len(a) == len(b) == 2 and _hue_saturation_close(a[0], a[1], b[0], b[1])
        if key in ('rgb_color', 'rgbw_color', 'rgbww_color'):
            return _numbers_close(a, b, _LOOK_TOLERANCE['rgb'])
        if key == 'gradient':
            return _same_gradient(a, b)
        if key == 'color' and isinstance(a, dict) and isinstance(b, dict):
            if all(k in a and k in b for k in ('x', 'y')):
                return _numbers_close((a['x'], a['y']), (b['x'], b['y']), _LOOK_TOLERANCE['xy'])
            if all(k in a and k in b for k in ('hue', 'saturation')):
                return _hue_saturation_close(a['hue'], a['saturation'], b['hue'], b['saturation'])
            if all(k in a and k in b for k in ('r', 'g', 'b')):
                return _numbers_close((a['r'], a['g'], a['b']), (b['r'], b['g'], b['b']), _LOOK_TOLERANCE['rgb'])
    except (TypeError, ValueError, ZeroDivisionError):
        pass
    return a == b

def _command_shows(own: dict, shown: dict) -> Set[str]:
    """ Which parts of its look ('colour', 'effect') a light shows as Lightwand's last command asked for.
    *own*: the light_data that was sent. *shown*: everything the light reported (the attributes of a
    Home Assistant light, the payload of a Zigbee2MQTT light), so a colour is found in the form it was
    sent in, whatever colour mode the light reports. """

    explained: Set[str] = set()
    if 'effect' in own and _look_value_equal('effect', own['effect'], shown.get('effect')):
        explained.add('effect')
    color_mode = shown.get('color_mode')
    for key, value in own.items():
        if key not in _COLOUR_KEYS:
            continue
        reported = shown.get(key)
        # Zigbee2MQTT keeps the value of the colour mode the light has left in its payload
        if key == 'color_temp' and color_mode not in (None, 'color_temp'):
            continue
        if key == 'color' and color_mode == 'color_temp':
            continue
        if key == 'kelvin':
            key, reported = 'color_temp_kelvin', shown.get('color_temp_kelvin')
        elif key == 'color_temp' and reported is None and shown.get('color_temp_kelvin') is not None:
            # Mireds sent to a Home Assistant light that reports kelvin
            try:
                key, value, reported = 'color_temp_kelvin', 1000000 / float(value), shown['color_temp_kelvin']
            except (TypeError, ValueError, ZeroDivisionError):
                continue
        if reported is not None and _look_value_equal(key, value, reported):
            explained.add('colour')
            break
    return explained

def _is_zwave_topic(topic: str) -> bool:
    """ Z-Wave style MQTT topics. Everything else is treated as Zigbee2MQTT style. """

    return 'switch_multilevel' in topic or 'switch_binary' in topic

def _look_between(key: str, value, a, b) -> bool:
    """ True when the *value* a light reports for a colour key lies between *a* and *b*, within
    _LOOK_TOLERANCE: where the light is while it fades from the one to the other, or where it stopped
    short of the other. Kelvin is compared as mireds. """

    try:
        if key in ('color_temp_kelvin', 'kelvin'):
            parts = [(1000000 / float(value), 1000000 / float(a), 1000000 / float(b), _LOOK_TOLERANCE['mired'])]
        elif key == 'color_temp':
            parts = [(float(value), float(a), float(b), _LOOK_TOLERANCE['mired'])]
        elif key == 'xy_color':
            parts = [(float(v), float(x), float(y), _LOOK_TOLERANCE['xy']) for v, x, y in zip(value, a, b)]
        elif key == 'hs_color':
            parts = [(float(v), float(x), float(y), tolerance) for v, x, y, tolerance
                     in zip(value, a, b, (_LOOK_TOLERANCE['hue'], _LOOK_TOLERANCE['saturation']))]
        elif key in ('rgb_color', 'rgbw_color', 'rgbww_color'):
            parts = [(float(v), float(x), float(y), _LOOK_TOLERANCE['rgb']) for v, x, y in zip(value, a, b)]
        elif key == 'color' and all(isinstance(c, dict) for c in (value, a, b)):
            for names, tolerance in ((('x', 'y'), 'xy'), (('hue', 'saturation'), None), (('r', 'g', 'b'), 'rgb')):
                if all(name in c for name in names for c in (value, a, b)):
                    parts = [(float(value[name]), float(a[name]), float(b[name]),
                              _LOOK_TOLERANCE[tolerance or name]) for name in names]
                    break
            else:
                return False
        else:
            return False
    except (TypeError, ValueError, ZeroDivisionError):
        return False
    return bool(parts) and all(min(x, y) - tolerance <= v <= max(x, y) + tolerance for v, x, y, tolerance in parts)

# ---- Circadian curve (state 'circadian')
# After a tick sent a colour temperature: how far the xy a light reports may be from the blackbody curve
# between the colour temperature before the tick and the one it sent. A light without white LEDs shows a
# colour temperature as a colour; where exactly is up to the lamp and the integration.
_CURVE_BLACKBODY_TOLERANCE = 0.03
# Colour wheel: largest step round the wheel of one refresh, in Oklab hue degrees. A short morning gets its
# refresh earlier, but not more often than every _CURVE_HUE_MIN_WAIT seconds.
_CURVE_HUE_STEP = 3
_CURVE_HUE_MIN_WAIT = 10
# Colour wheel: degrees per refresh while the colour moves at 'color_speed' (border zone, offsets)
_CURVE_MEET_STEP = 5
# Capability gate. What 'supported_color_modes' of a Home Assistant light must hold before the curve sends
# it a colour temperature (Home Assistant turns one into a colour for a light without white LEDs) or the
# colour of a glide.
_HA_COLOUR_MODES = frozenset(('hs', 'xy', 'rgb', 'rgbw', 'rgbww'))
_HA_COLOUR_TEMP_MODES = _HA_COLOUR_MODES | {'color_temp'}
# A mode or motionlights with one of these states has no look of its own: what it does not write comes
# from the curve when the entry it builds on is 'circadian' (as 'offset' builds on that entry).
_CURVE_INHERIT_STATES = ('none', 'lux_controlled')

def _glide_direction(automation) -> Optional[str]:
    """ 'forward' / 'reverse' of an entry's 'direction' key (for 'glide: hue'), None when it has none or
    another value. """

    direction = getattr(automation, 'direction', None)
    if isinstance(direction, str) and direction.strip().lower() in ('forward', 'reverse'):
        return direction.strip().lower()
    return None

def _same_look(a: dict, b: dict) -> bool:
    """ True when two light_data give the same look: 'transition' is not part of the look. """

    return {k: v for k, v in a.items() if k != 'transition'} == {k: v for k, v in b.items() if k != 'transition'}

class Light:
    """ Parent class for lights. """

    # The on / off state comes from a listener with a duration: it has been stable for settle_time
    _on_off_is_settled: bool = True
    # Circadian curve: the colour temperature is sent in kelvin (Home Assistant keys)
    _curve_mired: bool = False

    def __init__(self, api, config: LightConfig, weather):

        self.ADapi = api
        self._config = config
        self.HASS_namespace = config.HASS_namespace
        try:
            self.settle_time:int = max(0, int(config.settle_time))
        except (TypeError, ValueError):
            self.settle_time:int = 15

        self.lights = config.lights
        self.light_modes = config.light_modes or []
        self.light_modes_by_name: dict[str, LightMode] = {
            lm.mode: lm for lm in self.light_modes
        }

        self.automations = config.automations or None
        self.motionlight = config.motionlight or None
        self.lux_constraint = config.lux_constraint
        self.room_lux_constraint = config.room_lux_constraint
        self.conditions = config.conditions
        self.keep_on_conditions = config.keep_on_conditions
        self.night_motion = config.night_motion
        self.dim_while_motion = config.dim_while_motion
        self.take_manual_control = config.take_manual_control
        self.verify_if_executed = config.verify_if_executed
        self.random_turn_on_delay = config.random_turn_on_delay
        self.adaptive_switch = config.adaptive_switch
        self.adaptive_sleep_mode = config.adaptive_sleep_mode
        self.weather = weather

        self.has_adaptive_state:bool = False
        self.lightmode:str = 'none'
        self.dimHandler = None
        self._dim_brightness_only: bool = False     # during a dim step while an effect runs
        self.dimmable_light:bool = False
        self.motion:bool = False
        self.is_on:bool = None
        self.is_turned_on_by_automation:bool = None
        self.automation_set:bool = False
        self.manual_override = False
        # ----- Manual control. manual_override is the public flag, the rest is kept here.
        self._hold_off_by_hand: bool = bool(getattr(config, 'hold_off_by_hand', False))  # bedroom: off by hand stays off
        self._lock_kind: Optional[str] = None       # 'full': nothing is sent. 'look': the look is kept, motion still
                                                    # turns the light on and off. None with the flag set: full
        self._manual_look: Optional[dict] = None    # look lock: what motion sends when it turns the light on
        self._requested_mode: Optional[str] = None  # last mode the room asked for (not a media player / presence mode)
        self._overlay_request: bool = False         # the request is a media player / presence mode
        self._media_turned_off: bool = False        # the room's media check turned the light off (lux / conditions)
        self._cmd_serial: int = 0                   # counts own on / off commands: a change by hand only counts
                                                    # when no command came after it
        self._onoff_candidate: Optional[dict] = None    # on / off by hand that waits for settle_time (MQTT)
        self._look_candidate: Optional[dict] = None     # brightness by hand that waits for settle_time
        self._zwave_value: bool = False             # Z-Wave style MQTT light: its reported value is not compared
        self._report_serial: int = -1               # _cmd_serial when the brightness check was last (re)started (MQTT)
        self.check_brightness_value_handler = None
        self.brightness:int = 0
        self.transition_time:int = 0
        self.current_light_data:dict = {}
        self.check_if_on_executed_handler = None
        self.on_commands_sent:int = 0               # counts on-commands that went out
        self.verify_retries:int = 0                 # forced resends since the last new command (verify_if_executed)
        self.pending_command_handlers: list = []    # random_turn_on_delay / toggle timers not yet fired
        self.list_timer_handlers: list = []         # timers for the times of the active automation list
        self.active_timer_key = None
        self.adjust_active:bool = False             # last evaluated state was 'adjust'
        self.adjust_args: Optional[tuple] = None
        self._adjust_on_handled: bool = False       # Home Assistant: the level for this turn on by hand is sent
        self._warned_once: Set[str] = set()
        self._parsed_times: dict = {}               # memo of _parse_time_cached
        self._sun_texts: dict = {}                  # today's clock time of a sun relative time -> its text in the YAML

        # ----- States 'set_once' / 'remember': the full light_data is sent once per day, later turn ons only
        # turn the light on so it keeps what was changed. 'remember' sends what it stored from the light.
        self._once_enabled: bool = True             # False for lights that cannot use them (ToggleLights)
        self._once_states: dict = {}                # key of a 'set_once' / 'remember' entry -> its state
        self._once_marker: Optional[dict] = None    # last full send: {'key', 'time', 'data'}
        self._remembered: dict = {}                 # key of a 'remember' entry -> light_data stored from the light
        self._remember_last_look: Optional[dict] = None  # last settled look the light reported while on
        self._remember_pending: Optional[dict] = None    # newest look waiting for settle_time: {'look', 'key'}
        self._remember_timer = None
        self._remember_base: Optional[dict] = None  # the look changes by hand are measured from: {'key', 'look'}.
                                                    # Only a look that settled under that 'remember' entry
        self._own_look_until: Optional[datetime] = None # a look first reported until then is what Lightwand sent
        self._own_look_reached: Optional[datetime] = None   # the transition of that command is over
        self._gradient_reversed: bool = True        # Zigbee2MQTT sets a gradient in the opposite order of its report
        self._gradient_reported: Optional[list] = None  # the last gradient in a report, also an old one
        self._gradient_check: Optional[dict] = None # a replayed gradient whose order is not checked yet
        self._gradient_doubt: bool = False          # the last replay came back in the sent order, without proof
        self._tag_once_entries(config)
        self._has_remember: bool = 'remember' in self._once_states.values()
        # take_manual_control: a colour / effect set by hand is found in the settled looks, as 'remember' does
        self._watch_by_hand: bool = bool(self.take_manual_control) and not getattr(config, 'toggle', None)
        self._look_serial: int = -1                 # _cmd_serial when the last look settled
        self._al_controls: bool = False             # Adaptive Lighting has the light (state 'adaptive')
        self._al_settings: Optional[dict] = None    # the settings it was last given with that state
        self._before_motion: Optional[Tuple[bool, Optional[dict]]] = None   # while motion steers the light: had
                                                    # Adaptive Lighting the light before it, and with what settings

        # ----- Circadian curve (state 'circadian'). Filled in by _curve_setup for a light with that state;
        # a light without it never gets past '_curve is None'.
        self._curve: Optional[lightwand_curve.Settings] = None  # the settings. None: the light never uses the curve
        self._curve_day: Optional[lightwand_curve.Day] = None   # today's wind-down start and sun times
        self._curve_anchor: Optional[datetime] = None           # start of the day: the rise starts here
        self._curve_recipe: Optional[Curve] = None              # recipe of the last command, when it came from the curve
        self._curve_tick_handler = None
        self._curve_extra_handler = None                        # an early tick on a steep part of the curve
        self._curve_only: Optional[str] = None                  # during a tick: the one attribute group that changed
        self._curve_colour_modes: Optional[frozenset] = None    # Home Assistant: supported_color_modes. None: not known
        self._curve_reported: Set[str] = set()                  # Zigbee2MQTT: 'color_temp' / 'color' the light can show, from the
                                                                # device list of Zigbee2MQTT, else from what it has reported
        self._curve_listed: bool = False                        # Zigbee2MQTT: the device list answers for this light
        self._curve_catch_up_waits: bool = False                # ... and changed before the light confirmed its last command
        self._curve_last_tick: Optional[dict] = None            # the last tick that was sent: until when its transition
                                                                # runs, the colour before it and the colour it sent
        self._curve_wheel_until: Optional[float] = None         # colour wheel: when the morning ends today

        if self.lights[0].startswith('light.'):
            self.dimmable_light = True
            self.ADapi.listen_state(self.BrightnessUpdated, self.lights[0],
                attribute = 'brightness',
                namespace = self.HASS_namespace
            )
            try:
                self.brightness = int(self.ADapi.get_state(self.lights[0],
                    attribute = 'brightness',
                    namespace = self.HASS_namespace)
                )
            except TypeError:
                self.brightness = 0

        if self.lights[0].startswith('light.') or self.lights[0].startswith('switch.'):
            # duration is a settle time: the state is only trusted once it is stable.
            self.ADapi.listen_state(self.update_isOn_lights, self.lights[0],
                duration = self.settle_time,
                namespace = self.HASS_namespace
            )
            self.is_on = self.ADapi.get_state(self.lights[0], namespace = self.HASS_namespace) == 'on'
            if self._has_adjust_state():
                # State 'adjust': a turn on by hand gets the level at once, not after settle_time
                self.ADapi.listen_state(self._adjust_on_now, self.lights[0],
                    namespace = self.HASS_namespace
                )
        self.is_turned_on_by_automation = self.is_on

        if self.lights[0].startswith('light.') and (self._has_remember or self._watch_by_hand):
            # Own listener, one for both uses: the brightness listener above keeps its behaviour for every light.
            self.ADapi.listen_state(self._remember_state_changed, self.lights[0],
                attribute = 'all',
                namespace = self.HASS_namespace
            )

        # ----- Lists with a user defined 'turn_off' at midnight get a timer at 00:00:00.
        # Decided before fallback / dummy midnight entries are added.
        self.midnight_turn_off_keys: Set = set()
        if self._has_midnight_turn_off(self.automations):
            self.midnight_turn_off_keys.add('normal')
        if isinstance(self.motionlight, List) and self._has_midnight_turn_off(self.motionlight):
            self.midnight_turn_off_keys.add('motion')
        for mode in self.light_modes:
            if self._has_midnight_turn_off(mode.automations):
                self.midnight_turn_off_keys.add(('mode', mode.mode, 'automations'))
            if isinstance(mode.motionlights, List) and self._has_midnight_turn_off(mode.motionlights):
                self.midnight_turn_off_keys.add(('mode', mode.mode, 'motionlights'))

        # ----- Helpers to check if conditions to turn on/off light has changed
        self.wereMotion:bool = False
        self.current_OnCondition:bool = None
        self.current_keep_on_Condition:bool = None
        self.current_LuxCondition:bool = None

        # ----- Main automations ------------------------------------------------
        if self.automations:
            self.automations_original: List[Automation] = []
            self.automations_original = copy.deepcopy(self.automations)
            self.checkTimesinAutomations(self.automations)

            for automation in self.automations:
                if automation.state == 'adaptive':
                    self.has_adaptive_state = True

        # ----- Motion triggered automations ------------------------------------
        if self.motionlight:
            if isinstance(self.motionlight, List):
                self.motions_original: List[Automation] = []
                self.motions_original = copy.deepcopy(self.motionlight)
                self.checkTimesinAutomations(self.motionlight)

                for automation in self.motionlight:
                    if automation.state == 'adaptive':
                        self.has_adaptive_state = True

            elif isinstance(self.motionlight, LightProperties):
                if self.motionlight.state == 'adaptive':
                    self.has_adaptive_state = True

        # ----- Create default fallback automations------------------------------
        # Keys of lists that are only the inserted 'turn_off' of a motion only light / mode.
        # Without motion such a light follows the state of its motionlights for 'manual'.
        self.fallback_off_keys: Set = set()
        if self.motionlight and not self.automations:
            self.automations = [Automation(time='00:00:00', state='turn_off')]
            self.automations_original = copy.deepcopy(self.automations)
            self.fallback_off_keys.add('normal')
        elif not self.automations:
            self.automations = [Automation(time='00:00:00', state='none')]
            self.automations_original = copy.deepcopy(self.automations)

        # ----- Light mode automations ------------------------------------------
        for mode in self.light_modes:
            if mode.automations:
                for a in mode.automations:
                    if a.state == 'adaptive':
                        self.has_adaptive_state = True
                self.checkTimesinAutomations(mode.automations)

            elif mode.light_properties:
                if mode.light_properties.state == 'adaptive':
                    self.has_adaptive_state = True

            if mode.motionlights:
                if isinstance(mode.motionlights, List):
                    self.checkTimesinAutomations(mode.motionlights)

                    for automation in mode.motionlights:
                        if automation.state == 'adaptive':
                            self.has_adaptive_state = True

                elif isinstance(mode.motionlights, LightProperties):
                    if mode.motionlights.state == 'adaptive':
                        self.has_adaptive_state = True
                if self.motionlight is None:
                    self.motionlight = True
            if mode.motionlights and not mode.automations:
                mode.automations = [Automation(time='00:00:00', state='turn_off')]
                mode.original_automations = copy.deepcopy(mode.automations)
                self.fallback_off_keys.add(('mode', mode.mode))

        self.ADapi.run_daily(self.rundaily_Automation_Adjustments, '00:01:00')

        if not self.has_adaptive_state:
            self.adaptive_switch = None
            self.adaptive_sleep_mode = None     # the light decides nothing by it. The room switches it

        curve_entries = self._curve_entries()
        # 'state: adjust' without a brightness in a room or light with a 'circadian' block: the level comes
        # from the curve
        self._curve_adjust: bool = self._curve_adjust_wanted(config)
        if curve_entries or self._curve_adjust:
            self._curve_setup(config, curve_entries)

        self._schedule_active_list()

        """ End initial setup for lights """

    def _has_midnight_turn_off(self, automations) -> bool:
        """ True if a user defined list has a 'turn_off' at 00:00:00. """

        if not automations:
            return False
        midnight = self.ADapi.parse_time('00:00:00')
        for automation in automations:
            try:
                if (
                    automation.state == 'turn_off'
                    and not automation.orLater
                    and self.ADapi.parse_time(automation.time) == midnight
                ):
                    return True
            except Exception:
                continue
        return False

    def _tag_once_entries(self, config: LightConfig) -> None:
        """ Gives every 'set_once' / 'remember' entry a key that stays the same from day to day (the lists are
        rebuilt from copies every night): list name + time as written in the YAML. A 'set_once' / 'remember'
        without a time is a static setting and is treated as 'turn_on'. """

        def tag(entries, list_name: str) -> None:
            if not isinstance(entries, List):
                return
            seen: dict = {}
            for automation in entries:
                if not isinstance(automation, Automation) or automation.state not in _ONCE_STATES:
                    continue
                key = f"{list_name}|{automation.time}"
                seen[key] = seen.get(key, 0) + 1
                if seen[key] > 1:
                    key = f"{key}#{seen[key]}"
                automation._once_key = key
                self._once_states[key] = automation.state

        def warn_static(light_properties, where: str) -> None:
            if isinstance(light_properties, LightProperties) and light_properties.state in _ONCE_STATES:
                self._warn_once(f"once_static_{where}",
                    f"State '{light_properties.state}' for {self.lights[0]} in {where} has no time. "
                    "It is a static setting and is treated as 'turn_on'."
                )

        tag(self.automations, 'automations')
        tag(self.motionlight, 'motionlights')
        warn_static(self.motionlight, 'motionlights')
        for mode in self.light_modes:
            for entries in (mode.automations, mode.original_automations):
                tag(entries, f"{mode.mode}/automations")
            for entries in (mode.motionlights, mode.original_motionlights):
                tag(entries, f"{mode.mode}/motionlights")
            warn_static(mode.light_properties, f"mode {mode.mode}")
            warn_static(mode.motionlights, f"mode {mode.mode} motionlights")

    def _once_entry_key(self, automations, target_num, current_state) -> Optional[str]:
        """ Key of the 'set_once' / 'remember' entry that decides now, None when the state does not come
        from such an entry in *automations*. """

        if not self._once_enabled or current_state not in _ONCE_STATES or automations is None or target_num is None:
            return None
        entry = automations[target_num]
        if entry.state != current_state:
            return None
        return getattr(entry, '_once_key', None)

    def _once_full_needed(self, key: str, entry: Automation) -> bool:
        """ True when the entry has not sent its full light_data since it started today, or when another
        entry or mode has sent light_data since. """

        marker = self._once_marker
        if marker is None or marker.get('key') != key:
            return True
        try:
            started = self.ADapi.parse_datetime(entry.time, today = True)
            return marker['time'] < started
        except Exception:
            return True

    def _once_note_command(self, target: Target) -> None:
        """ Keeps the marker of the last full send of a 'set_once' / 'remember' entry: set by that send,
        cleared by any other command that changes the light's look. """

        if target.once_key is not None:
            if target.once_full:
                self._once_marker = {
                    'key': target.once_key,
                    'time': self.ADapi.datetime(),
                    'data': copy.deepcopy(target.light_data or {}),
                }
        elif target.action in ('max', 'adaptive') or (target.action == 'on' and target.light_data):
            self._once_marker = None

    def _active_remember_key(self) -> Optional[str]:
        """ Key of the 'remember' entry that steers the light now, None when it is something else. """

        if (
            self.lightmode in (translations.off, translations.custom, translations.away,
                               translations.fire, translations.wash)
            or self.lightmode.startswith(translations.night)
        ):
            return None
        for _, automations in self._active_automation_lists():
            if not automations:
                continue
            try:
                entry = automations[self.find_time(automations = automations)]
            except (TypeError, ValueError, IndexError):
                continue
            if entry.state == 'remember':
                key = getattr(entry, '_once_key', None)
                if key is not None and self.lightmode in self.light_modes_by_name and not key.startswith(f"{self.lightmode}/"):
                    # A mode of this light steers it (e.g. a party light), not the remember entry
                    return None
                return key
        return None

    def _remember_look(self, look: dict, shown: Optional[dict] = None) -> None:
        """ A look the light reported while on. It is only used once the light has reported nothing new for
        settle_time: a light that fades in reports a value from the middle of the fade first.
        *shown*: everything the light reported with it (attributes / payload). """

        if not self._once_enabled or not look:
            return
        if (
            self._remember_pending is not None and self._remember_pending['look'] == look
            and self._remember_timer is not None and self.ADapi.timer_running(self._remember_timer)
        ):
            # Same look again (Zigbee2MQTT also reports link quality and the like): keeps the running wait
            return
        cancel_timer_handler(ADapi = self.ADapi, handler = self._remember_timer)
        now = self.ADapi.datetime()
        waiting = self._remember_pending
        if waiting is not None and self._is_own_look(waiting) and now > self._own_look_until:
            # Changed by hand before Lightwand's own look had settled: the change is measured from the own look
            self._own_look_settled(waiting['key'], waiting['look'])
        if shown and shown.get('gradient'):
            self._gradient_reported = shown['gradient']
        self._remember_pending = {
            'look': copy.deepcopy(look),
            'key': self._active_remember_key() if self._has_remember else None,
            'shown': shown,
            'at': now,
        }
        if self.settle_time <= 0:
            self._remember_timer = None
            self._remember_settled()
            return
        self._remember_timer = self.ADapi.run_in(self._remember_settled, self.settle_time)

    def _remember_drop_pending(self) -> None:
        """ The light went off (or unavailable) before its look settled: that look is not used. """

        cancel_timer_handler(ADapi = self.ADapi, handler = self._remember_timer)
        self._remember_timer = None
        pending, self._remember_pending = self._remember_pending, None
        if pending is not None and not self._is_own_look(pending):
            self._remember_custom_look(pending['look'], self._remember_last_look)

    def _remember_own_command(self, light_data: dict) -> None:
        """ A command goes out to the light. When it has a look (it is not a plain ON), what the light reports
        for a while after it is the result of the command, not a change by hand. """

        if not self._has_remember and not self._watch_by_hand:
            return
        if not any(key not in ('state', 'ON', 'transition') for key in light_data):
            return
        try:
            transition = max(0.0, float(light_data.get('transition', 0) or 0))
        except (TypeError, ValueError):
            transition = 0.0
        self._own_look_reached = self.ADapi.datetime() + timedelta(seconds = transition)
        self._own_look_until = self._own_look_reached + timedelta(seconds = max(self.settle_time, _OWN_LOOK_SECONDS))

    def _is_own_look(self, pending: dict) -> bool:
        """ True when the look was first reported while the light was following a command from Lightwand. """

        return self._own_look_until is not None and pending['at'] <= self._own_look_until

    def _own_look_settled(self, key: Optional[str], look: dict) -> None:
        """ The light shows what a command from Lightwand gave it. Nothing to store: it is the starting point for
        the 'remember' entry with *key*, and what the light reports from now on is a change. """

        if self.ADapi.datetime() >= self._own_look_reached:
            self._own_look_until = None
        # ... else a transition is still running: Zigbee2MQTT reports the end of it at once, the light later
        self._remember_base = {'key': key, 'look': copy.deepcopy(look)} if key is not None else None
        self._gradient_order_check(look)

    def _remember_forget_full_send(self) -> None:
        """ The light no longer shows what a 'remember' entry sent: its next turn on sends the stored look. """

        if self._once_marker is not None and self._once_states.get(self._once_marker.get('key')) == 'remember':
            self._once_marker = None

    def _remember_custom_look(self, look: dict, previous: Optional[dict]) -> None:
        """ Mode custom: the light was changed while Lightwand leaves it alone. The change is not stored; the
        'remember' entry sends its stored look when it steers the light again. """

        if self.lightmode == translations.custom and previous is not None and look != previous:
            self._remember_forget_full_send()

    def _note_replay(self, target: Target) -> None:
        """ Before an on-command: a gradient that was learned from the light is checked when it comes back. """

        gradient = target.light_data.get('gradient') if target.look_replay and target.light_data else None
        self._gradient_check = {
            'stored': self._look_to_send({'gradient': gradient})['gradient'],
            'before': self._gradient_reported,
        } if isinstance(gradient, list) else None

    def _look_to_send(self, look: dict) -> dict:
        """ light_data that makes the light show *look*, a look as the light reports it. The same the other way
        round: what the light will report for a light_data. """

        return look

    def _gradient_order_check(self, look: dict) -> None:
        """ After a replay: a gradient that comes back in the opposite order of the stored one means that
        Zigbee2MQTT has changed how it sets a gradient. Lightwand then changes with it.
        Zigbee2MQTT repeats an old list until the light has reported, so the list is only proof when another
        one was reported before the replay, or when the next replay gives the same again. """

        check, self._gradient_check = self._gradient_check, None
        shown = look.get('gradient')
        if check is None or not isinstance(shown, list):
            return
        if _same_gradient(shown, check['stored']) or not _same_gradient(shown, check['stored'][::-1]):
            self._gradient_doubt = False
            return
        if not self._gradient_doubt and (check['before'] is None or _same_gradient(shown, check['before'])):
            self._gradient_doubt = True
            return
        self._gradient_doubt = False
        self._gradient_reversed = not self._gradient_reversed
        self._remember_forget_full_send()
        self.ADapi.log(
            f"The gradient of {self.lights[0]} came back in the opposite order: Zigbee2MQTT has changed how it sets "
            "a gradient. Lightwand changes with it, the order is right again from the next time it is sent.",
            level = 'WARNING'
        )

    def _remember_settled(self, **kwargs) -> None:
        """ The light's look has been stable for settle_time. Stores what changed since the starting point of
        the 'remember' entry that steered the light both when the look was reported and now. The first look
        under an entry, and a look Lightwand sent itself, only set that starting point. """

        self._remember_timer = None
        pending = self._remember_pending
        self._remember_pending = None
        if pending is None:
            return
        look = pending['look']
        previous = self._remember_last_look
        self._remember_last_look = copy.deepcopy(look)
        commanded_since = self._look_serial != self._cmd_serial
        self._look_serial = self._cmd_serial
        if previous is not None and self._watch_by_hand:
            self._look_settled_by_hand(previous, look, pending.get('shown') or {}, commanded_since)
        key = self._active_remember_key() if self._has_remember else None
        if key != pending['key']:
            key = None
        if self._is_own_look(pending):
            self._own_look_settled(key, look)
            return
        if not self._has_remember:
            return
        base = self._remember_base
        if key is None:
            # Something else steers the light. A look that changed there is not measured from later
            if base is not None and base['look'] != look:
                self._remember_base = None
            self._remember_custom_look(look, previous)
            return
        self._remember_base = {'key': key, 'look': copy.deepcopy(look)}
        if base is None or base['key'] != key:
            return
        stored = self._remembered.get(key)
        if stored is None:
            stored = self._look_to_send(self._once_yaml_light_data(key))    # as the light reports it
        new_stored, changed = _remember_merge(stored, base['look'], look)
        if new_stored != stored:
            self._remembered[key] = new_stored
            self.ADapi.log(f"Remember {self.lights[0]} {key}: changed {sorted(changed)}, stored {new_stored}") ###

    def _remember_state_changed(self, entity, attribute, old, new, kwargs) -> None:
        """ Home Assistant lights with a 'remember' entry or take_manual_control: every state / attribute change. """

        if not isinstance(new, dict) or new.get('state') != 'on':
            self._remember_drop_pending()
            return
        attributes = new.get('attributes') or {}
        self._remember_look(_remember_from_hass(attributes), attributes)

    def _once_yaml_light_data(self, key: str) -> dict:
        """ light_data of the entry with *key* as written in the YAML (empty when there is none). """

        lists = [self.automations, self.motionlight]
        for mode in self.light_modes:
            lists.extend((mode.automations, mode.motionlights))
        for entries in lists:
            if not isinstance(entries, List):
                continue
            for automation in entries:
                if getattr(automation, '_once_key', None) == key:
                    return copy.deepcopy(automation.light_properties.light_data or {})
        return {}

    def _once_export(self) -> Optional[dict]:
        """ What a restart must keep for 'set_once' / 'remember' (written to the room's JSON on terminate). """

        if not self._once_states:
            return None
        data: dict = {'remembered': copy.deepcopy(self._remembered)}
        if not self._gradient_reversed:
            data['gradient_reversed'] = False
        if self._once_marker is not None:
            data['last_full'] = {
                'key': self._once_marker['key'],
                'time': self._once_marker['time'].isoformat(),
                'data': copy.deepcopy(self._once_marker['data']),
            }
        return data

    def _once_import(self, data) -> None:
        """ Restores _once_export data. Keys of entries that are no longer in the YAML are dropped. """

        if not isinstance(data, dict) or not self._once_states:
            return
        remembered = data.get('remembered')
        if isinstance(remembered, dict):
            self._remembered = {
                key: value for key, value in remembered.items()
                if self._once_states.get(key) == 'remember' and isinstance(value, dict)
            }
            for value in self._remembered.values():
                if value.get('gradient'):
                    # Stored by an earlier version: the colour next to a gradient only came from the gradient
                    for name in _REMEMBER_COLOUR_KEYS - {'gradient'}:
                        value.pop(name, None)
        self._gradient_reversed = data.get('gradient_reversed') is not False
        last_full = data.get('last_full')
        if isinstance(last_full, dict) and last_full.get('key') in self._once_states:
            try:
                self._once_marker = {
                    'key': last_full['key'],
                    'time': datetime.fromisoformat(last_full['time']),
                    'data': last_full.get('data') if isinstance(last_full.get('data'), dict) else {},
                }
            except (TypeError, ValueError, KeyError):
                self._once_marker = None

    def _active_automation_lists(self) -> list:
        """ Return [(key, automations)] for the list(s) whose times matter in the current state. """

        if self.lightmode in (translations.off, translations.custom):
            return []
        mode = self.light_modes_by_name.get(self.lightmode)

        if self.motion:
            if mode is not None and mode.motionlights:
                if isinstance(mode.motionlights, List):
                    return [(('mode', mode.mode, 'motionlights'), mode.motionlights)]
                return []
            if isinstance(self.motionlight, List):
                return [('motion', self.motionlight)]

        if mode is not None:
            lists = []
            uses_offset = mode.light_properties is not None and mode.light_properties.offset != 0
            if mode.automations:
                lists.append((('mode', mode.mode, 'automations'), mode.automations))
                uses_offset = uses_offset or any(a.light_properties.offset != 0 for a in mode.automations)
            if (uses_offset or self._curve_recipe is not None) and self.automations:
                # Modes with offset use the brightness of the normal automations. So does a mode that
                # takes brightness or colour from the circadian curve of those automations.
                lists.append(('normal', self.automations))
            return lists

        if (
            self.lightmode in (translations.away, translations.fire, translations.wash)
            or self.lightmode.startswith(translations.night)
        ):
            return []
        return [('normal', self.automations)]

    def _schedule_active_list(self, force: bool = False) -> None:
        """ Keep timers only for the times of the active automation list.
        Re-registers when the active list changes, or always with *force*. """

        lists = self._active_automation_lists()
        key = tuple(k for k, _ in lists)
        if key == self.active_timer_key and not force:
            return

        for handler in self.list_timer_handlers:
            self._cancel_timer(handler)
        self.list_timer_handlers = []
        self.active_timer_key = key

        now_time_notAware = self.ADapi.time()
        scheduled: Set[str] = set()
        for list_key, automations in lists:
            for automation in automations or []:
                if automation.time in scheduled:
                    continue
                try:
                    run_time = self._parse_time_cached(automation.time)
                except Exception as e:
                    self.ADapi.log(f"Not able to schedule {automation.time} for {self.lights[0]}: {e}", level = 'WARNING')
                    continue
                if run_time > now_time_notAware:
                    self.list_timer_handlers.append(
                        self.ADapi.run_once(self._run_daily_lights, automation.time, light_properties = automation.light_properties)
                    )
                    scheduled.add(automation.time)

            if list_key in self.midnight_turn_off_keys and 'midnight' not in scheduled:
                self.list_timer_handlers.append(
                    self.ADapi.run_daily(self._run_daily_lights, '00:00:00', light_properties = LightProperties(state = 'turn_off'))
                )
                scheduled.add('midnight')

    def _cancel_timer(self, handler) -> None:
        if handler is not None and self.ADapi.timer_running(handler):
            try:
                self.ADapi.cancel_timer(handler, silent = True)
            except TypeError:
                # AppDaemon versions without the 'silent' argument
                cancel_timer_handler(ADapi = self.ADapi, handler = handler)
            except Exception:
                return

    def _cancel_pending_commands(self) -> None:
        """ Cancel delayed commands (random_turn_on_delay, toggles) that have not fired yet. """

        for handler in self.pending_command_handlers:
            self._cancel_timer(handler)
        self.pending_command_handlers = []

    def _warn_once(self, key: str, msg: str) -> None:
        if key not in self._warned_once:
            self._warned_once.add(key)
            self.ADapi.log(msg, level = 'WARNING')

    def _parse_time_cached(self, time_str):
        """ ADapi.parse_time with a memo per clock time string, for the lookups that run on every evaluation.
        The lists of the day only hold clock times: checkTimesinAutomations turns a sunrise / sunset
        relative time into the clock time it has today. Anything else is parsed every time.
        A string that does not parse raises as before and is not stored. """

        if not isinstance(time_str, str) or 'sunrise' in time_str or 'sunset' in time_str:
            return self.ADapi.parse_time(time_str)
        if time_str not in self._parsed_times:
            self._parsed_times[time_str] = self.ADapi.parse_time(time_str)
        return self._parsed_times[time_str]

    def _sun_time_today(self, time_str):
        """ A sunrise / sunset relative time as the clock time ('HH:MM:SS') it has TODAY.
        Any other time is returned as it is.
        AppDaemon's parse_time answers for tomorrow from the moment the time has passed today, so an entry
        would look 'not started yet' when its own timer runs. Called once per day per entry, from
        checkTimesinAutomations (start-up and the daily adjustment at 00:01). """

        if not isinstance(time_str, str) or ('sunrise' not in time_str and 'sunset' not in time_str):
            return time_str
        sun_today = self.ADapi.parse_datetime(time_str, today = True)
        clock_str = str(sun_today.replace(microsecond = 0).time())
        self._sun_texts[clock_str] = time_str
        return clock_str

    def rundaily_Automation_Adjustments(self, kwargs) -> None:
        """ Adjusts solar based times in automations daily. """

        # Only to keep the memos small: sun relative times and times moved by 'orLater' are new strings every day
        self._parsed_times.clear()
        self._sun_texts.clear()

        if self._curve is not None:
            # A new day of the circadian curve: it starts when the room leaves night
            self._curve_day_update()
            self._curve_anchor = None

        if self.automations:
            self.automations = copy.deepcopy(self.automations_original)
            self.checkTimesinAutomations(self.automations)

        if self.motionlight:
            if isinstance(self.motionlight, List):
                self.motionlight = copy.deepcopy(self.motions_original)
                self.checkTimesinAutomations(self.motionlight)

        for mode in self.light_modes:
            if mode.automations:
                mode.automations = copy.deepcopy(mode.original_automations)
                self.checkTimesinAutomations(mode.automations)
            if mode.motionlights:
                if isinstance(mode.motionlights, List):
                    mode.motionlights = copy.deepcopy(mode.original_motionlights)
                    self.checkTimesinAutomations(mode.motionlights)

        self._schedule_active_list(force = True)

    def checkTimesinAutomations(self, automations: List[Automation]) -> None:
        """ Find and adjust times in automations based on clock and sunrise/sunset times.
            Set up some default behaviour. """

        automations_to_delete: Set[int] = set()
        time_to_add: timedelta = timedelta(minutes=0)
        calculate_from_sunrise: bool = False
        calculate_from_sunset: bool = False

        if not automations:
            return

        # ----- Sun relative times get the clock time they have today. From here on the list of the day
        # only holds clock times; the text of the YAML is kept to know what follows sunrise / sunset.
        yaml_times: dict = {}
        for automation in automations:
            yaml_times[id(automation)] = (automation.time, automation.orLater)
            automation.time = self._sun_time_today(automation.time)
            if automation.orLater:
                automation.orLater = self._sun_time_today(automation.orLater)

        # ----- Check if a starttime at midnight is defined
        test_time = self.ADapi.parse_time('00:00:00')
        if test_time != self.ADapi.parse_time(automations[0].time):
            # Insert a dummy turn off automation at midnight
            automations.insert(
                0,
                Automation(time='00:00:00', state='turn_off')
            )

        # ----- Corrects times in automation
        for num, automation in enumerate(automations):
            yaml_time, yaml_orLater = yaml_times.get(id(automation), (automation.time, automation.orLater))
            # ---- Handle `orLater` -------------------------------------------------
            if automation.orLater:
                or_later_dt = self.ADapi.parse_datetime(automation.orLater, today=True)
                time_dt = self.ADapi.parse_datetime(automation.time, today=True)

                if yaml_orLater.startswith('sunrise') or yaml_time.startswith('sunrise'):
                    calculate_from_sunrise = True
                    calculate_from_sunset = False
                elif yaml_orLater.startswith('sunset') or yaml_time.startswith('sunset'):
                    calculate_from_sunrise = False
                    calculate_from_sunset = True

                if self.ADapi.parse_time(automation.time) < self.ADapi.parse_time(automation.orLater):
                    time_to_add = or_later_dt - time_dt
                    self.ADapi.log(f"Time defined with 'orLater': {self.ADapi.parse_time(automation.orLater)} is later than time: {self.ADapi.parse_time(automation.time)}", level = 'DEBUG')
                    automation.time = automation.orLater
                else:
                    time_to_add = time_dt - or_later_dt

                automation.orLater = None

            # ---- Handle time offsets ------------------------------------------------
            elif time_to_add > timedelta(minutes=0):
                change_time = False
                if automation.fixed:
                    time_to_add = timedelta(minutes=0)
                elif yaml_time.startswith('sunrise'):
                    change_time = calculate_from_sunrise
                elif yaml_time.startswith('sunset'):
                    if calculate_from_sunrise:
                        calculate_from_sunrise = False
                        time_to_add = timedelta(minutes=0)
                    elif calculate_from_sunset:
                        change_time = True
                else:
                    change_time = True

                if change_time:
                    new_dt = self.ADapi.parse_datetime(automation.time) + time_to_add
                    self.ADapi.log(f"Added {time_to_add} to {automation.time}. Light will change at {str(new_dt.time())}", level = 'DEBUG')
                    automation.time = str(new_dt.time())

            # ---- Remove out of order automations -------------------------------------
            if test_time <= self.ADapi.parse_time(automation.time):
                test_time = self.ADapi.parse_time(automation.time)
            elif test_time > self.ADapi.parse_time(automation.time):
                if not automation.fixed:
                    self.ADapi.log(f"Deletes automation based on {test_time} > {self.ADapi.parse_time(automation.time)}: {automations[num]}", level = 'DEBUG')
                    automations_to_delete.add(num)
                else:
                    # Fixed time wins: remove every earlier automation that is later than it.
                    fixed_time = self.ADapi.parse_time(automation.time)
                    for prev_num in range(num):
                        if prev_num not in automations_to_delete and self.ADapi.parse_time(automations[prev_num].time) > fixed_time:
                            self.ADapi.log(f"Deletes previous automation based on {self.ADapi.parse_time(automations[prev_num].time)} > fixed time {fixed_time}: {automations[prev_num]}", level = 'DEBUG')
                            automations_to_delete.add(prev_num)
                    test_time = fixed_time

        # ----- Remove automations that are no longer valid
        for idx in sorted(automations_to_delete, reverse = True):
            if automations[idx].state == 'circadian':
                # A stop of the circadian curve that is left out changes the look of the whole day
                yaml_time = yaml_times.get(id(automations[idx]), (automations[idx].time, None))[0]
                self.ADapi.log(
                    f"The 'state: circadian' entry at {yaml_time} for {self.lights[0]} is left out today: "
                    "'orLater' / 'fixed' moved the times so that it is no longer in order.",
                    level = 'WARNING'
                )
            del automations[idx]

    def _run_daily_lights(self, **kwargs) -> None:

        if self.manual_override:
            return

        if self.motion:
            if (
                self.dim_while_motion and self.is_turned_on_by_automation and
                (not self.lightmode.startswith(translations.night) or self.night_motion) and
                self.lightmode not in (translations.off, translations.custom)
            ):
                self.current_OnCondition = None
                self.current_keep_on_Condition = None
                self.current_LuxCondition = None
                self.setMotion(force_change = True)
            return

        # Re-evaluates the list that is active now, also if the timer is stale.
        self.setLightMode(force_change = True)

    def find_time(self, automations: List[Automation]) -> int:
        """ Return the index of the *last* automation whose ``time`` is 
        **less-than or equal to** the current time. """

        now_time_notAware = self.ADapi.time()

        # Times of day (datetime.time)
        times: list = [
            self._parse_time_cached(automation.time) for automation in automations
        ]

        idx = bisect.bisect_right(times, now_time_notAware) - 1

        return max(0, idx)

    def checkConditions(self, conditions = None, keep_on: bool = False) -> bool:
        """ Evaluates the given condition list.
        The first item may be 'any' or 'all'. Default is 'all' for conditions and
        'any' for keep_on_conditions (keep_on = True).
        No conditions: True for conditions, False for keep_on_conditions. """

        match_any, items = _split_condition_marker(conditions, default_any = keep_on)
        if not items:
            return not keep_on

        results = (
            safe_eval_logged(self.lights[0], cond, {"self": self}, self.ADapi.log)
            for cond in items
        )
        if match_any:
            return any(results)
        return all(results)

    def checkLuxConstraints(self) -> bool:
        """Return True if automated lighting is allowed."""

        w   = self.weather
        lc  = self.lux_constraint
        rlc = self.room_lux_constraint

        if lc is not None:
            thresh = lc * 1.5 if w.rain > 1 else lc
            if w.out_lux >= thresh:
                return False

        if rlc is not None and w.room_lux >= rlc:
            return False

        return True

    def _state_now(self, automations) -> Optional[str]:
        """ State of the automation that is active now in *automations*. None for no list. """

        if not automations:
            return None
        try:
            return automations[self.find_time(automations = automations)].light_properties.state
        except (TypeError, ValueError, AttributeError):
            return None

    def _motion_state_now(self, mode: Optional[LightMode]) -> Optional[str]:
        """ State in the motionlights of *mode* (None: the light's own motionlights) that is active now. """

        motionlights = mode.motionlights if mode is not None else self.motionlight
        if isinstance(motionlights, List):
            return self._state_now(motionlights)
        if isinstance(motionlights, LightProperties):
            return motionlights.state
        if mode is None and motionlights is True:
            # Only modes have motionlights: motion uses the automations
            return self._state_now(self.automations)
        return None

    def is_manual(self, lightmode: str = 'none', motion: bool = False) -> bool:
        """ True when the state in effect now for *lightmode* is 'manual'. Lightwand then leaves the light
        as it is: no command, whatever lux and conditions say, also not at motion start or motion end.
        *motion*: the state that applies while motion steers the light. Resolves the lists the same way
        as _resolve_mode_target / _resolve_motion_target do. """

        if lightmode == 'none':
            lightmode = self.lightmode
        elif lightmode == translations.reset:
            lightmode = translations.automagical
        if lightmode == translations.custom:
            return False

        if motion and self.is_manual(lightmode = lightmode):
            # Manual in the mode / automations blocks motion, also if motionlights are defined
            return True

        mode = self.light_modes_by_name.get(lightmode) if lightmode != translations.automagical else None
        if mode is not None:
            if motion and mode.motionlights:
                return self._motion_state_now(mode) == 'manual'
            if mode.automations:
                if ('mode', mode.mode) in self.fallback_off_keys:
                    return (
                        (mode.light_properties is not None and mode.light_properties.state == 'manual')
                        or self._motion_state_now(mode) == 'manual'
                    )
                return self._state_now(mode.automations) == 'manual'
            return mode.light_properties is not None and mode.light_properties.state == 'manual'

        # Built in modes keep their own behaviour
        if lightmode in (translations.fire, translations.wash):
            return False
        if motion:
            return self._motion_state_now(None) == 'manual'
        if lightmode in (translations.away, translations.off) or lightmode.startswith(translations.night):
            return False
        if 'normal' in self.fallback_off_keys:
            return self._motion_state_now(None) == 'manual'
        return self._state_now(self.automations) == 'manual'

    def _leave_target(self, lightmode: str, decided: dict) -> Target:
        """ State 'manual': no command to the light. A running dim stops and Adaptive Lighting lets go,
        as for 'manual' in an automation. """

        return Target(
            action = 'leave',
            lightmode = lightmode,
            stop_dim = True,
            adaptive_off = self.has_adaptive_state,
            adjust_active = False,
            automation_set = True,
            **decided
        )

    def setLightMode(self, lightmode: str = 'none', force_change: bool = False) -> None:
        """ Main routine that decides what to do with the light(s) depending on the
        currently selected *mode* and on the conditions that are enabled """

        lightmode, force_change = self._begin_request(lightmode, force_change)
        target = self._decide_target(lightmode, force_change)
        self._before_motion = None      # the light mode steers the light from here on
        self._apply(target)
        self._schedule_active_list()

    def _decide_target(self, lightmode: str, force_change: bool, motion: bool = False) -> Target:
        """ The decision of the light for one request: what to do in *lightmode*, with *motion* while motion
        steers the light. Changes nothing and does not raise (see Target.error): _apply carries it out. """

        if self.manual_override:
            return self._locked_target(lightmode, force_change, motion)
        if motion:
            return self._resolve_motion_target(lightmode, force_change)
        return self._resolve_mode_target(lightmode, force_change)

    def _locked_target(self, lightmode: str, force_change: bool, motion: bool = False) -> Target:
        """ Manual override: what a request does to the light. Changes nothing.
        Everything locked (turned on / off by hand): nothing is sent. The light mode is only stored when it
        is the one the light already has: a mode the light does not define, a media player mode or the
        presence mode is not taken over.
        Look lock (brightness, colour or effect set by hand): motion still decides on and off.
        - Motion that would turn the light on, after Lightwand turned it off: on with the manual look.
        - Motion has ended and the light is to be off without motion: off.
        Anything else (lux, conditions, timers, the same mode again): nothing is sent. """

        leave = Target(
            action = 'leave',
            lightmode = lightmode if lightmode == self.lightmode else None,
            adaptive_off = self.has_adaptive_state,
            adjust_active = False
        )
        if self._lock_kind != 'look':
            return leave

        if motion:
            target = self._resolve_motion_target(lightmode, force_change)
            # What motion stores about itself is kept, the command is not
            kept = Target(
                motion = target.motion,
                were_motion = target.were_motion,
                conditions = target.conditions,
                lightmode = target.lightmode,
                error = target.error
            )
            if (
                target.error is None
                and target.action in ('on', 'adaptive', 'max')
                and self.is_turned_on_by_automation is False
            ):
                return replace(kept,
                    action = 'on',
                    light_data = self._look_to_send(copy.deepcopy(self._manual_look or {})) or None,
                    look_replay = True,
                    stop_dim = True,
                    adaptive_off = self.has_adaptive_state,
                    adjust_active = False
                )
            return kept

        if self.wereMotion and not self.motion and self.motionlight:
            # Motion has ended: what the light is to do without motion
            target = self._resolve_mode_target(lightmode, force_change)
            if target.error is not None or target.action == 'off':
                return target
            return replace(leave, lightmode = target.lightmode or leave.lightmode, were_motion = False)
        return leave

    def _set_overlay_mode(self, lightmode: str, force_change: bool = False, reset: bool = False) -> None:
        """ A media player mode or the presence mode from the room. It is applied like any light mode, but
        it is not a new mode for a manual override: the room is still in its own mode. *reset*: the room
        was reset, which ends a manual override. """

        if reset:
            self._requested_mode = translations.automagical
            self._end_manual_override('reset', resend = True)
        self._overlay_request = True
        try:
            self.setLightMode(lightmode = lightmode, force_change = force_change)
        finally:
            self._overlay_request = False

    def _begin_request(self, lightmode: str, force_change: bool, motion: bool = False) -> Tuple[str, bool]:
        """ First step of setLightMode / setMotion (*motion*): what is done before anything is decided.
        Returns the light mode to decide for and if the change is forced.
        A reset or a new mode name from the room ends a manual override. A mode the light does not define
        (it is stored as automagical), the same mode again, a media player mode and the presence mode do not.
        Without motion a new light mode also stops a running dim. """

        if lightmode == 'none': # Same lightmode
            return self.lightmode, force_change
        if lightmode == translations.reset: # Reset to automagical
            self._requested_mode = translations.automagical
            self._end_manual_override('reset', resend = True)
            return translations.automagical, True
        if lightmode != self._requested_mode and not self._overlay_request: # New mode name from the room
            self._requested_mode = lightmode
            # A change by hand that has not settled before the new mode does not lock after it
            self._onoff_candidate = None
            self._look_candidate = None
            if self.manual_override:
                self._end_manual_override(f"new mode {lightmode}", resend = True)
                force_change = True
        if lightmode != self.lightmode: # New lightmode
            force_change = True
            if not motion:
                self._stop_dim_by_one()
        return lightmode, force_change

    def _eval_conditions(self) -> Conditions:
        """ Evaluates 'conditions', 'keep_on_conditions' and the lux constraints, in that order.
        Nothing is stored. """

        return Conditions(
            on = self.checkConditions(conditions = self.conditions) if self.conditions is not None else True,
            keep_on = self.checkConditions(conditions = self.keep_on_conditions, keep_on = True) if self.keep_on_conditions is not None else False,
            lux = self.checkLuxConstraints(),
        )

    def _resolve_mode_target(self, lightmode: str, force_change: bool) -> Target:
        """ What to do with the light in *lightmode* when no motion steers it. Changes nothing: _apply does.
        A failure does not raise here, it is returned in Target.error together with what was decided
        before it. """

        decided: dict = {}
        try:
            if lightmode == translations.custom:
                # Custom mode (a light in manual override never gets here, see _decide_target) ->
                # Turns off all automation and keeps the light as it currently is.
                return Target(action = 'leave', lightmode = lightmode, adaptive_off = self.has_adaptive_state, adjust_active = False)

            new = self._eval_conditions()

            if (
                self.current_OnCondition == new.on
                and self.current_keep_on_Condition == new.keep_on
                and self.current_LuxCondition == new.lux
                and not force_change
            ):
                if self.motionlight:
                    if not self.wereMotion:
                        if self.automation_set:
                            return Target()
                    elif not self.motion:
                        decided['were_motion'] = False
                        force_change = True
                else:
                    if self.automation_set:
                        return Target()
            elif self.motionlight and not self.motion:
                decided['were_motion'] = False
                force_change = True

            decided['conditions'] = new

            if lightmode == translations.morning:
                # Morning mode is only valid when both the on condition and the
                # lux condition are true.
                if not new.on or not new.lux:
                    lightmode = translations.automagical

            if self.is_manual(lightmode = lightmode):
                # State manual: the light stays as it is, also when lux or conditions fail
                return self._leave_target(lightmode if lightmode in self.light_modes_by_name else translations.automagical, decided)

            if lightmode != translations.automagical:
                mode = self.light_modes_by_name.get(lightmode)
                if mode is not None:
                    decided['lightmode'] = lightmode
                    if mode.automations:
                        light_properties, mode_brightness_compare = self.getLightAutomationData(
                            automations=mode.automations
                        )
                    elif mode.light_properties:
                        light_properties: LightProperties = mode.light_properties
                    else:
                        # e.g. 'automations: []' in the mode
                        light_properties = LightProperties()

                    if 'lux_controlled' in light_properties.state and not new.lux:
                        return Target(action = 'off', **decided)

                    # Modes with offset use the brightness of the normal automations
                    automations = self.automations if light_properties.offset != 0 else mode.automations
                    return replace(
                        self._resolve_automation_target(automations=automations, light_properties=light_properties, force_change = force_change),
                        **decided
                    )

            if lightmode in (translations.away, translations.off):
                return Target(action = 'off', lightmode = lightmode, **decided)

            if lightmode.startswith(translations.night):
                return self._night_target(lightmode, decided)

            if lightmode in (translations.fire, translations.wash):
                return Target(action = 'max', lightmode = lightmode, **decided)

            decided['lightmode'] = translations.automagical
            if (
                (new.on and new.lux)
                or new.keep_on
            ):
                # Circadian curve: a lit light that leaves its morning mode joins the curve in one slow change
                curve_join = (
                    self._curve is not None and self.lightmode == translations.morning
                    and self.is_turned_on_by_automation is True
                )
                return replace(self._resolve_automation_target(automations=self.automations, force_change = force_change, curve_join = curve_join), **decided)
            return Target(action = 'off', **decided)

        except Exception as error:
            return Target(error = error, **decided)

    def _al_has_light(self) -> bool:
        """ Adaptive Lighting controls the light. After a restart that is not known: with a sleep switch, a
        light that may be on counts as controlled until Lightwand has sent it a command. """

        return self._al_controls or (
            self.adaptive_sleep_mode is not None and self._cmd_serial == 0 and self.is_on is not False
        )

    def _night_target(self, lightmode: str, decided: dict) -> Target:
        """ A night mode the light does not define: off, unless Adaptive Lighting has the light and the room has
        a sleep switch for it (the room turns that on). A light that motion has steered goes back to how it was
        before the motion: to Adaptive Lighting, or off. """

        off = Target(action = 'off', lightmode = lightmode, **decided)
        if self.adaptive_sleep_mode is None:
            return off
        has_light = self._al_has_light()
        if self._before_motion is not None:
            had_light, settings = self._before_motion
            if not had_light:
                return off
            if not has_light or settings != self._al_settings:
                if settings is None and self.adaptive_switch is not None:
                    # Not known after a restart
                    settings = {
                        'entity_id': self.adaptive_switch,
                        'namespace': self.HASS_namespace,
                        'use_defaults': 'configuration',
                    }
                return Target(action = 'adaptive', adaptive_settings = settings, lightmode = lightmode, **decided)
        elif not has_light:
            return off
        return Target(action = 'leave', lightmode = lightmode, **decided)

    def setMotion(self, lightmode: str = 'none', force_change: bool = False) -> None:
        """ Sets motion lights when motion is detected. """

        lightmode, force_change = self._begin_request(lightmode, force_change, motion = True)
        if not self.manual_override or self._lock_kind == 'look': # Not when the light is turned on / off by hand
            if not self.motion or self._before_motion is None:
                # Motion takes over. A light that is not reported on yet may be off: motion must not leave it on
                had_light = self._al_controls or (self._al_has_light() and self.is_on is True)
                self._before_motion = (had_light, self._al_settings)
            self.motion = True
            self._apply(self._decide_target(lightmode, force_change, motion = True))
        self._schedule_active_list()

    def _follow_mode_target(self, lightmode: str, decided: dict) -> Target:
        """ Motion does not take the light over: it follows its mode. A mode that is new to the light
        goes through setLightMode, so it is evaluated and gets its timers. """

        if self.lightmode != lightmode:
            return Target(action = 'reenter_mode', reenter_lightmode = lightmode, **decided)
        return Target(**decided)

    def _resolve_motion_target(self, lightmode: str, force_change: bool) -> Target:
        """ What to do with the light in *lightmode* while there is motion. Changes nothing: _apply does.
        A failure does not raise here, it is returned in Target.error together with what was decided
        before it. """

        decided: dict = {}
        try:
            if self.is_manual(lightmode = lightmode, motion = True):
                # State manual: motion does not change the light, also when lux or conditions fail
                if lightmode != self.lightmode and self.is_manual(lightmode = lightmode):
                    return Target(action = 'reenter_mode', reenter_lightmode = lightmode)
                return self._leave_target(lightmode, decided)

            # Motion does not look at keep_on_conditions and does not store the lux result
            new_OnCondition = self.checkConditions(conditions = self.conditions) if self.conditions is not None else True
            decided['conditions'] = Conditions(on = new_OnCondition, keep_on = None, lux = None)
            new_LuxCondition = self.checkLuxConstraints()

            if self.current_LuxCondition is not True and new_LuxCondition is True:
                force_change = True

            if new_OnCondition is not True or new_LuxCondition is not True:
                if self.dim_while_motion or force_change:
                    return Target(action = 'off', lightmode = lightmode, **decided)
                return Target(**decided)

            light_properties: Optional[LightProperties] = None
            motion_brightness_compare:int = 0

            if not self.wereMotion or self.dim_while_motion or force_change:
                light_properties, motion_brightness_compare = self._compute_motion_brightness()
                force_change = True

            elif self.automation_set: # No change since last motion
                return Target(**decided)

            else:                     # Last execution never reached the lights
                light_properties, motion_brightness_compare = self._compute_motion_brightness()
                force_change = True

            motion_properties = light_properties    # what the light's own motionlights say

            if lightmode != translations.automagical:
                mode = self.light_modes_by_name.get(lightmode)
                if mode is not None:
                    if mode.motionlights:
                        target = Target()
                        if isinstance(mode.motionlights, List):
                            light_properties_for_mode, mode_brightness_compare = self.getLightAutomationData(
                                automations=mode.motionlights
                            )
                            target = self._resolve_automation_target(automations=mode.motionlights, light_properties=light_properties_for_mode, force_change = force_change)
                        elif isinstance(mode.motionlights, LightProperties):
                            target = self._resolve_automation_target(light_properties=mode.motionlights, force_change = force_change)

                        if target.error is not None:
                            # As it always was on this path: light mode and wereMotion are not stored
                            # when the motionlights of the mode could not be resolved
                            return replace(target, **decided)
                        return replace(target, lightmode = lightmode, were_motion = True, **decided)

                    if mode.automations:
                        light_properties_for_mode, mode_brightness_compare = self.getLightAutomationData(
                            automations=mode.automations
                        )
                    else:
                        light_properties_for_mode = mode.light_properties
                        mode_brightness_compare = light_properties_for_mode.resolve_brightness_to_255()

                    if mode_brightness_compare == 0 and light_properties_for_mode.offset > 0:
                        automation_light_properties, automation_brightness_compare = self.getLightAutomationData(
                            automations=self.automations
                        )
                        mode_brightness_compare = automation_brightness_compare + light_properties_for_mode.offset

                    if mode.noMotion:
                        decided['motion'] = False
                        return self._follow_mode_target(lightmode, decided)

                    if light_properties_for_mode.state == 'adaptive' and self.brightness != 0 and self.lightmode == lightmode:
                        mode_brightness_compare = self.brightness

                    else:
                        light_properties = light_properties_for_mode

                    if light_properties.state in ('manual', 'pass'):
                        return self._follow_mode_target(lightmode, decided)

                    if motion_brightness_compare < mode_brightness_compare:
                        return self._follow_mode_target(lightmode, decided)

                if lightmode in (translations.fire, translations.wash):
                    return Target(action = 'max', lightmode = lightmode, **decided)

            decided['lightmode'] = lightmode
            decided['were_motion'] = True

            if light_properties is None:
                return Target(**decided)

            if light_properties.state in ('turn_on', 'adjust', 'none', 'adaptive', 'pass', 'set_once', 'remember', 'circadian'):
                automations = self.motionlight if isinstance(self.motionlight, List) else None
                return replace(
                    self._resolve_automation_target(automations=automations, light_properties=light_properties, force_change = force_change,
                                                    curve_floor = light_properties is motion_properties),
                    **decided
                )

            if light_properties.state == 'turn_off':
                return Target(action = 'off', **decided)
            return Target(**decided)

        except Exception as error:
            return Target(error = error, **decided)

    def _compute_motion_brightness(self) -> Tuple[LightProperties, int]:
        """Return (light_properties, motion_brightness_compare)"""
        if isinstance(self.motionlight, List):
            light_properties, motion_brightness_compare = self.getLightAutomationData(
                automations=self.motionlight)
        elif isinstance(self.motionlight, LightProperties):
            light_properties = self.motionlight
            motion_brightness_compare = light_properties.resolve_brightness_to_255()
        else:
            light_properties, motion_brightness_compare = self.getLightAutomationData(
                automations=self.automations)

        if self._curve is not None and light_properties is not None:
            # On the circadian curve: the brightness motion gives now, instead of the guess below
            curve_brightness = self._curve_motion_compare(light_properties)
            if curve_brightness is not None:
                return light_properties, curve_brightness

        if motion_brightness_compare == 0:
            motion_brightness_compare = self.current_light_data.get(
                'brightness', self.brightness)
            if not self.wereMotion:
                motion_brightness_compare += light_properties.offset

        return light_properties, motion_brightness_compare

    def setLightAutomation(self, automations: List[Automation] = None, light_properties: LightProperties = None, force_change = False) -> None:
        """ Finds the appropriate light_properties and adjusts lights """

        self._apply(self._resolve_automation_target(automations, light_properties, force_change))

    def _resolve_automation_target(self, automations: List[Automation] = None, light_properties: LightProperties = None, force_change = False,
                                   curve_floor: bool = False, curve_join: bool = False) -> Target:
        """ What to do for the entry of *automations* that is active now, with *light_properties* instead of
        the entry's own when given. Changes nothing: _apply does. A failure does not raise here, it is
        returned in Target.error together with what was decided before it.
        *curve_floor*: motion in automagical. A brightness the motion entry writes itself is then never below
        the circadian curve, when the curve lights the light without motion.
        *curve_join*: a lit light leaves its morning mode for the curve: with the join transition. """

        decided: dict = {'adjust_active': False}
        try:
            current_state = None
            target_num = None
            target_light_data = None
            perform_dim_rate = True
            call_args = (automations, light_properties)

            if light_properties is not None:
                if light_properties.state is not None:
                    current_state = light_properties.state
                if light_properties.light_data is not None:
                    target_light_data = copy.deepcopy(light_properties.light_data)

            if automations is None:
                perform_dim_rate = False
                automations = self.automations
            try:
                target_num = self.find_time(automations = automations)
            except (TypeError, ValueError) as e:
                return Target(warning = f"Not able to find the active automation for {self.lights[0]}: {e}", **decided)
            else:
                if current_state is None:
                    current_state = automations[target_num].state
                if hasattr(automations[target_num], 'light_properties'):
                    if light_properties is None:
                        light_properties = automations[target_num].light_properties
                    if target_light_data is None and light_properties.light_data is not None:
                        target_light_data = copy.deepcopy(light_properties.light_data)
                    elif target_light_data is None and light_properties.light_data is None:
                        target_light_data = copy.deepcopy(automations[target_num].light_properties.light_data)

            if (current_state == 'pass' and self.is_on) or current_state == 'manual':
                return Target(action = 'leave', adaptive_off = self.has_adaptive_state, automation_set = True, **decided)
            if current_state == 'turn_off':
                return Target(action = 'off', adaptive_off = self.has_adaptive_state, **decided)

            if current_state == 'adjust' and not self.is_on:
                # A light that is off waits until it is turned on by hand
                return Target(action = 'adjust_wait', automation_set = True, adjust_active = True, adjust_args = call_args)

            if 'adaptive' in current_state:
                if self.adaptive_switch is None:
                    return Target(action = 'adaptive', warn_once = ('adaptive_switch',
                        f"Adaptive state for {self.lights[0]} but no 'adaptive_switch' is defined. Light is only turned on."
                    ), **decided)

                base_kwargs = {
                    'entity_id': self.adaptive_switch,
                    'namespace': self.HASS_namespace,
                }
                if not (light_properties.max_brightness_pct or light_properties.min_brightness_pct):
                    base_kwargs['use_defaults'] = 'configuration'
                else:
                    base_kwargs.update(light_properties.brightness_kwargs())
                return Target(action = 'adaptive', adaptive_settings = base_kwargs, **decided)

            # 'set_once' / 'remember' from a timed entry: no dimrate, see _once_target
            once_key = self._once_entry_key(automations, target_num, current_state) if perform_dim_rate else None
            if once_key is not None:
                perform_dim_rate = False
                if automations[target_num].dimrate is not None:
                    decided['warn_once'] = (f"once_dimrate_{once_key}",
                        f"dimrate is not used with state '{current_state}' for {self.lights[0]} ({once_key})."
                    )

            # From here on the light is turned on. What is decided below is carried out by _apply in this
            # order, also when a later line fails (the command itself is then not sent).
            decided['action'] = 'on'
            decided['adaptive_off'] = self.has_adaptive_state

            if current_state == 'adjust':
                decided['adjust_args'] = call_args

            # State 'circadian': the curve gives the brightness / colour the command does not write itself.
            # Offset and clamp below then work on the brightness of the curve. No dimrate.
            curve = None
            if self._curve is not None:
                curve, curve_light_data = self._curve_resolve(automations, target_num, light_properties, current_state, target_light_data, curve_floor, curve_join)
                if curve is not None:
                    target_light_data = curve_light_data
                    perform_dim_rate = False

            if target_light_data is not None:
                target_brightness = target_light_data.get('brightness', target_light_data.get('value'))

                # Static data (motion/mode light_data) stops a running dim of another list too
                decided['stop_dim'] = True
                if perform_dim_rate:
                    dim_brightness, decided['dim'], decided['warn_once'] = self._dim_step(automations, target_num, force_change)
                    if dim_brightness != 0:
                        target_brightness = dim_brightness

                if target_brightness is not None:
                    target_brightness = max(
                        1,
                        min(254, math.ceil(target_brightness + light_properties.offset))
                    )
                    if 'brightness' in target_light_data:
                        target_light_data['brightness'] = target_brightness
                    elif 'value' in target_light_data:
                        # Z-Wave dimmers take 0-99
                        target_light_data['value'] = min(99, target_brightness)

                # Without brightness the data is sent unchanged and the light keeps its brightness
                decided['light_data'] = target_light_data

                if curve is not None:
                    decided['curve'] = replace(curve, base = self._curve_base(curve, target_light_data))
                    if (
                        self.is_on is True and self.is_turned_on_by_automation is not False
                        and _same_look(target_light_data, self.current_light_data)
                    ):
                        # The look the light already has: sent again only its transition would differ
                        decided['light_data'] = copy.deepcopy(self.current_light_data)

            decided['adjust_active'] = current_state == 'adjust'
            if once_key is not None:
                return self._once_target(once_key, automations[target_num], current_state, decided)
            return Target(**decided)

        except Exception as error:
            return Target(error = error, **decided)

    def _once_target(self, key: str, entry: Automation, state: str, decided: dict) -> Target:
        """ 'set_once' / 'remember': the full light_data (for 'remember' what was stored from the light) the
        first time per day and after another entry or mode has sent light_data; after that only 'on', so the
        light keeps what was changed. A light that is on is left as it is. Changes nothing. """

        if self._once_full_needed(key, entry):
            light_data = decided.get('light_data')
            learned = state == 'remember' and key in self._remembered
            if learned:
                light_data = self._look_to_send(copy.deepcopy(self._remembered[key]))
            decided['light_data'] = light_data or None
            return Target(once_key = key, once_full = True, look_replay = learned, **decided)

        sent = self._once_marker.get('data') or {}
        if (
            sent and not self.is_on and self.is_turned_on_by_automation
            and not self.automation_set and self.current_light_data == sent
        ):
            # The full send has not reached the light yet: send it again
            decided['light_data'] = copy.deepcopy(sent)
            return Target(once_key = key, look_replay = self._gradient_check is not None, **decided)

        if self.is_on:
            return Target(action = 'leave', stop_dim = True, once_key = key, adjust_active = False)
        decided['light_data'] = None
        decided['stop_dim'] = True
        return Target(once_key = key, **decided)

    # ---- Circadian curve (state 'circadian')
    def _curve_entries(self) -> list:
        """ [(where, time, light_properties, dimrate)] of every 'state: circadian' of the light. """

        found: list = []

        def scan(entries, where: str) -> None:
            if isinstance(entries, List):
                for automation in entries:
                    if isinstance(automation, Automation) and automation.state == 'circadian':
                        found.append((where, automation.time, automation.light_properties, automation.dimrate))
            elif isinstance(entries, LightProperties) and entries.state == 'circadian':
                found.append((where, None, entries, None))

        scan(self.automations, 'automations')
        scan(self.motionlight, 'motionlights')
        for mode in self.light_modes:
            if mode.automations:
                scan(mode.automations, f"mode {mode.mode}")
            else:
                scan(mode.light_properties, f"mode {mode.mode}")
            scan(mode.motionlights, f"mode {mode.mode} motionlights")
        return found

    @staticmethod
    def _curve_adjust_entry(automation) -> bool:
        """ True for a 'state: adjust' entry that writes no brightness: with a 'circadian' block the curve
        gives its level. """

        if not isinstance(automation, Automation) or automation.state != 'adjust':
            return False
        light_data = automation.light_properties.light_data or {}
        return not any(key in light_data for key in ('brightness', 'value', 'brightness_pct'))

    def _curve_adjust_wanted(self, config: LightConfig) -> bool:
        """ True when the light's own automations have a 'state: adjust' entry without a brightness and the
        room or the light has a 'circadian' block (not 'circadian: false' on the light). """

        room_block, light_block = getattr(config, 'circadian', None) or (None, None)
        if light_block is False or (room_block is None and not isinstance(light_block, dict)):
            return False
        return isinstance(self.automations, List) and any(self._curve_adjust_entry(a) for a in self.automations)

    def _curve_adjust_now(self) -> bool:
        """ True when the active entry of the light's own automations is an 'adjust' entry that takes its
        level from the curve. Changes nothing. """

        if not getattr(self, '_curve_adjust', False) or self._curve is None:
            return False
        try:
            num = self.find_time(automations = self.automations)
        except (TypeError, ValueError):
            return False
        return self._curve_adjust_entry(self.automations[num])

    def _curve_setup(self, config: LightConfig, entries: list) -> None:
        """ For a light with a 'state: circadian': its settings (defaults, the room's block, its own block),
        the WARNINGs for what a circadian entry can not do, today's anchors and the tick. """

        room_block, light_block = getattr(config, 'circadian', None) or (None, None)
        if light_block is False:
            self._warn_once('curve_false',
                f"{self.lights[0]} has 'circadian: false' and a 'state: circadian'. The state is used."
            )
            light_block = None
        self._curve, problems = lightwand_curve.resolve_settings(room_block, light_block)
        for where, text in problems:
            if where == 'light':        # the room logs what is wrong in its own block, once
                self.ADapi.log(f"{self.lights[0]}: {text}", level = 'WARNING')
        if self._curve.max_step > _MANUAL_BRIGHTNESS_THRESHOLD:
            # A tick may never move the brightness further than what counts as a change by hand
            self._curve = replace(self._curve, max_step = _MANUAL_BRIGHTNESS_THRESHOLD)
        if (
            self._curve.color_wheel and isinstance(light_block, dict) and light_block.get('color_wheel') is True
            and (_is_zwave_topic(self.lights[0]) or self.lights[0].startswith('switch.'))
        ):
            # Only for the light's own block: the room's block reaches every light of the room
            self._warn_once('curve_hue_colour',
                f"{self.lights[0]} can not show a colour. Its 'color_wheel' is not used."
            )

        for where, time_text, light_properties, dimrate in entries:
            at = f" at {self._sun_texts.get(time_text, time_text)}" if time_text is not None else ''
            for key in lightwand_curve.read_look(light_properties.light_data).stepped:
                self._warn_once(f"curve_stepped_{key}",
                    f"'{key}' in a 'state: circadian' entry for {self.lights[0]} ({where}{at}) is sent as written. "
                    "It does not glide to the next entry."
                )
            if dimrate is not None:
                self._warn_once('curve_dimrate',
                    f"dimrate is not used with state 'circadian' for {self.lights[0]} ({where}{at})."
                )

        lists = [self.automations, self.motionlight]
        for mode in self.light_modes:
            lists.extend((mode.automations, mode.motionlights))
        for stops in lists:
            if not isinstance(stops, List):
                continue
            for num, automation in enumerate(stops):
                direction = getattr(automation, 'direction', None)
                if automation.state != 'circadian' or (automation.glide is None and direction is None):
                    continue
                at = self._sun_texts.get(automation.time, automation.time)
                if direction is not None and (automation.glide != 'hue' or _glide_direction(automation) is None):
                    self._warn_once(f"curve_direction_{at}",
                        f"'direction: {direction}' for {self.lights[0]} at {at} is not used. It needs 'glide: hue' "
                        "and forward or reverse."
                    )
                if automation.glide is None:
                    continue
                if automation.glide != 'hue':
                    self._warn_once(f"curve_glide_{automation.glide}",
                        f"Unknown 'glide: {automation.glide}' for {self.lights[0]} at {at}. Only 'hue' is known."
                    )
                elif num + 1 < len(stops) and stops[num + 1].state == 'circadian':
                    pair = [lightwand_curve.read_look(a.light_properties.light_data).colour for a in stops[num:num + 2]]
                    if any(colour is None or colour.xy is None for colour in pair):
                        self._warn_once('curve_glide_hue',
                            f"'glide: hue' for {self.lights[0]} at {at} needs a colour (xy, rgb or hue / saturation) "
                            "in that entry and in the next one. It is not used."
                        )

        if self.lights[0].startswith('light.'):
            self._curve_read_colour_modes()

        self._curve_day_update()
        if self._curve.interval > 0:
            # One tick per light. The start is spread by the name, so the lights of a house do not tick together
            spread = zlib.crc32(str(self.lights[0]).encode()) % self._curve.interval
            self._curve_tick_handler = self.ADapi.run_every(
                self._curve_tick,
                self.ADapi.datetime() + timedelta(seconds = spread or self._curve.interval),
                self._curve.interval
            )

    def _curve_now(self) -> datetime:
        return self.ADapi.datetime().replace(tzinfo = None)

    def _curve_read_colour_modes(self) -> None:
        """ Home Assistant light: what colour modes it has. Read when the light is built, and once more with
        a state report when the light did not have the attribute then (unavailable at start-up). """

        try:
            modes = self.ADapi.get_state(self.lights[0], attribute = 'supported_color_modes', namespace = self.HASS_namespace)
        except Exception:
            modes = None
        if isinstance(modes, (list, tuple, set, frozenset)) and modes:
            self._curve_colour_modes = frozenset(str(mode).split('.')[-1].lower() for mode in modes)

    def _curve_allows(self, key: str) -> bool:
        """ Capability gate for what the circadian curve generates (light_data the user wrote is never
        gated). Home Assistant: a 'light.' entity is dimmable; a colour temperature or a colour is only sent
        to a light whose supported_color_modes can show it. Not known: it is sent, as before. """

        if key in ('brightness', 'value') or not self.dimmable_light:
            return self.dimmable_light      # a switch entity gets nothing from the curve
        modes = self._curve_colour_modes
        if modes is None:
            return True
        if key in ('color_temp_kelvin', 'kelvin', 'color_temp'):
            return bool(modes & _HA_COLOUR_TEMP_MODES)
        return bool(modes & _HA_COLOUR_MODES)

    def _curve_bridge_topic(self) -> Optional[str]:
        """ Circadian curve: the topic to look the light up with in the device and group lists of Zigbee2MQTT.
        None for a light that is not a Zigbee2MQTT light. """

        return None

    def _curve_catch_up(self) -> None:
        """ It is known now that the light can do more (or less) than when its last curve command was made:
        a tick gives it the look it can show. """

        if self._curve_recipe is not None:
            self._cancel_timer(self._curve_extra_handler)
            self._curve_extra_handler = self.ADapi.run_in(self._curve_tick, 1)

    def _curve_day_update(self) -> None:
        """ Today's sun times and start of the wind-down. Read once per day: at start-up and at 00:01.
        Without a sunrise and sunset (polar night, or AppDaemon gives none) the curve has no sun. """

        now = self._curve_now()
        midnight = datetime.combine(now.date(), dt_time())

        def today(text) -> Optional[float]:
            try:
                moment = self.ADapi.parse_datetime(text, today = True)
                return (moment.replace(tzinfo = None) - midnight).total_seconds()
            except Exception:
                return None

        def clock(value) -> Optional[float]:
            return today(value) if lightwand_curve.is_sun_time(value) else value

        sunrise, sunset = today('sunrise'), today('sunset')
        if sunrise is None or sunset is None or sunset <= sunrise:
            sunrise = sunset = None
            if self._curve.send_color and self._curve.kelvin_warm is not None and self._curve.kelvin_cool is not None:
                self._warn_once('curve_no_sun',
                    f"No sunrise and sunset for {self.lights[0]} today. The circadian colour is warm, "
                    "with the morning colour from the start of the day until the middle of the day."
                )
        self._curve_day = lightwand_curve.make_day(
            self._curve, sunrise, sunset, clock(self._curve.wind_down), clock(self._curve.wind_down_orLater)
        )
        if self._curve.color_wheel:
            until = clock(self._curve.color_morning_until)
            if until is None:
                self._warn_once('curve_wheel_no_sun',
                    f"No sunrise or sunset for {self.lights[0]} today. Its colour wheel morning ends at "
                    "'color_morning_until_orLater'."
                )
            self._curve_wheel_until = lightwand_curve.wheel_morning_until(
                until, clock(self._curve.color_morning_until_orLater)
            )

    def _curve_anchor_at(self, now: datetime, night: bool) -> Tuple[Optional[float], Optional[datetime]]:
        """ When the rise of the curve starts today, in seconds since midnight. None: the night hold (the
        room is in a night mode, or the day has not started). Without a start of the day the end of the
        wake window is used. Returns (anchor, start of the day to store). Changes nothing. """

        if night:
            return None, None
        midnight = datetime.combine(now.date(), dt_time())
        seconds = (now - midnight).total_seconds()
        stored = self._curve_anchor
        if stored is not None and stored.date() == now.date():
            anchor = (stored - midnight).total_seconds()
        else:
            anchor = self._curve.wake_window[1]
        if seconds < anchor:
            return None, None
        if self._curve_lit_on_hold():
            # A lit light leaves the night hold: the rise passes through the level it has now, so it never
            # drops back to the start level
            through = max(0.0, lightwand_curve.continuity_anchor(self._curve, seconds))
            if through < anchor:
                return through, midnight + timedelta(seconds = through)
        return anchor, None

    def _curve_lit_on_hold(self) -> bool:
        """ True when the light is lit by the curve at the level of the night hold. """

        recipe = self._curve_recipe
        return (
            recipe is not None and recipe.hold and recipe.brightness_key is not None
            and self.is_turned_on_by_automation is True and not self.manual_override
        )

    def _curve_hue_leaves_hold(self) -> bool:
        """ True when the light is lit by the curve with the evening colour of its colour wheel (the night hold). """

        recipe = self._curve_recipe
        return (
            recipe is not None and recipe.hold and recipe.color_wheel
            and self.is_turned_on_by_automation is True and not self.manual_override
        )

    def _curve_start_event(self, now: datetime) -> None:
        """ From the room: it has left night, the day starts. The rise of this light starts now, inside the
        wake window: at the window start for an earlier event, at the window end for a later one.
        A light that is lit by the curve and already on its way up today keeps its place. """

        if self._curve is None:
            return
        recipe = self._curve_recipe
        lit = recipe is not None and self.is_turned_on_by_automation is True and not self.manual_override
        if lit and not recipe.hold and self._curve_anchor is not None and self._curve_anchor.date() == now.date():
            return
        midnight = datetime.combine(now.date(), dt_time())
        first, last = self._curve.wake_window
        seconds = min(max((now - midnight).total_seconds(), first), last)
        self._curve_anchor = midnight + timedelta(seconds = seconds)

    def _curve_export(self) -> Optional[dict]:
        """ What a restart must keep of the curve: the start of the day (written to the room's JSON on
        terminate). """

        if self._curve is None or self._curve_anchor is None:
            return None
        return {'start': self._curve_anchor.isoformat()}

    def _curve_import(self, data) -> None:
        """ Restores _curve_export data. A start of another day is not used. """

        if self._curve is None or not isinstance(data, dict):
            return
        try:
            start = datetime.fromisoformat(data['start']).replace(tzinfo = None)
        except (KeyError, TypeError, ValueError):
            return
        if start.date() == self._curve_now().date():
            self._curve_anchor = start

    def _curve_values(self, recipe: Curve, now: datetime) -> Tuple[dict, bool, Optional[datetime]]:
        """ The light_data keys the curve gives at *now* for *recipe*, the brightness before its offset.
        Returns (keys, made on the night hold, start of the day to store). Changes nothing. """

        cfg, day = self._curve, self._curve_day
        seconds = (now - datetime.combine(now.date(), dt_time())).total_seconds()
        anchor, store = self._curve_anchor_at(now, recipe.night)
        values: dict = {}

        if recipe.brightness_glide is not None:
            key, start, end, low, high = recipe.brightness_glide
            share = (seconds - start) / (end - start) if end > start else 0.0
            # At the stop itself the value is sent as written
            brightness = low if share <= 0 else lightwand_curve.round_half_up(lightwand_curve.glide_number(low, high, share))
            if not self._curve_allows(key):
                brightness = low        # not known to be dimmable: the stop as written
            if recipe.floor is not None:
                brightness = recipe.floor if not self._curve_allows(key) else max(recipe.floor, brightness)
            values[key] = brightness
        elif recipe.brightness_key is not None:
            brightness = max(1, min(254, lightwand_curve.round_half_up(
                lightwand_curve.brightness_at(cfg, day, seconds, anchor)
            )))
            if recipe.brightness_key == 'value':
                # Z-Wave dimmers take 0-99
                brightness = max(1, lightwand_curve.round_half_up(brightness * 99 / 254))
            if recipe.floor is not None:
                brightness = max(recipe.floor, brightness)
            if self._curve_allows(recipe.brightness_key):
                values[recipe.brightness_key] = brightness
            elif recipe.floor is not None:
                values[recipe.brightness_key] = recipe.floor      # the motion value as written

        if recipe.colour_glide is not None:
            start, end, first, second, hue = recipe.colour_glide
            share = (seconds - start) / (end - start) if end > start else 0.0
            key, value = lightwand_curve.glide_colour(first, second, share, hue)
            if share > 0 and not self._curve_allows(key):
                key, value = first.key, first.raw       # the light has not shown it can: the stop as written
            values[key] = copy.deepcopy(value)
        elif recipe.color_wheel:
            if recipe.colour_key is not None and self._curve_allows(recipe.colour_key):
                xy = lightwand_curve.rim_xy(lightwand_curve.wheel_hue(
                    cfg, seconds, anchor, self._curve_wheel_until, cfg.dimmed_by
                ))
                form = 'color.xy' if recipe.colour_key == 'color' else 'xy_color'
                values[recipe.colour_key] = lightwand_curve._write_colour(form, recipe.colour_key, xy)
        elif recipe.colour_key is not None and self._curve_allows(recipe.colour_key):
            mired, kelvin = lightwand_curve.colour_temp_at(cfg, day, seconds, anchor)
            values[recipe.colour_key] = mired if recipe.colour_key == 'color_temp' else kelvin

        return values, anchor is None, store

    def _curve_wheel_hue(self, recipe: Curve, moment: datetime) -> float:
        """ The HSV hue of the colour wheel of *recipe* at *moment*. Changes nothing. """

        seconds = (moment - datetime.combine(moment.date(), dt_time())).total_seconds()
        anchor, _ = self._curve_anchor_at(moment, recipe.night)
        return lightwand_curve.wheel_hue(self._curve, seconds, anchor, self._curve_wheel_until, self._curve.dimmed_by)

    def _curve_hue_oklab(self, recipe: Curve, moment: datetime) -> float:
        """ The Oklab hue of the colour wheel of *recipe* at *moment*. Changes nothing. """

        return lightwand_curve.rim_oklab_hue(self._curve_wheel_hue(recipe, moment))

    def _curve_meeting(self, recipe: Curve, now: datetime) -> Optional[Tuple[float, float, float]]:
        """ Colour wheel: (now, start, end) of the window the colour moves at 'color_speed' in now, or of the next
        one today, in seconds since midnight (through the border zone, closing up before it, opening after it,
        from the morning offset to the offset of the day). None when there is none or before the start of the
        day. Changes nothing. """

        if not self._curve.color_wheel:
            return None
        anchor, _ = self._curve_anchor_at(now, recipe.night)
        if anchor is None:
            return None
        seconds = (now - datetime.combine(now.date(), dt_time())).total_seconds()
        step = max(1.0, _CURVE_MEET_STEP / self._curve.color_speed)
        for start, end in lightwand_curve.wheel_windows(self._curve, anchor, self._curve_wheel_until, self._curve.dimmed_by):
            if seconds < end + step:
                return seconds, start, end
        return None

    def _curve_meeting_step(self, recipe: Curve, now: datetime) -> float:
        """ Seconds for one step of at most _CURVE_MEET_STEP degrees from *now*, at least 1. """

        step = max(1.0, _CURVE_MEET_STEP / self._curve.color_speed)
        hue = self._curve_wheel_hue(recipe, now)
        while step > 1.0:
            moved = abs(self._curve_wheel_hue(recipe, now + timedelta(seconds = step)) - hue) % 360
            if min(moved, 360 - moved) <= _CURVE_MEET_STEP + 0.5:
                break
            step = max(1.0, step / 2)
        return step

    def _curve_meeting_wait(self, recipe: Curve, now: datetime) -> Optional[float]:
        """ Seconds until the next step of the colour wheel at 'color_speed', or until such a window starts when
        that is before the next tick. None otherwise. Changes nothing. """

        meeting = self._curve_meeting(recipe, now)
        if meeting is None:
            return None
        seconds, start, end = meeting
        if seconds < start:
            return float(math.ceil(start - seconds)) if start - seconds <= self._curve.interval else None
        if seconds >= end:
            return None
        # Whole seconds, and no tiny last step: less than one and a half steps left go in one
        step = self._curve_meeting_step(recipe, now)
        left = end - seconds
        return float(math.ceil(left)) if left < 1.5 * step else step

    def _curve_meeting_pace(self, recipe: Curve, now: datetime) -> Optional[float]:
        """ Seconds per step while the colour moves at 'color_speed', also for the last step (just after the
        window). None otherwise. Changes nothing. """

        meeting = self._curve_meeting(recipe, now)
        if meeting is None:
            return None
        seconds, start, end = meeting
        return self._curve_meeting_step(recipe, now) if start <= seconds else None

    def _curve_normal_entry(self) -> Optional[Tuple[list, int]]:
        """ (list, index) of the entry of the light's own automations that is active now, when it is
        'state: circadian': the curve then lights the light in automagical. None otherwise. """

        try:
            num = self.find_time(automations = self.automations)
        except (TypeError, ValueError):
            return None
        return (self.automations, num) if self.automations[num].state == 'circadian' else None

    def _curve_night(self) -> bool:
        """ True while the room is in a night mode: the last mode it asked this light for. A media player
        or presence mode on top of it does not change that. """

        mode = self._requested_mode if self._requested_mode is not None else self.lightmode
        return isinstance(mode, str) and mode.startswith(translations.night)

    def _curve_brightness_now(self, automations: List[Automation], target_num: int) -> int:
        """ The brightness a 'state: circadian' entry gives now, before its offset. Changes nothing. """

        entry = automations[target_num].light_properties
        _, light_data = self._curve_resolve(automations, target_num, entry, 'circadian', copy.deepcopy(entry.light_data))
        light_data = light_data or {}
        try:
            return int(light_data.get('brightness', light_data.get('value', 0)) or 0)
        except (TypeError, ValueError):
            return 0

    def _curve_motion_compare(self, light_properties: LightProperties) -> Optional[int]:
        """ The brightness motion gives now with *light_properties*, when it comes from the circadian curve.
        None when it does not: the caller then compares as before. Changes nothing. """

        automations = self.motionlight if isinstance(self.motionlight, List) else self.automations
        try:
            num = self.find_time(automations = automations)
        except (TypeError, ValueError):
            return None
        written = light_properties.light_data
        if written is None:
            written = automations[num].light_properties.light_data
        recipe, light_data = self._curve_resolve(
            automations, num, light_properties, light_properties.state, copy.deepcopy(written), floor = True
        )
        if recipe is None or (recipe.brightness_key is None and recipe.brightness_glide is None):
            return None
        brightness = light_data.get('brightness', light_data.get('value'))
        if brightness is None:
            return None
        return max(1, min(254, math.ceil(brightness + light_properties.offset)))

    def _curve_resolve(self, automations: List[Automation], target_num: int, light_properties: LightProperties,
                       current_state, light_data: Optional[dict], floor: bool = False, join: bool = False) -> Tuple[Optional[Curve], Optional[dict]]:
        """ For a command that turns the light on: what the circadian curve gives it. Returns (recipe,
        light_data with the values of the curve, the brightness before offset), or (None, light_data)
        when the curve gives nothing.
        The curve is used by a 'state: circadian', and by a mode / motionlights without a state of its own
        when the entry it builds on is 'state: circadian'. A brightness or colour the command writes itself
        is sent as written; the curve gives the rest.
        *floor*: motion in automagical. A brightness the motion entry writes is then the lowest it gets:
        the light never goes below the curve when the curve lights it without motion.
        *join*: the command gets the join transition.
        While the room is in a night mode the curve is on the night hold. Changes nothing. """

        adjust = self._curve_adjust_now()
        if current_state == 'adjust' and adjust and self._curve_adjust_entry(automations[target_num]):
            # An 'adjust' entry without a brightness: the curve gives the level, as for 'state: circadian'
            current_state = 'circadian'
        if current_state != 'circadian' and current_state not in _CURVE_INHERIT_STATES:
            return None, light_data
        # The circadian entry the command builds on: the active entry of its list, or of the light's own
        # automations. Its light_data is a stop of the curve
        entry = automations[target_num]
        stop_at = (automations, target_num) if entry.state == 'circadian' else self._curve_normal_entry()
        if stop_at is None and current_state != 'circadian' and not adjust:
            return None, light_data

        cfg = self._curve
        stop_properties = stop_at[0][stop_at[1]].light_properties if stop_at is not None else None
        written = light_data
        # Is the light_data that of the circadian entry itself (its stop), or the command's own?
        if light_properties.light_data is not None:
            from_stop = light_properties is stop_properties
        else:
            from_stop = stop_properties is not None and entry.light_properties is stop_properties
            if not from_stop and current_state == 'circadian':
                written = None      # the data another entry would lend is not part of a 'circadian' state
        payload: dict = dict(written) if written else {}
        stop = lightwand_curve.read_look(stop_properties.light_data if stop_properties is not None else None)
        own = lightwand_curve.Look() if from_stop else lightwand_curve.read_look(payload)
        # The stop after it: a brightness / colour that both write glides from the one to the other
        after, span, hue = self._curve_next_stop(stop_at)

        night = self._curve_night()
        brightness_key = colour_key = floor_value = brightness_glide = colour_glide = None
        color_wheel = False
        stop_brightness = None
        if stop.brightness is not None:
            low = stop_properties.light_data[stop.brightness_key]
            if after.brightness is not None:
                stop_brightness = span + (low, after.brightness)
            else:
                stop_brightness = (span[0], span[0], low, low)      # held

        if own.own_brightness:
            if (
                floor and not night and current_state != 'circadian' and own.brightness is not None
                and stop_properties is not None and (stop_brightness is not None or not stop.own_brightness)
            ):
                # Motion with its own brightness, in automagical: max(that brightness, the curve)
                floor_value = int(own.brightness)
                if stop_brightness is not None:
                    brightness_glide = (own.brightness_key,) + stop_brightness
                else:
                    brightness_key = own.brightness_key
        else:
            if stop.own_brightness:
                if stop_brightness is not None and after.brightness is not None:
                    brightness_glide = (stop.brightness_key,) + stop_brightness
                elif not from_stop:
                    for key in lightwand_curve.BRIGHTNESS_KEYS:
                        if key in stop_properties.light_data:
                            payload[key] = stop_properties.light_data[key]
            else:
                brightness_key = 'value' if self._zwave_value else 'brightness'
        if not own.own_colour:
            if stop.own_colour:
                if stop.colour is not None and after.colour is not None:
                    colour_glide = span + (stop.colour, after.colour, hue)
                elif not from_stop and stop.colour is not None:
                    payload[stop.colour.key] = copy.deepcopy(stop.colour.raw)
            elif cfg.color_wheel and cfg.send_color and not self._zwave_value:
                # The colour goes round the wheel instead of following the colour temperature
                colour_key = 'color' if self._curve_mired else 'xy_color'
                color_wheel = True
            elif cfg.has_colour and not self._zwave_value:
                colour_key = 'color_temp' if self._curve_mired else 'color_temp_kelvin'

        moving = (
            brightness_key is not None or colour_key is not None
            or brightness_glide is not None or colour_glide is not None
        )
        if not moving and not from_stop and payload == (written or {}):
            return None, light_data

        recipe = Curve(
            brightness_key = brightness_key,
            brightness_glide = brightness_glide,
            offset = light_properties.offset,
            floor = floor_value,
            colour_key = colour_key,
            colour_glide = colour_glide,
            color_wheel = color_wheel,
            night = night,
            ticks = 'effect' not in payload,
        )
        values, hold, store = self._curve_values(recipe, self._curve_now())
        if color_wheel and not hold and self._curve_hue_leaves_hold():
            # The day starts for a light that shows the end colour of its path: the start colour comes slowly
            join = True
        if colour_glide is not None:
            # The key can change along the stretch (colour temperature to colour)
            payload.pop(colour_glide[2].key, None)
            payload.pop(colour_glide[3].key, None)
        payload.update(values)
        # No transition when the capability gate left nothing of the curve in the command: a plain on, or
        # the command's own light_data as written
        gated = not from_stop and payload == (written or {}) and not all(
            self._curve_allows(key) for key in (brightness_key, colour_key) if key is not None
        )
        if payload and not gated and not self._zwave_value:
            if join:
                payload['transition'] = cfg.join_transition
            elif 'transition' not in payload and cfg.transition > 0:
                payload['transition'] = cfg.transition
        return replace(recipe, hold = hold, anchor = store), payload

    def _curve_base(self, recipe: Curve, light_data: dict) -> dict:
        """ The keys of *light_data* that are the same at every tick: all but the ones the curve gives
        and the transition. """

        moving = {'transition', recipe.brightness_key, recipe.colour_key}
        if recipe.brightness_glide is not None:
            moving.add(recipe.brightness_glide[0])
        if recipe.colour_glide is not None:
            moving.update((recipe.colour_glide[2].key, recipe.colour_glide[3].key))
        return {key: copy.deepcopy(value) for key, value in light_data.items() if key not in moving}

    def _curve_next_stop(self, stop_at: Optional[Tuple[list, int]]) -> Tuple[lightwand_curve.Look, tuple, object]:
        """ For the circadian entry at *stop_at* (list, index): (what the circadian entry after it writes,
        (start, end) of the stretch between the two in seconds since midnight, glide round the colour wheel:
        False, True the shorter way, or the 'direction' of the entry: 'forward' / 'reverse').
        An empty look when the next entry is not 'state: circadian' or there is none: the last stop of the
        day holds until midnight. Changes nothing. """

        nothing = (lightwand_curve.Look(), (0.0, 0.0), False)
        if stop_at is None:
            return nothing
        entries, num = stop_at

        def seconds(entry: Automation) -> float:
            at = self._parse_time_cached(entry.time)
            return at.hour * 3600 + at.minute * 60 + at.second + at.microsecond / 1000000

        try:
            start = seconds(entries[num])
            if num + 1 >= len(entries) or entries[num + 1].state != 'circadian':
                return lightwand_curve.Look(), (start, start), False
            hue = entries[num].glide == 'hue'
            return (
                lightwand_curve.read_look(entries[num + 1].light_properties.light_data),
                (start, seconds(entries[num + 1])),
                (_glide_direction(entries[num]) or True) if hue else False
            )
        except Exception:
            return nothing

    def _curve_light_data(self, recipe: Curve, values: dict) -> dict:
        """ The light_data of *recipe* with the *values* of the curve: offset and clamp as for any command. """

        light_data = copy.deepcopy(recipe.base)
        light_data.update(values)
        key = recipe.brightness_key if recipe.brightness_glide is None else recipe.brightness_glide[0]
        if key is not None and key in light_data:
            brightness = max(1, min(254, math.ceil(light_data[key] + recipe.offset)))
            light_data[key] = min(99, brightness) if key == 'value' else brightness
        return light_data

    def _curve_store(self, recipe: Optional[Curve]) -> None:
        """ Keeps the recipe of the command that was just carried out (None: it was not from the curve),
        and the start of the day that came with it. """

        if recipe is not None and recipe.anchor is not None:
            self._curve_anchor = recipe.anchor
            recipe = replace(recipe, anchor = None)
        self._curve_recipe = recipe
        if (
            recipe is not None and recipe.color_wheel and recipe.colour_key is not None
            and not self._curve_allows(recipe.colour_key) and self._curve_colour_known()
        ):
            self._warn_once('curve_hue_colour',
                f"{self.lights[0]} does not show colours. It gets the brightness of the curve, not its 'color_wheel'."
            )
        self._curve_arm_extra()

    def _curve_colour_known(self) -> bool:
        """ True when it is known what colours the light can show (Home Assistant: supported_color_modes). """

        return self._curve_colour_modes is not None

    def _curve_next_step(self, recipe: Curve, now: datetime) -> Optional[int]:
        """ Seconds until the brightness of *recipe* is 'max_step' away from what it is at *now*. None when
        that is not before the next tick comes anyway. Changes nothing. """

        hue = (
            recipe.color_wheel and recipe.colour_key is not None and self._curve.color_wheel
            and self._curve_allows(recipe.colour_key)
        )
        if recipe.brightness_key is None and recipe.brightness_glide is None and not hue:
            return None

        wait = None
        if recipe.brightness_key is not None or recipe.brightness_glide is not None:
            def brightness_in(seconds: float) -> float:
                light_data = self._curve_light_data(recipe, self._curve_values(recipe, now + timedelta(seconds = seconds))[0])
                return light_data.get('brightness', light_data.get('value', 0))

            wait = lightwand_curve.first_change(brightness_in, 0.0, float(self._curve.interval), self._curve.max_step)
        if hue:
            # Colour wheel: no step round the wheel larger than _CURVE_HUE_STEP (a short morning)
            start = self._curve_hue_oklab(recipe, now)

            def hue_in(seconds: float) -> float:
                return ((self._curve_hue_oklab(recipe, now + timedelta(seconds = seconds)) - start + 180) % 360) - 180

            hue_wait = lightwand_curve.first_change(hue_in, 0.0, float(self._curve.interval), _CURVE_HUE_STEP)
            if hue_wait is not None:
                hue_wait = max(_CURVE_HUE_MIN_WAIT, hue_wait)
                wait = hue_wait if wait is None else min(wait, hue_wait)
            # Moves at color_speed (border zone, offsets): steps of at most _CURVE_MEET_STEP degrees
            meet_wait = self._curve_meeting_wait(recipe, now)
            if meet_wait is not None:
                wait = meet_wait if wait is None else min(wait, meet_wait)
        return None if wait is None else max(1, int(wait))

    def _curve_arm_extra(self) -> None:
        """ On a steep part of the curve the next tick comes early, so that no step in brightness is larger
        than 'max_step'. One timer, replaced with every command of the curve and stopped by any other. """

        self._cancel_timer(self._curve_extra_handler)
        self._curve_extra_handler = None
        recipe = self._curve_recipe
        if recipe is None or not recipe.ticks or self._curve.interval <= 0:
            return
        wait = self._curve_next_step(recipe, self._curve_now())
        if wait is not None:
            self._curve_extra_handler = self.ADapi.run_in(self._curve_tick, wait)

    def _curve_tick(self, **kwargs) -> None:
        """ The tick of a light on the circadian curve: makes the look of the last command again for this
        moment and sends it when it has changed. It only refreshes the look. It does not decide on or off,
        does not look at mode, lux or conditions, and does nothing when the light is off, locked by hand
        or when its last command was not from the curve. """

        recipe = self._curve_recipe
        if recipe is None:
            return
        if self.manual_override:
            # Locked by hand: the look is left alone. The next command after the lock makes a new recipe
            self._curve_recipe = None
            return
        if not recipe.ticks or self.is_on is not True or self.is_turned_on_by_automation is not True:
            return
        if self._watch_by_hand and self._curve_by_hand_pending():
            # The light shows something set by hand that has not settled yet: it is not overwritten
            return
        if any(self.ADapi.timer_running(handler) for handler in self.pending_command_handlers):
            # Part of the last command is still to be sent (the next attribute of an IKEA light, a random
            # delay). A new command would cancel it: the tick comes back when it is out
            self._cancel_timer(self._curve_extra_handler)
            self._curve_extra_handler = self.ADapi.run_in(self._curve_tick, 5)
            return

        now = self._curve_now()
        values, hold, store = self._curve_values(recipe, now)
        light_data = self._curve_light_data(recipe, values)
        refreshed = replace(recipe, hold = hold, anchor = store)
        if not light_data or _same_look(light_data, self.current_light_data):
            # Nothing to send (also when the light was swapped for a plug: that can show nothing of the
            # curve). The recipe is kept as it is now (it may have left the night hold) and the early tick
            # is set again
            self._curve_store(refreshed)
            return

        # The transition ends before the next tick comes
        transition = self._curve.tick_transition
        wait = self._curve_next_step(refreshed, now)
        if wait is not None:
            transition = min(transition, wait)
        if recipe.color_wheel:
            # The steps of the meeting, the last one too, go at the pace of the meeting
            pace = self._curve_meeting_pace(refreshed, now)
            if pace is not None:
                transition = min(transition, pace)
        if recipe.color_wheel and recipe.hold and not hold:
            # The day starts: from the end colour of the path to the start colour, slowly
            transition = self._curve.join_transition
        if transition > 0 and not self._zwave_value:
            light_data['transition'] = transition

        sent = self.current_light_data
        changed = {key for key in set(light_data) | set(sent) if key != 'transition' and light_data.get(key) != sent.get(key)}
        brightness_changed = bool(changed & _BRIGHTNESS_KEYS)
        if brightness_changed != bool(changed - _BRIGHTNESS_KEYS):
            # Lights that take one attribute group per command (IKEA) get only the group that changed
            self._curve_only = 'brightness' if brightness_changed else 'colour'
        try:
            self._apply(Target(
                action = 'on',
                light_data = light_data,
                curve = refreshed,
                # A tick that only changes the colour leaves the brightness where the automation has it
                automation_set = True if self.automation_set and not brightness_changed else None
            ))
            # What the light reports next is the answer to this tick, not a change by hand
            self._curve_last_tick = {
                'until': now + timedelta(seconds = transition + 2),
                'before': {key: value for key, value in sent.items() if key in _COLOUR_KEYS},
                'after': {key: value for key, value in light_data.items() if key in _COLOUR_KEYS},
            }
        finally:
            self._curve_only = None

    def _curve_explains(self, shown: dict, reported_at: datetime) -> bool:
        """ True when the colour a light shows is the answer to the last tick of the circadian curve, not a
        change by hand:
        - it was reported while the transition of the tick ran (plus the 2 s the brightness check waits), or
        - it lies between the colour before the tick and the colour the tick sent: a lamp that reports late,
          or that stopped short of what was sent (the end of its range), or
        - the tick sent a colour temperature and the light reports an xy near the blackbody curve between
          the two.
        *shown*: everything the light reported. Changes nothing. """

        last = self._curve_last_tick
        if last is None or self._curve_recipe is None:
            return False
        if reported_at <= last['until']:
            return True
        for key, after in last['after'].items():
            before = last['before'].get(key, after)
            reported = shown.get(key)
            if reported is not None and _look_between(key, reported, before, after):
                return True
            try:
                if key in ('color_temp_kelvin', 'kelvin'):
                    kelvin = (float(before), float(after))
                elif key == 'color_temp':
                    kelvin = (1000000 / float(before), 1000000 / float(after))
                else:
                    continue
                xy = shown.get('xy_color')
                if xy is None and isinstance(shown.get('color'), dict) and 'x' in shown['color'] and 'y' in shown['color']:
                    xy = (shown['color']['x'], shown['color']['y'])
                if xy is None:
                    continue
                ends = (lightwand_curve.kelvin_to_xy(kelvin[0]), lightwand_curve.kelvin_to_xy(kelvin[1]))
                if all(
                    min(a, b) - _CURVE_BLACKBODY_TOLERANCE <= float(value) <= max(a, b) + _CURVE_BLACKBODY_TOLERANCE
                    for value, a, b in zip(xy, ends[0], ends[1])
                ):
                    return True
            except (TypeError, ValueError, ZeroDivisionError):
                continue
        return False

    def _curve_by_hand_pending(self) -> bool:
        """ Before a tick is sent, with take_manual_control: True when the light shows a brightness set by
        hand, or has reported a colour / effect that is not Lightwand's own and still waits for settle_time.
        The tick is then not sent: the change becomes a manual override when it is still there. """

        if self._held_by_hand():
            return True
        pending, previous = self._remember_pending, self._remember_last_look
        if pending is None or previous is None or self._look_serial != self._cmd_serial:
            return False
        look, shown = pending['look'], pending.get('shown') or {}
        changed = {
            key for key in (set(previous) | set(look)) - {'brightness'}
            if not _look_value_equal(key, previous.get(key), look.get(key))
        }
        if not changed:
            return False
        explained = _command_shows(self.current_light_data, shown)
        if 'colour' not in explained and self._curve_explains(shown, self._curve_now()):
            explained = explained | {'colour'}
        return any(('effect' if key == 'effect' else 'colour') not in explained for key in changed)

    def _apply(self, target: Target) -> None:
        """ Carries out a Target. The only place where a decision sends commands, starts a dim and
        stores what was decided. The order of the steps is the order they have always had.
        A Target with an error is carried out as far as it was decided, then the error is raised. """

        if target.motion is not None:
            self.motion = target.motion
        if target.were_motion is not None:
            self.wereMotion = target.were_motion
        if target.conditions is not None:
            self.current_OnCondition = target.conditions.on
            if target.conditions.keep_on is not None:
                self.current_keep_on_Condition = target.conditions.keep_on
            if target.conditions.lux is not None:
                self.current_LuxCondition = target.conditions.lux
        if target.lightmode is not None:
            self.lightmode = target.lightmode
        if target.adjust_active is not None:
            self.adjust_active = False      # True is stored below, when the command is out

        action = target.action
        if action == 'leave':
            if target.stop_dim:
                self._stop_dim_by_one()
            if target.adaptive_off:
                self.setAdaptiveLightingOff()
                if self._al_controls:
                    self._al_controls = False
                    self._look_serial = -1      # the last look Adaptive Lighting gave is not a change by hand

        elif action == 'off':
            self._al_controls = False
            if target.adaptive_off:
                self.setAdaptiveLightingOff()
            already_off = self.is_on is False and self.is_turned_on_by_automation is not True
            self.turn_off_lights()
            if already_off and target.conditions is not None and target.conditions.lux is not None:
                # A decision to turn off a light that is already off: nothing is sent, so no report will
                # confirm it. It counts as done, so a turn on by hand after it is seen as by hand and the
                # next evaluation with the same conditions does not turn the light off again.
                # (Only decisions that store all their conditions: the next evaluation compares with them.)
                self.automation_set = True

        elif action == 'on':
            self._al_controls = False
            if target.adaptive_off:
                self.setAdaptiveLightingOff()
            if target.adjust_args is not None:
                self.adjust_args = target.adjust_args
            if target.stop_dim:
                self._stop_dim_by_one()
            if target.warn_once is not None:
                self._warn_once(*target.warn_once)
            if target.dim is not None:
                self._start_dim(target.dim)
            if target.error is None:
                self._note_replay(target)
                self.turn_on_lights(light_data = target.light_data)

        elif action == 'adaptive':
            # Adaptive Lighting changes the look from here on: that is not a change by hand
            self._al_controls = True
            self._al_settings = target.adaptive_settings
            self.turn_on_lights()
            if target.warn_once is not None:
                self._warn_once(*target.warn_once)
            if target.adaptive_settings is not None:
                self.setAdaptiveLightingOn()
                self.ADapi.call_service(
                    'adaptive_lighting/change_switch_settings',
                    **target.adaptive_settings
                )

        elif action == 'max':
            self._al_controls = False
            self.turn_on_lights_at_max()

        elif action == 'adjust_wait':
            self.adjust_args = target.adjust_args

        elif action == 'reenter_mode':
            self.setLightMode(lightmode = target.reenter_lightmode)

        if self._curve is not None and action not in ('none', 'reenter_mode'):
            # The recipe of an 'on' from the circadian curve is kept for the ticks; any other command ends it
            self._curve_last_tick = None
            self._curve_store(target.curve if action == 'on' and target.error is None else None)

        if target.error is None:
            self._once_note_command(target)
        if target.error is not None:
            raise target.error
        if target.warning is not None:
            self.ADapi.log(target.warning, level = 'WARNING')
        if target.automation_set is not None:
            self.automation_set = target.automation_set
        if target.adjust_active:
            self.adjust_active = True

    def getLightAutomationData(self, automations: List[Automation]) -> Tuple[LightProperties, int]:
        """ Resolve the Automation that is active at the current moment and
        return a copy of that Automation together with the brightness
        that should be applied. """

        try:
            target_num = self.find_time(automations = automations)
        except TypeError:
            return None, 0

        target: LightProperties = automations[target_num].light_properties

        if self._curve is not None and target.state == 'circadian':
            # The entry follows the circadian curve: the brightness it gives now
            return target, self._curve_brightness_now(automations, target_num)

        if target.light_data is None:
            return target, 0

        dim_brightness = self.findBrightnessWhenDimRate(automations=automations,
                                                        target_num=target_num,
                                                        force_change = True,
                                                        start_dimming = False)

        if target.brightness is not None:
            if dim_brightness > 0:
                target_copy: LightProperties = copy.deepcopy(target)
                target_copy.brightness = dim_brightness
                return target_copy, dim_brightness

            return target, int(target.brightness)

        return target, 0

    def findBrightnessWhenDimRate(self,
                                  automations: List[Automation],
                                  target_num: int,
                                  force_change = False,
                                  start_dimming = True) -> int:
        """ Interpolate a single-step dimming value.
        With start_dimming=False it only reads the value and has no side effects. """

        # TODO: Add check if force_change and also if motion/turn up lights. else only start dimrate
        if start_dimming:
            self._stop_dim_by_one()

        brightness, plan, warning = self._dim_step(automations, target_num, force_change)
        if warning is not None:
            self._warn_once(*warning)
        if start_dimming and plan is not None:
            self._start_dim(plan)
        return brightness

    def _dim_step(self, automations: List[Automation], target_num: int, force_change = False) -> Tuple[int, Optional[DimPlan], Optional[Tuple[str, str]]]:
        """ For an entry with 'dimrate': (brightness now, the dim to run from now, a WARNING to log once).
        Brightness 0: the entry is not dimming now. Changes nothing. """

        if automations[target_num].dimrate is None:
            return 0, None, None

        if automations[target_num].light_properties.brightness is None:
            # A sun relative time is named as written in the YAML (its clock time is new every day)
            time_text = self._sun_texts.get(automations[target_num].time, automations[target_num].time)
            return 0, None, (f"dimrate_{time_text}",
                f"dimrate for {self.lights[0]} at {time_text} needs a brightness in light_data. Dimming is skipped."
            )

        stoptime = automations[target_num + 1].time if target_num + 1 < len(automations) else '23:59:59'
        if self.ADapi.now_is_between(
            automations[target_num].time, stoptime
        ):
            current = automations[target_num]
            target = current.light_properties.brightness
            set_brightness = self.brightness
            decrease_brightness = set_brightness > target
            now_notAware = self.ADapi.datetime()

            if force_change or set_brightness == 0:
                time_date = self.ADapi.parse_datetime(
                    automations[target_num].time, today=True
                )
                minutes_elapsed = math.floor(
                    ((now_notAware - time_date).total_seconds()) / 60
                )

                # Brightness of the previous light data.
                prev = automations[target_num - 1] if target_num > 0 else None
                if prev is None or prev.light_properties.light_data is None or current.light_properties.light_data is None:
                    return 0, None, None

                original = prev.light_properties.brightness
                if original is None:
                    return 0, None, None

                decrease_brightness = original > target
                step = math.floor(minutes_elapsed / current.dimrate)
                if decrease_brightness:
                    set_brightness = math.ceil(original - step)
                else:
                    set_brightness = math.ceil(original + step)

            if decrease_brightness:
                if set_brightness < target:
                    return target, None, None
            else:
                if set_brightness > target:
                    return target, None, None

            return set_brightness, DimPlan(decrease = decrease_brightness, target = target, dimrate = current.dimrate, now = now_notAware), None

        return 0, None, None

    def _start_dim(self, plan: DimPlan) -> None:
        """ Starts the timer that changes the brightness by one every 'dimrate' minutes. """

        runtime = plan.now + timedelta(minutes=int(plan.dimrate))
        self.dimHandler = self.ADapi.run_every(
            self._decrease_brightness_by_one if plan.decrease else self._increase_brightness_by_one,
            runtime,
            plan.dimrate * 60,
            targetBrightness=plan.target,
        )

    def _decrease_brightness_by_one(self, **kwargs) -> None:

        targetBrightness = kwargs['targetBrightness']
        if 'brightness' in self.current_light_data and not self.manual_override:
            if self._held_by_hand():
                return
            if self.current_light_data['brightness'] > targetBrightness:
                light_data = copy.deepcopy(self.current_light_data)
                diff = abs(self.brightness - light_data['brightness'])
                if diff < 3 :
                    light_data['brightness'] -= 1
                else:
                    light_data['brightness'] = self.brightness - 1
                self._send_dim_step(light_data)
                return
        self._stop_dim_by_one()

    def _increase_brightness_by_one(self, **kwargs) -> None:

        targetBrightness = kwargs['targetBrightness']
        if 'brightness' in self.current_light_data and not self.manual_override:
            if self._held_by_hand():
                return
            if self.current_light_data['brightness'] < targetBrightness:
                light_data = copy.deepcopy(self.current_light_data)
                diff = abs(light_data['brightness'] - self.brightness)
                if diff < 3 :
                    light_data['brightness'] += 1
                else:
                    light_data['brightness'] = self.brightness + 1
                self._send_dim_step(light_data)
                return
        self._stop_dim_by_one()

    def _send_dim_step(self, light_data: dict) -> None:
        """ One step of a dim. While an effect runs only the brightness is sent: the effect would start again
        with every step. *light_data* is the whole look, and is stored as the last command. A light that is
        not on, or that has a command that is not sent yet, gets all of it. """

        self._dim_brightness_only = (
            light_data.get('effect') not in _NO_EFFECT and self.is_on is True
            and not any(self.ADapi.timer_running(handler) for handler in self.pending_command_handlers)
        )
        try:
            self.turn_on_lights(light_data = light_data)
        finally:
            self._dim_brightness_only = False

    def _dim_part(self, light_data: dict) -> dict:
        """ What turn_on_lights sends of *light_data*: all of it, or the brightness of a dim step. """

        if not self._dim_brightness_only:
            return light_data
        return {key: value for key, value in light_data.items() if key in ('brightness', 'transition')}

    def _stop_dim_by_one(self) -> None:

        cancel_timer_handler(ADapi = self.ADapi, handler = self.dimHandler)
        self.dimHandler = None

    def BrightnessUpdated(self, entity, attribute, old, new, kwargs) -> None:
        """ Updates brightness in light to check when motion if motionlight is brighter/dimmer than light is now. """

        try:
            self.brightness = int(new)
        except TypeError:
            self.brightness = 0

        cancel_timer_handler(ADapi = self.ADapi, handler = self.check_brightness_value_handler)
        self.check_brightness_value_handler = self.ADapi.run_in(self._check_brightness_value, self.transition_time + 2)

    def _check_brightness_value(self, **kwargs):
        """Correct brightness if the desired value is ±1."""

        current_brightness = self.current_light_data.get('brightness')
        if current_brightness is not None and self.brightness >= 0:
            diff = abs(self.brightness - current_brightness)

            # Handle the ±1 case
            if diff < 2 and not self.automation_set:
                self.automation_set = True
            if diff == 1:
                self._correct_brightness_value(
                    oldBrightness=current_brightness,
                    newBrightness=self.brightness,
                )
        # A change of more than ±10 is a manual override when it is still there after settle_time
        if self.take_manual_control and self._brightness_by_hand():
            self._look_candidate_start()

    # ---- Manual control: changes by hand
    def _end_manual_override(self, reason: str, resend: bool = False) -> None:
        """ Ends a manual override. Nothing to do when there is none.
        *resend*: the automation takes the light back (new mode, reset). The light does not show the last
        command any more, so that command is forgotten and the next one is sent also when it is the same. """

        if self.manual_override:
            self.ADapi.log(f"Manual Override ended for {self.lights[0]}: {reason}", level = 'INFO')
            if resend:
                self.current_light_data = {}
            # Circadian curve: the next command after the lock makes a new recipe, no tick before it
            self._curve_recipe = None
        self.manual_override = False
        self._lock_kind = None
        self._manual_look = None

    def _by_hand_ignored(self) -> bool:
        """ True while nothing counts as changed by hand: commands that were decided have not been sent
        yet (the steps of an IKEA light, random_turn_on_delay), or the active state is 'manual'. """

        for handler in self.pending_command_handlers:
            if self.ADapi.timer_running(handler):
                return True
        try:
            return self.is_manual(motion = self.motion)
        except Exception:
            return False

    def _brightness_by_hand(self) -> bool:
        """ True when the light shows a brightness Lightwand did not ask for: more than the threshold from
        the commanded brightness, after the light had followed that command (automation_set: the light
        showed the commanded brightness when its last report was checked).
        Look lock: any other brightness than the manual look, which then follows it.
        Never for a light that is off or unavailable (it reports no brightness, stored as 0) or a
        Z-Wave style light. """

        if not self.take_manual_control or self._zwave_value or self.brightness <= 0:
            return False
        if not self.automation_set:
            return False
        if self.manual_override and self._lock_kind == 'look':
            known = self._manual_look.get('brightness') if self._manual_look else None
            if known is not None:
                return abs(self.brightness - known) > 1
        commanded = self.current_light_data.get('brightness')
        return commanded is not None and abs(self.brightness - commanded) > _MANUAL_BRIGHTNESS_THRESHOLD

    def _held_by_hand(self) -> bool:
        """ Before a dim step is sent: True when the light shows a brightness set by hand. The step is
        then not sent, and the change becomes a manual override when it is still there after
        settle_time. (A verify resend only happens for a command the light never followed, so there is
        no brightness set by hand to protect there.) """

        if not self.take_manual_control or not self._brightness_by_hand():
            return False
        self._look_candidate_start()
        return True

    def _look_candidate_start(self) -> None:
        """ The light shows a brightness set by hand. It only counts when it is still there after
        settle_time (a dimmer wobbles, a bulb reports values on its way) and Lightwand has sent nothing
        in between. The same value again keeps the running wait. """

        candidate = self._look_candidate
        if candidate is not None:
            if (
                candidate['brightness'] == self.brightness and candidate['serial'] == self._cmd_serial
                and self.ADapi.timer_running(candidate['timer'])
            ):
                return
            cancel_timer_handler(ADapi = self.ADapi, handler = candidate['timer'])
        self._look_candidate = {'brightness': self.brightness, 'serial': self._cmd_serial, 'timer': None}
        if self.settle_time <= 0:
            self._look_candidate_settled()
            return
        self._look_candidate['timer'] = self.ADapi.run_in(self._look_candidate_settled, self.settle_time)

    def _look_candidate_settled(self, **kwargs) -> None:
        """ settle_time after a brightness set by hand was seen: a manual override when the light still
        shows it, is on, and no command was sent since. """

        candidate = self._look_candidate
        self._look_candidate = None
        if (
            candidate is None or candidate['serial'] != self._cmd_serial
            or candidate['brightness'] != self.brightness or self.is_on is False
        ):
            return
        if self.manual_override and self._lock_kind != 'look':
            return      # everything is locked: there is no look to keep
        if not self._brightness_by_hand() or self._by_hand_ignored():
            return
        if self._look_back_at_automation(self.brightness):
            return      # dimmed back to what the automation gives: the look lock has ended
        self._look_by_hand(dict(self._manual_look or {}, brightness = self.brightness))
        self.ADapi.log(f"Manual Override detected for {self.lights[0]} with new brightness {self.brightness}", level = 'INFO')

    def _automation_target_now(self) -> Optional[Target]:
        """ What the automation would do with the light now if it was not locked: the 'on' Target for the
        mode of the room and for motion as they are. None when it would not turn the light on with
        light_data. Changes nothing. """

        mode = self._requested_mode if self._requested_mode is not None else self.lightmode
        target = None
        if self.motion:
            target = self._resolve_motion_target(mode, True)
            if target.action == 'reenter_mode':
                mode, target = target.reenter_lightmode, None
            elif target.action == 'none' and target.error is None:
                target = None       # motion does not steer the light: its mode does
        if target is None:
            target = self._resolve_mode_target(mode, True)
        if target.error is not None or target.action != 'on' or not target.light_data:
            return None
        return target

    def _look_back_at_automation(self, brightness) -> bool:
        """ Look lock: the light has settled at *brightness*. When that is within the threshold of the
        brightness the automation would send now, and every colour / effect that was set by hand is back
        at what the automation would send for it (within _LOOK_TOLERANCE; what the automation does not
        write is not compared), the light is back at the automation's look: the look lock ends. No command
        is sent for it; the automation goes on from its next event or tick. Returns True when it ended.
        Never for a lock on everything, or a light that is off. """

        if not self.manual_override or self._lock_kind != 'look' or self.is_on is False:
            return False
        try:
            brightness = int(brightness)
        except (TypeError, ValueError):
            return False
        if brightness <= 0:
            return False
        target = self._automation_target_now()
        if target is None:
            return False
        wanted = target.light_data.get('brightness')
        if wanted is None or abs(brightness - wanted) > _MANUAL_BRIGHTNESS_THRESHOLD:
            return False
        shown = self._remember_last_look or {}
        reported = self._look_to_send(copy.deepcopy(target.light_data))     # as the light reports it
        for key, value in (self._manual_look or {}).items():
            if key == 'brightness' or key not in reported:
                continue
            # The colour as the light last showed it, else as it was set by hand
            if not _look_value_equal(key, shown.get(key, value), reported[key]):
                return False
        self._end_manual_override("back at the automation's look")
        # The light shows this look, within the tolerances: what it reports next is not a change by hand
        self.current_light_data = copy.deepcopy(target.light_data)
        if self._curve is not None:
            self._curve_store(target.curve)
        return True

    def _look_by_hand(self, manual_look: dict) -> None:
        """ The look of the light was changed by hand: the look is locked (a lock on everything stays as
        it is) and *manual_look* is what motion sends when it turns the light on again. """

        self._manual_look = manual_look
        if not self.manual_override:
            self.manual_override = True
            self._lock_kind = 'look'

    def _look_settled_by_hand(self, previous: dict, look: dict, shown: dict, commanded_since: bool) -> None:
        """ take_manual_control: the light has shown *look* for settle_time, *previous* is the settled look
        before it. A colour or effect was set by hand when it differs from the previous settled look and
        Lightwand's own command does not explain it: no command was sent since the previous look
        (*commanded_since*), and the light does not show what the last command asked for (*shown*, within
        _LOOK_TOLERANCE). A value the light only repeats, like the last effect Zigbee2MQTT set, is not a
        change. Brightness has its own rule (_brightness_by_hand).
        The manual look gets the brightness of the look plus the colour / effect keys set by hand. """

        changed = {
            key for key in (set(previous) | set(look)) - {'brightness'}
            if not _look_value_equal(key, previous.get(key), look.get(key))
        }
        if not changed:
            return
        explained = {'colour', 'effect'} if commanded_since else _command_shows(self.current_light_data, shown)
        if 'colour' not in explained and self._curve_recipe is not None:
            # A tick of the circadian curve is Lightwand's own command, also while its transition runs.
            # The look was first reported settle_time ago
            if self._curve_explains(shown, self._curve_now() - timedelta(seconds = self.settle_time)):
                explained = explained | {'colour'}
        by_hand = {key for key in changed if ('effect' if key == 'effect' else 'colour') not in explained}
        if 'look_compare' not in self._warned_once:
            # Once per light: what a look check looks like, to tune _LOOK_TOLERANCE from a live log
            self._warned_once.add('look_compare')
            self.ADapi.log(f"Look of {self.lights[0]} compared. Previous: {previous}. Now: {look}. Last command{' (sent since the previous look)' if commanded_since else ''}: {self.current_light_data}. Changed: {sorted(changed)}. By hand: {sorted(by_hand)}") ###
        if not by_hand or self.is_on is False or self._al_controls:
            return
        if self.manual_override and self._lock_kind != 'look':
            return      # everything is locked: there is no look to keep
        if self._by_hand_ignored():
            return
        manual_look = _look_apply(self._manual_look or {}, look, by_hand)
        if 'brightness' in look:
            manual_look['brightness'] = look['brightness']
        self._look_by_hand(manual_look)
        self.ADapi.log(
            f"Manual Override detected for {self.lights[0]}: look changed by hand {sorted(k for k in by_hand if k in look) or sorted(by_hand)}",
            level = 'INFO'
        )

    def _on_off_by_hand(self, on: bool) -> None:
        """ The light went on / off without a command. Against what the automation wants it is a change by
        hand, back to what the automation wants ends a manual override. Home Assistant lights are only
        reported after settle_time (the listener's duration); MQTT lights wait for it here. """

        if on != self.is_turned_on_by_automation:
            if not (self.take_manual_control or (self._hold_off_by_hand and not on)):
                return
        elif not self.manual_override or self._lock_kind == 'look':
            return
        if self._on_off_is_settled or self.settle_time <= 0:
            self._on_off_settled(on)
            return
        candidate = self._onoff_candidate
        if candidate is not None:
            if (
                candidate['on'] == on and candidate['serial'] == self._cmd_serial
                and self.ADapi.timer_running(candidate['timer'])
            ):
                return
            cancel_timer_handler(ADapi = self.ADapi, handler = candidate['timer'])
        self._onoff_candidate = {
            'on': on,
            'serial': self._cmd_serial,
            'timer': self.ADapi.run_in(self._on_off_candidate_settled, self.settle_time),
        }

    def _on_off_candidate_settled(self, **kwargs) -> None:
        """ settle_time after an MQTT light went on / off without a command: it counts when the light is
        still in that state and no command was sent since. """

        candidate = self._onoff_candidate
        self._onoff_candidate = None
        if candidate is None or candidate['serial'] != self._cmd_serial or self.is_on is not candidate['on']:
            return
        self._on_off_settled(candidate['on'])

    def _on_off_settled(self, on: bool) -> None:
        """ The light is on / off (stable for settle_time) without a command.
        Against the automation: manual override, everything is locked (also a light whose look was
        locked). With take_manual_control in both directions, in a bedroom without it only for a light
        turned off. Never on an active 'adjust' entry or while the active state is 'manual'.
        Back to what the automation wants: ends a manual override that was set by turning it on / off.
        A look that was locked before that stays locked. """

        if self.is_turned_on_by_automation is None:
            return
        turned = f"turned {'on' if on else 'off'} by hand"
        if on != self.is_turned_on_by_automation:
            if (self.manual_override and self._lock_kind != 'look') or self.adjust_active:
                return
            if not (self.take_manual_control or (self._hold_off_by_hand and not on)):
                return
            if self._by_hand_ignored():
                return
            self.manual_override = True
            self._lock_kind = 'full'
            self.ADapi.log(f"Manual Override detected for {self.lights[0]}: {turned}", level = 'INFO')
        elif self.manual_override and self._lock_kind != 'look':
            if self._manual_look:
                # The look that was set by hand before the light was turned off / on stays locked,
                # unless the light came on at the look the automation gives
                self._lock_kind = 'look'
                if not (on and self._look_back_at_automation(self.brightness)):
                    self.ADapi.log(f"{self.lights[0]} {turned}: the look set by hand stays locked", level = 'DEBUG')
            else:
                self._end_manual_override(turned)

    def _correct_brightness_value(self, oldBrightness: int, newBrightness: int) -> None:
        """ Correct brightness in the internal automation structures."""

        if self.dimHandler is not None:
            # ±1 during dim steps is the dimming itself, not the configured value
            return
        if self.manual_override:
            # The light shows what was set by hand, not a configured value
            return
        if self._curve_recipe is not None and (
            self._curve_recipe.brightness_key is not None or self._curve_recipe.brightness_glide is not None
        ):
            # The brightness came from the circadian curve, not from a configured value
            return

        if self.automations:
            for automation in self.automations_original:
                if automation.light_properties.brightness == oldBrightness:
                    if automation.dimrate is not None:
                        continue
                    automation.light_properties.brightness = newBrightness

        if self.motionlight:
            if isinstance(self.motionlight, List):
                motions = self.motions_original
                for automation in motions:
                    if automation.light_properties.brightness == oldBrightness:
                        if automation.dimrate is not None:
                            continue
                        automation.light_properties.brightness = newBrightness
            elif isinstance(self.motionlight, LightProperties):
                if self.motionlight.brightness == oldBrightness:
                    self.motionlight.brightness = newBrightness

        for mode in self.light_modes:
            if mode.automations:
                for automation in mode.original_automations:
                    if automation.light_properties.brightness == oldBrightness:
                        if automation.dimrate is not None:
                            continue
                        automation.light_properties.brightness = newBrightness
            if mode.motionlights:
                if isinstance(mode.motionlights, List):
                    motions = mode.original_motionlights
                    for automation in motions:
                        if automation.light_properties.brightness == oldBrightness:
                            if automation.dimrate is not None:
                                continue
                            automation.light_properties.brightness = newBrightness
                elif isinstance(mode.motionlights, LightProperties):
                    if mode.motionlights.brightness == oldBrightness:
                        mode.motionlights.brightness = newBrightness

    def setAdaptiveLightingOn(self) -> None:
        """ Lets Adaptive lighting control the brightness (its manual control off). """

        if self.adaptive_switch is not None:
            self.ADapi.call_service('adaptive_lighting/set_manual_control',
                entity_id = self.adaptive_switch,
                manual_control = False,
                namespace = self.HASS_namespace
            )
        else:
            self.ADapi.log(
                f"Adaptive lighting switch not defined in configuration. Define switch with: 'adaptive_switch'",
                level = 'WARNING'
            )

    def setAdaptiveLightingOff(self) -> None:
        """ Takes the brightness control back from Adaptive lighting (its manual control on). """

        if self.adaptive_switch is not None:
            self.ADapi.call_service('adaptive_lighting/set_manual_control',
                entity_id = self.adaptive_switch,
                manual_control = True,
                namespace = self.HASS_namespace
            )
        else:
            self.ADapi.log(
                f"Adaptive lighting switch not defined in configuration. Define switch with: 'adaptive_switch'",
                level = 'WARNING'
            )

    def _has_adjust_state(self) -> bool:
        """ True when any entry or mode of the light has 'state: adjust'. """

        def has(entries) -> bool:
            if isinstance(entries, List):
                return any(isinstance(a, Automation) and a.state == 'adjust' for a in entries)
            return isinstance(entries, LightProperties) and entries.state == 'adjust'

        if has(self.automations) or has(self.motionlight):
            return True
        return any(
            has(mode.automations) or has(mode.light_properties) or has(mode.motionlights)
            for mode in self.light_modes
        )

    def _adjust_on_now(self, entity, attribute, old, new, kwargs) -> None:
        """ Home Assistant light with a 'state: adjust' entry: on / off as soon as it is reported, without
        settle_time. A turn on by hand gets the level of the entry at once, so a brightness set by hand right
        after it is not overwritten later: it is then a change by hand like on any other light. """

        if new != 'on':
            if new == 'off':
                self._adjust_on_handled = False
            return
        if old != 'off' or self.is_on is True:
            return
        on_command_pending = self.is_turned_on_by_automation is True and not self.automation_set
        if not self.adjust_active or on_command_pending or self.manual_override:
            return
        self.is_on = True
        self._adjust_on_handled = True
        automations, light_properties = self.adjust_args or (None, None)
        self.current_light_data = {}
        self.setLightAutomation(automations = automations, light_properties = light_properties, force_change = True)

    def update_isOn_lights(self, entity, attribute, old, new, kwargs) -> None:
        """ Updates isON state for light for checks and persistent storage when restarting Home Assistant. """

        if (
            self._curve is not None and self._curve_colour_modes is None
            and new not in ('unavailable', 'unknown') and self.lights[0].startswith('light.')
        ):
            # Circadian curve: the colour modes were not there when the light was built
            self._curve_read_colour_modes()

        if old in ('unavailable', 'unknown') or new in ('unavailable', 'unknown'):
            return

        self.is_on = new == 'on'
        old_on_status = old == 'on'
        self.ADapi.run_in(self._check_if_turned_on_manually, 1, old_on_status = old_on_status)

    def _check_if_turned_on_manually(self, **kwargs):

        old_on_status = kwargs['old_on_status']

        if self._adjust_on_handled and self.is_on and not old_on_status:
            # State 'adjust': the level for this turn on by hand was sent when it was reported
            self._adjust_on_handled = False
            return

        on_command_pending = self.is_turned_on_by_automation is True and not self.automation_set
        if (
            self.adjust_active and self.is_on and not old_on_status
            and not on_command_pending and not self.manual_override
        ):
            # State 'adjust': a light turned on by hand gets the automation's level now.
            # Not a manual override.
            automations, light_properties = self.adjust_args or (None, None)
            self.current_light_data = {}
            self.setLightAutomation(automations = automations, light_properties = light_properties, force_change = True)
            return

        if self.is_turned_on_by_automation is None:
            return

        if not self.automation_set:
            if (
                self.is_turned_on_by_automation and self.is_on
                and (not self.dimmable_light or 'brightness' not in self.current_light_data)
            ):
                self.automation_set = True
                return
            elif self.is_turned_on_by_automation is False and not self.is_on:
                self.automation_set = True
            return

        # New is on, was off
        if self.is_on:
            if not old_on_status:
                self._on_off_by_hand(True)
        # New is off, was on
        elif old_on_status:
            self._on_off_by_hand(False)

    def turn_on_lights(self, light_data: dict = None, force: bool = False) -> None:
        """ Turns all lights in ``self.lights`` on with the supplied *light_data*. """

        light_data = copy.deepcopy(light_data) if light_data else {}
        if self._check_update_light_with_new_data(light_data=light_data, force=force):
            self._cancel_pending_commands()
            self.on_commands_sent += 1
            if not force:
                self.verify_retries = 0
            self.current_light_data = copy.deepcopy(light_data)
            self.is_turned_on_by_automation = True
            self.automation_set = False
            self._cmd_serial += 1
            self._remember_own_command(light_data)
            self.transition_time = light_data.get('transition', 0)

            send_data = self._dim_part(self.current_light_data)
            if self.random_turn_on_delay == 0:
                for light in self.lights:
                    self._send(light, send_data)
            else:
                for light in self.lights:
                    self.pending_command_handlers.append(self.ADapi.run_in(
                        self.turn_on_lights_with_delay,
                        delay=0,
                        random_start=0,
                        random_end=self.random_turn_on_delay,
                        light=light,
                        light_data=send_data,
                    ))
            if self.verify_if_executed:
                cancel_timer_handler(ADapi = self.ADapi, handler = self.check_if_on_executed_handler)
                self.check_if_on_executed_handler = self.ADapi.run_in(self._check_if_on_executed, self._verify_delay())
        elif not light_data and not self.automation_set:
            if self.is_on is True and self.is_turned_on_by_automation is True:
                self.automation_set = True


    def turn_on_lights_with_delay(self, **kwargs) -> None:
        """ Turns on lights with random delay. """

        self._remember_own_command(kwargs['light_data'])
        self._send(kwargs['light'], kwargs['light_data'])

    def turn_on_lights_at_max(self) -> None:
        """ Turns on lights with brightness 254. """

        self._cancel_pending_commands()
        self.is_turned_on_by_automation = True
        self.automation_set = False
        self._cmd_serial += 1
        self.adjust_active = False
        if self.has_adaptive_state:
            self.setAdaptiveLightingOff()

        self.current_light_data = {'brightness' : 254}
        self._remember_own_command(self.current_light_data)
        for light in self.lights:
            if light.startswith('light.'):
                if self.random_turn_on_delay == 0:
                    self._send(light, {'brightness': 254})
                else:
                    self.pending_command_handlers.append(
                        self.ADapi.run_in(self.turn_on_lights_with_delay, delay = 0,  random_start = 0, random_end = self.random_turn_on_delay, light = light, light_data = {'brightness': 254})
                    )
            elif light.startswith('switch.'):
                self._send(light, {})
        if self.verify_if_executed:
            cancel_timer_handler(ADapi = self.ADapi, handler = self.check_if_on_executed_handler)
            self.check_if_on_executed_handler = self.ADapi.run_in(self._check_if_on_executed, self._verify_delay())

    def turn_off_lights(self) -> None:
        """ Turns off lights.
        Also sends when the light is not confirmed on yet but an on-command is pending. """

        # The last command was an on: the light may be on although is_on (confirmed state, settles
        # for settle_time) still says off, so the off must be sent.
        on_command_pending = self.is_turned_on_by_automation is True
        self.is_turned_on_by_automation = False
        self.automation_set = False
        self._cmd_serial += 1
        self.adjust_active = False
        if self.is_on is not False or on_command_pending:
            self._cancel_pending_commands()
            self._stop_dim_by_one()
            if self.has_adaptive_state:
                self.setAdaptiveLightingOff()
            self.current_light_data = {}
        
            if self.random_turn_on_delay == 0:
                self.turn_off_lights_without_delay()
            else:
                for light in self.lights:
                    self.pending_command_handlers.append(
                        self.ADapi.run_in(self.turn_off_lights_with_delay, delay = 0,
                                                                           random_start = 0,
                                                                           random_end = self.random_turn_on_delay,
                                                                           light = light)
                    )
            self.brightness = 0
            if self.check_if_on_executed_handler:
                cancel_timer_handler(ADapi = self.ADapi, handler = self.check_if_on_executed_handler)
                self.check_if_on_executed_handler = None

    def turn_off_lights_without_delay(self) -> None:
        for light in self.lights:
            self._send_off(light)

    def turn_off_lights_with_delay(self, **kwargs) -> None:
        """ Turns off light with random delay """

        self._send_off(kwargs['light'])

    def _send(self, light: str, light_data: dict) -> None:
        """ Sends one turn on command to one light. """

        self.ADapi.turn_on(light, namespace = self.HASS_namespace, **light_data)

    def _send_off(self, light: str) -> None:
        """ Sends one turn off command to one light. """

        self.ADapi.turn_off(light, namespace = self.HASS_namespace)

    def _check_update_light_with_new_data(self, light_data: dict = None, force: bool = False) -> bool:
        """ True if the command must be sent: new data, light not confirmed on,
        or the last command was an off. *force* always sends (used when a verify found that
        the light did not follow the last command). """

        light_data = self._validate_light_data(light_data or {})
        return (
            force or
            self.current_light_data != light_data or
            self.is_on is not True or
            self.is_turned_on_by_automation is False
        )

    def _validate_light_data(self, data: dict) -> dict:
        if not isinstance(data, dict):
            self.ADapi.log(f"light_data must be a dict, got {type(data)!r} for {self.lights[0]} with data {data}", level = 'WARNING')
            raise TypeError
        return data

    def _verify_delay(self) -> int:
        """ Seconds to wait before checking that the light followed the last on-command. """

        return 17 + int(self.transition_time)

    def _check_if_on_executed(self, **kwargs) -> None:
        """ Check if light has received update. If the light did not follow, re-evaluate the mode
        and make sure the command really goes out again: the re-evaluation alone sends nothing
        when the data is unchanged and the light is on, so a light stuck at the wrong brightness
        was never corrected. """

        if not self.automation_set and not self.manual_override and self.dimHandler is None:
            if self.current_light_data:
                diff = 0
                if 'brightness' in self.current_light_data:
                    diff = abs(self.brightness - self.current_light_data['brightness'])
                if diff > 15 :
                    self.ADapi.log(f"Need to execute turn on {self.lights[0]} with brightness {self.brightness}. Light Data: {self.current_light_data}") ###
                    sent_before = self.on_commands_sent
                    if self.motion:
                        self.setMotion()
                    else:
                        self.setLightMode()
                    if self.on_commands_sent != sent_before:
                        return      # the re-evaluation sent a command itself
                    self._resend_current_command()
                else:
                    self.verify_retries = 0
            elif self.is_on is not True:
                self.ADapi.log(f"Need to execute turn on {self.lights[0]} without light_data.") ###
                if self.motion:
                    self.setMotion()
                else:
                    self.setLightMode()

    def _resend_current_command(self) -> None:
        """ Sends the last on-command again, at most 3 times per command. Does nothing when the
        re-evaluation has turned the light off, put it in manual/custom, or has no data. """

        if (
            self.is_turned_on_by_automation is not True
            or self.manual_override
            or not self.current_light_data
        ):
            return
        if self.verify_retries >= 3:
            self.ADapi.log(f"{self.lights[0]} did not follow the command after {self.verify_retries} resends. Giving up until next command.", level = 'WARNING')
            return
        self.verify_retries += 1
        self.ADapi.log(f"Resending command to {self.lights[0]} (try {self.verify_retries}/3): {self.current_light_data}") ###
        self.turn_on_lights(light_data = self.current_light_data, force = True)


class MQTTLight(Light):
    """ Child class for lights to control lights directly over MQTT """

    # Every message sets the on / off state at once: a change by hand waits for settle_time
    _on_off_is_settled: bool = False
    # Circadian curve: the colour temperature is sent in mired (Zigbee2MQTT keys)
    _curve_mired: bool = True

    def __init__(self, api, config: LightConfig, weather, mqtt_plugin):

        self.mqtt = mqtt_plugin
        self.MQTT_namespace = config.MQTT_namespace

        # Subscribed before the common setup, as the order has always been
        for light in config.lights:
            light_topic:str = light
            self.mqtt.mqtt_subscribe(light_topic, namespace = self.MQTT_namespace)
            self.mqtt.listen_event(self.light_event_MQTT, 'MQTT_MESSAGE',
                topic = light_topic,
                namespace = self.MQTT_namespace
            )

        super().__init__(api, config, weather)
        self._zwave_value = _is_zwave_topic(self.lights[0])

    def _look_to_send(self, look: dict) -> dict:
        """ Zigbee2MQTT turns a gradient round when it sets it on a Hue light, but not when it reports it. A
        reported gradient is sent in the opposite order, so the light shows it as it was. When Zigbee2MQTT
        stops doing that, _gradient_order_check finds out. """

        gradient = look.get('gradient')
        if not self._gradient_reversed or not isinstance(gradient, list):
            return look
        return {**look, 'gradient': gradient[::-1]}

    def _curve_allows(self, key: str) -> bool:
        """ Capability gate for what the circadian curve generates. A Zigbee2MQTT light gets 'brightness',
        'color_temp' and 'color' from the curve when the device list of Zigbee2MQTT says it has them
        (_curve_set_abilities) or, when the list does not answer for the light, after it has reported them.
        An on / off plug in a light list has none of them and gets a plain ON. A Z-Wave dimmer topic takes
        its value. """

        if key == 'value':
            return 'switch_multilevel' in self.lights[0]
        if key == 'brightness':
            return self.dimmable_light
        if key in ('color_temp', 'color'):
            return key in self._curve_reported
        return True

    def _curve_colour_known(self) -> bool:
        """ True once a brightness or a colour of the light is known (device list or reports): what is not
        known by then it does not have. """

        return self.dimmable_light or bool(self._curve_reported)

    def _curve_bridge_topic(self) -> Optional[str]:
        """ The first light of the list stands for all of them, as for changes by hand. """

        return None if _is_zwave_topic(self.lights[0]) else self.lights[0]

    def _curve_set_abilities(self, abilities) -> None:
        """ Circadian curve: what the device and group lists of Zigbee2MQTT say the light can do ('brightness',
        'color_temp', 'color'). It replaces what was known, so a device that is swapped follows Zigbee2MQTT,
        and the reports of the light add nothing to it. When it changes, a light that is on by the curve gets
        the look it can show now. None: the lists do not answer for this light; its reports tell. """

        self._curve_listed = abilities is not None
        if abilities is None:
            return
        dimmable = 'brightness' in abilities
        colours = set(abilities) - {'brightness'}
        if dimmable == self.dimmable_light and colours == self._curve_reported:
            return
        self.dimmable_light = dimmable
        self._curve_reported = colours
        # A tick only goes to a light that is on. When the last command is not confirmed yet, the catch-up
        # is made again with the report that the light is on
        self._curve_catch_up_waits = self._curve_recipe is not None and self.is_on is not True
        self._curve_catch_up()

    def _curve_note_report(self, payload: dict) -> None:
        """ Circadian curve: what the light shows it can do with this state payload. The first time it shows
        something new, a light that is on by the curve gets the rest of its look. Nothing is learned when the
        device list of Zigbee2MQTT answers for the light. """

        if self._curve_listed:
            if self._curve_catch_up_waits and payload.get('state') == 'ON':
                self._curve_catch_up_waits = False
                self._curve_catch_up()
            return
        found = set()
        color_mode = payload.get('color_mode')
        if payload.get('color_temp') is not None or color_mode == 'color_temp':
            found.add('color_temp')
        if payload.get('color') is not None or color_mode in ('xy', 'hs'):
            found.add('color')
        new = bool(found - self._curve_reported) or ('brightness' in payload and not self.dimmable_light)
        self._curve_reported |= found
        if new:
            self._curve_catch_up()

    def light_event_MQTT(self, event_name, data, **kwargs) -> None:
        """ Listens to updates to MQTT lights. """

        try:
            lux_data = json.loads(data['payload'])
        except Exception as e:
            return
        if not isinstance(lux_data, dict):
            return
        if self._curve is not None:
            self._curve_note_report(lux_data)
        if self.take_manual_control or self._hold_off_by_hand:
            # Changes by hand are read from the first light of the list only, as for Home Assistant lights
            topic = data.get('topic') if isinstance(data, dict) else None
            if topic is not None and topic != self.lights[0]:
                return

        if self._has_remember or self._watch_by_hand:
            if lux_data.get('state') == 'ON':
                self._remember_look(_remember_from_mqtt(lux_data), lux_data)
            elif lux_data.get('state') == 'OFF':
                self._remember_drop_pending()

        """ Get your X / Y color from setting RGB light.
            Uncomment the if and log lines below """
        #if 'color' in lux_data:
        #    self.ADapi.log(f"{data['topic']} Color in lux: {lux_data['color']}")

        old_on_status = self.is_on
        if 'brightness' in lux_data:
            if not self.dimmable_light and not self._curve_listed:
                self.dimmable_light = True
            if 'state' in lux_data:
                self.is_on = lux_data['state'] == 'ON'
            if self.is_on != old_on_status:
                self.ADapi.run_in(self._check_if_turned_on_manually, 1, old_on_status = old_on_status)
            elif (
                self.take_manual_control and self.brightness == lux_data['brightness']
                and self._report_serial == self._cmd_serial
                and self.check_brightness_value_handler is not None
                and self.ADapi.timer_running(self.check_brightness_value_handler)
            ):
                # The same state again with no command in between (Zigbee2MQTT also reports link quality
                # and the like): the running check is kept, so a device that reports often cannot postpone it
                return
            self._report_serial = self._cmd_serial
            self.brightness = lux_data['brightness']
            cancel_timer_handler(ADapi = self.ADapi, handler = self.check_brightness_value_handler)
            self.check_brightness_value_handler = self.ADapi.run_in(self._check_brightness_value, self.transition_time + 2)

        elif 'value' in lux_data:
            if type(lux_data['value']) == bool:
                self.is_on = lux_data['value']

            elif type(lux_data['value']) == int:
                self.brightness = int(lux_data['value'])
                if (
                    lux_data['value'] > 0
                    and lux_data['value'] <= 100
                ):
                    cancel_timer_handler(ADapi = self.ADapi, handler = self.check_brightness_value_handler)
                    self.check_brightness_value_handler = self.ADapi.run_in(self._check_brightness_value, self.transition_time + 2)
                    self.is_on = True
                elif lux_data['value'] == 0:
                    self.is_on = False
            if self.is_on != old_on_status:
                self.ADapi.run_in(self._check_if_turned_on_manually, 1, old_on_status = old_on_status)

        elif 'state' in lux_data:
            self.is_on = lux_data['state'] == 'ON'
            if self.is_on != old_on_status:
                self.ADapi.run_in(self._check_if_turned_on_manually, 1, old_on_status = old_on_status)

        else:
            """ No valid state based on program. Let user know """
            self.ADapi.log(
                f"Unknown data for {self.lights[0]}. This has not been programmed yet. "
                "Please issue a request at https://github.com/Pythm/ad-Lightwand "
                f"and provide what MQTT brigde and light type you are trying to control, in addition to the data sent from broker: {lux_data}"
            )

    def turn_on_lights(self, light_data: dict = None, force: bool = False) -> None:
        """ Turns on lights with given data. """

        light_data = copy.deepcopy(light_data) if light_data else {}
        if self._check_update_light_with_new_data(light_data=light_data, force=force):
            self._cancel_pending_commands()
            self.on_commands_sent += 1
            if not force:
                self.verify_retries = 0
            self.current_light_data = copy.deepcopy(light_data)
            self.is_turned_on_by_automation = True
            self.automation_set = False
            self._cmd_serial += 1
            self._remember_own_command(light_data)
            self.transition_time = light_data.get('transition', 0)

            for light in self.lights:
                payload = copy.deepcopy(self._dim_part(light_data))
                if _is_zwave_topic(light):
                    if self.is_on is not True:
                        payload.update(
                            {'ON' : True}
                        )
                elif 'state' not in payload and 'brightness' not in payload:
                    # Zigbee2MQTT style. Turns on without changing brightness
                    payload.update(
                        {'state' : 'ON'}
                    )

                if self.random_turn_on_delay == 0:
                    self._send(light, payload)
                else:
                    self.pending_command_handlers.append(
                        self.ADapi.run_in(self.turn_on_lights_with_delay,
                                          delay = 0,
                                          random_start = 0,
                                          random_end = self.random_turn_on_delay,
                                          light = light,
                                          light_data = payload)
                    )
            if self.verify_if_executed:
                cancel_timer_handler(ADapi = self.ADapi, handler = self.check_if_on_executed_handler)
                self.check_if_on_executed_handler = self.ADapi.run_in(self._check_if_on_executed, self._verify_delay())

        elif not light_data and not self.automation_set:
            if self.is_on is True and self.is_turned_on_by_automation is True:
                self.automation_set = True


    def turn_on_lights_at_max(self) -> None:
        """ Turns on lights with brightness 254. """

        self._cancel_pending_commands()
        self.is_turned_on_by_automation = True
        self.automation_set = False
        self._cmd_serial += 1
        self.adjust_active = False
        if self.has_adaptive_state:
            self.setAdaptiveLightingOff()

        self.current_light_data = {'brightness' : 254}
        self._remember_own_command(self.current_light_data)

        for light in self.lights:
            light_data:dict = {}
            if _is_zwave_topic(light):
                if self.is_on is not True:
                    light_data.update({'ON' : True})
                if 'switch_multilevel' in light:
                    light_data.update({'value' : 99})
            else:
                light_data.update({'state' : 'ON', 'brightness' : 254})

            if self.random_turn_on_delay == 0:
                self._send(light, light_data)
            else:
                self.pending_command_handlers.append(
                    self.ADapi.run_in(self.turn_on_lights_with_delay,
                                      delay = 0,
                                      random_start = 0,
                                      random_end = self.random_turn_on_delay,
                                      light = light,
                                      light_data = light_data)
                )
        if self.verify_if_executed:
            cancel_timer_handler(ADapi = self.ADapi, handler = self.check_if_on_executed_handler)
            self.check_if_on_executed_handler = self.ADapi.run_in(self._check_if_on_executed, self._verify_delay())

    def _send(self, light: str, light_data: dict) -> None:
        """ Publishes one turn on command to one light. """

        self._publish_update_to_light(light = light, light_data = light_data)

    def _send_off(self, light: str) -> None:
        """ Publishes one turn off command to one light. """

        self.mqtt.mqtt_publish(topic = str(light) + '/set', payload = 'OFF', namespace = self.MQTT_namespace)

    def _publish_update_to_light(self, light: str, light_data: dict) -> None:

        payload = json.dumps(light_data)
        self.mqtt.mqtt_publish(
            topic = str(light) + '/set',
            payload = payload,
            namespace = self.MQTT_namespace
        )

class ToggleLight(Light):
    """ Child class for lights to control lights that dim by toggle """

    def __init__(self, api, config: LightConfig, weather):

        self.current_toggle:int = 0
        self.toggle_lightbulb:int = config.toggle * 2 - 1
        self.fullround_toggle:int = config.num_dim_steps * 2
        try:
            self.toggle_speed = float(config.toggle_speed)
        except(ValueError, TypeError):
            self.toggle_speed:float = 1
        self.prewait_toggle:float = config.prewait_toggle

        super().__init__(api, config, weather)

        if self._once_states:
            self.ADapi.log(
                f"States 'set_once' / 'remember' are not supported for ToggleLights ({self.lights[0]}). "
                "They are treated as 'turn_on'.",
                level = 'WARNING'
            )
            self._once_states = {}
        self._once_enabled = False

        if self.is_on:
            self.current_toggle = self.toggle_lightbulb 

    def setLightMode(self, lightmode:str = 'none', force_change: bool = False) -> None:
        """ The main function/logic to handle turning on / off lights based on mode selected. """

        self.current_OnCondition = self.checkConditions(conditions = self.conditions) if self.conditions is not None else True
        self.current_keep_on_Condition = self.checkConditions(conditions = self.keep_on_conditions, keep_on = True) if self.keep_on_conditions is not None else False
        self.current_LuxCondition = self.checkLuxConstraints()

        if lightmode == 'none':
            lightmode = self.lightmode

        if lightmode == translations.morning:
            if not self.current_OnCondition or not self.current_LuxCondition:
                lightmode = translations.automagical

        if lightmode == translations.custom:
            self.lightmode = lightmode
            return

        if self.is_manual(lightmode = lightmode):
            # State manual: no toggling
            self.lightmode = lightmode if lightmode in self.light_modes_by_name else translations.automagical
            return

        if lightmode not in (translations.automagical, translations.reset):
            mode = self.light_modes_by_name.get(lightmode)
            if mode is not None:
                self.lightmode = lightmode

                light_properties = mode.light_properties
                if light_properties is None and mode.automations:
                    light_properties = mode.automations[self.find_time(automations = mode.automations)].light_properties

                if light_properties and light_properties.toggle:
                    # Turns on light regardless of Lux and Conditions
                    toggle_bulb = light_properties.toggle * 2 - 1
                    self.calculateToggles(toggle_bulb = toggle_bulb)

                elif light_properties and 'turn_off' in light_properties.state:
                    # Turns off light
                    self.turn_off_lights()
                return

        if lightmode in (translations.away, translations.off) or lightmode.startswith(translations.night):
            self.lightmode = lightmode
            self.turn_off_lights()
            return

        if lightmode in (translations.fire, translations.wash):
            self.lightmode = lightmode
            if self.current_toggle == 1:
                return

            self.calculateToggles(toggle_bulb = 1)
            return

        self.lightmode = translations.automagical
        if (
            (self.current_OnCondition and self.current_LuxCondition)
            or self.current_keep_on_Condition
        ):
            if self.current_toggle == self.toggle_lightbulb:
                return

            self.calculateToggles(toggle_bulb = self.toggle_lightbulb)
        else:
            self.turn_off_lights()

    def _by_hand_ignored(self) -> bool:
        """ ToggleLights are not part of the strict manual control (the room turns take_manual_control
        off for them): their toggle timers do not hold a change by hand back. """

        return False

    def toggle_light(self, kwargs) -> None:
        """ Toggles light on/off.  """

        for light in self.lights:
            self.ADapi.toggle(light, namespace = self.HASS_namespace)

    def turn_off_lights(self):

        commanded_on = self.current_toggle != 0
        self.is_turned_on_by_automation = False
        self.automation_set = False
        self._cancel_pending_commands()
        if self.is_on is not False or commanded_on:
            self.turn_off_lights_without_delay()
        self.current_toggle = 0

    def calculateToggles(self, toggle_bulb:int = 1) -> None:
        """ Calculates how many toggles to perform to get correct dim. """

        if self.current_toggle == toggle_bulb:
            return

        elif self.current_toggle > toggle_bulb:
            self.current_toggle -= self.fullround_toggle
        sec = self.prewait_toggle

        while self.current_toggle < toggle_bulb:
            self.pending_command_handlers.append(self.ADapi.run_in(self.toggle_light, sec))
            self.current_toggle += 1
            sec += self.toggle_speed

        sec += 120
        self.pending_command_handlers.append(self.ADapi.run_in(self.checkToggleAfterRun, sec))

    def checkToggleAfterRun(self, kwargs) -> None:
        """ Checks if light is on after toggle run. """

        if self.ADapi.get_state(self.lights[0], namespace = self.HASS_namespace) == 'off':
            toggle_bulb = self.current_toggle
            self.current_toggle = 0
            self.calculateToggles(toggle_bulb = toggle_bulb)


class SequencedSendMixin:
    """ For bulbs that ignore a transition when brightness and colour come in one command (IKEA):
    each on-command is split into one command per attribute group in the order given in
    light_data. The next step is sent after transition + 1 seconds. Steps that have not been sent
    are cancelled by a new command or an off (pending_command_handlers), and skipped when the light
    is no longer driven by the automation (manual override). """

    def _send(self, light: str, light_data: dict) -> None:
        if self._curve_only is not None:
            # A tick of the circadian curve changed one attribute group: the other one is not sent again
            skip = _COLOUR_KEYS if self._curve_only == 'brightness' else _BRIGHTNESS_KEYS
            light_data = {key: value for key, value in light_data.items() if key not in skip}
        steps = _split_light_data(light_data)
        super()._send(light, steps[0])
        gap = self._step_gap(light_data)
        for i, step in enumerate(steps[1:], start = 1):
            self.pending_command_handlers.append(
                self.ADapi.run_in(self._send_next_step, gap * i, light = light, light_data = step)
            )

    def _send_next_step(self, **kwargs) -> None:
        if self.is_turned_on_by_automation is True and (not self.manual_override or self._lock_kind == 'look'):
            # A step is a command of its own: what the light reports next is its answer
            self._cmd_serial += 1
            self._remember_own_command(kwargs['light_data'])
            if self.manual_override:
                # Look lock: a step of the manual look that motion sent
                super()._send(kwargs['light'], kwargs['light_data'])
                return
        if self.manual_override or self.is_turned_on_by_automation is not True:
            return
        super()._send(kwargs['light'], kwargs['light_data'])

    @staticmethod
    def _step_gap(light_data: dict) -> int:
        try:
            transition = max(0, int(float(light_data.get('transition', 0) or 0)))
        except (TypeError, ValueError):
            transition = 0
        return transition + 1

    def _verify_delay(self) -> int:
        """ Wait until the last step has had time to finish. """

        steps = len(_split_light_data(self.current_light_data or {}))
        return super()._verify_delay() + (steps - 1) * self._step_gap(self.current_light_data or {})


class IKEALight(SequencedSendMixin, Light):
    """ Home Assistant light that gets one attribute per command (IKEALights). """


class IKEAMQTTLight(SequencedSendMixin, MQTTLight):
    """ Zigbee2MQTT light that gets one attribute per command (IKEAMQTTLights). """
