""" The circadian curve of Lightwand as plain maths. Nothing here talks to AppDaemon or to a light.

Brightness follows the person: it rises from the anchor (the start of the day), stays at the day level and
winds down to 'dimmed_by'. Colour temperature follows the sun: coolest at solar noon, warm at sunrise and
sunset and after sunset, with a floor in the morning ('morning_cool'). With 'color_wheel' the colour goes round
the colour wheel instead: a morning, then the day path to 'dimmed_by'.

Times are seconds since midnight, local clock, of the day the curve is for. """

from __future__ import annotations

import bisect
import colorsys
import math
from dataclasses import dataclass
from typing import Any, Callable, List, Optional, Tuple

# ---- Settings of the 'circadian:' block
DEFAULTS = {
    'ramp_up': '00:30:00',                      # length of the rise from start to max, from the anchor
    'wake_window': ['04:00:00', '11:00:00'],    # room only: the anchor always lies inside it
    'wind_down': 'sunset',                      # when dimming starts ...
    'wind_down_orLater': '19:00:00',            # ... but never earlier than this
    'wind_down_min': '01:00:00',                # shortest wind-down
    'dimmed_by': '22:00:00',                    # the end time: the light has reached the end level
    'brightness_start': 80,
    'brightness_max': 254,
    'brightness_end': 50,
    'kelvin_warm': None,
    'kelvin_cool': None,
    'morning_cool': 0.7,                        # share of the way from warm to cool (in mired) the morning starts at
    'send_color': True,
    'transition': 2,
    'join_transition': 60,
    'interval': 300,
    'tick_transition': 20,
    'max_step': 10,
    # The colour wheel: the colour goes round the wheel instead of the white curve. Degrees as in the Home
    # Assistant colour picker (red 0, yellow 60, green 120, cyan 180, blue 240, magenta 300)
    'color_wheel': False,
    'color_morning_start': 20,                  # when the day starts
    'color_morning_end': 0,                     # reached at the end of the morning ...
    'color_morning_until': 'sunrise + 01:00:00',
    'color_morning_until_orLater': '11:00:00',  # ... never earlier than this
    'color_evening_end': 240,                   # reached at dimmed_by, held through the night
    'color_direction': 'reverse',               # reverse: red, magenta, blue. forward: red, yellow, green, blue
    'color_offset': 0,                          # degrees from the shared path after the morning ...
    'color_offset_end': None,                   # ... and at dimmed_by. None: the same as color_offset
    'color_morning_offset': 0,                  # degrees from the shared path in the morning
    'color_speed': 1,                           # degrees per second through the border zone and between offsets
}
ROOM_ONLY_KEYS = ('wake_window',)
# A tick may not change the brightness by more than the manual control threshold (lightwand_lights.py)
MAX_STEP_LIMIT = 10


def is_sun_time(value) -> bool:
    return isinstance(value, str) and ('sunrise' in value or 'sunset' in value)

def clock_seconds(value) -> float:
    """ 'HH:MM:SS' / 'HH:MM' as seconds. An integer is taken as seconds: an unquoted 22:00:00 is an
    integer in YAML. """

    if isinstance(value, bool):
        raise ValueError(f"not a time: {value!r}")
    if isinstance(value, (int, float)):
        seconds = float(value)
    elif isinstance(value, str):
        parts = value.strip().split(':')
        if len(parts) not in (2, 3):
            raise ValueError(f"not a time: {value!r}")
        numbers = [float(p) for p in parts] + [0.0] * (3 - len(parts))
        if numbers[1] >= 60 or numbers[2] >= 60 or min(numbers) < 0:
            raise ValueError(f"not a time: {value!r}")
        seconds = numbers[0] * 3600 + numbers[1] * 60 + numbers[2]
    else:
        raise ValueError(f"not a time: {value!r}")
    if not 0 <= seconds <= 86400:
        raise ValueError(f"not a time: {value!r}")
    return seconds

def _clock_or_sun(value):
    return value.strip() if is_sun_time(value) else clock_seconds(value)

def _window(value) -> Tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"needs two times: {value!r}")
    start, end = clock_seconds(value[0]), clock_seconds(value[1])
    if not start < end:
        raise ValueError(f"the first time must be before the second: {value!r}")
    return start, end

def _number(low, high, whole: bool = False) -> Callable:
    def parse(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"not a number: {value!r}")
        if whole and int(value) != value:
            raise ValueError(f"not a whole number: {value!r}")
        if not low <= value <= high:
            raise ValueError(f"{value!r} is not from {low} to {high}")
        return int(value) if whole or int(value) == value and isinstance(value, int) else value
    return parse

def _kelvin(value):
    return None if value is None else _number(1000, 25000)(value)

def _hue_degrees(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"not a number: {value!r}")
    return value % 360

def _direction(value) -> str:
    if not isinstance(value, str) or value.strip().lower() not in ('forward', 'reverse'):
        raise ValueError(f"must be forward or reverse: {value!r}")
    return value.strip().lower()

def _bool(value) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"not true / false: {value!r}")
    return value

_PARSERS = {
    'ramp_up': clock_seconds,
    'wake_window': _window,
    'wind_down': _clock_or_sun,
    'wind_down_orLater': _clock_or_sun,
    'wind_down_min': clock_seconds,
    'dimmed_by': clock_seconds,
    'brightness_start': _number(1, 254, whole = True),
    'brightness_max': _number(1, 254, whole = True),
    'brightness_end': _number(1, 254, whole = True),
    'kelvin_warm': _kelvin,
    'kelvin_cool': _kelvin,
    'morning_cool': _number(0, 1),
    'send_color': _bool,
    'transition': _number(0, 3600),
    'join_transition': _number(0, 3600),
    'interval': _number(0, 86400, whole = True),
    'tick_transition': _number(0, 3600),
    'max_step': _number(1, MAX_STEP_LIMIT, whole = True),
    'color_wheel': _bool,
    'color_morning_start': _hue_degrees,
    'color_morning_end': _hue_degrees,
    'color_morning_until': _clock_or_sun,
    'color_morning_until_orLater': _clock_or_sun,
    'color_evening_end': _hue_degrees,
    'color_direction': _direction,
    'color_offset': _number(-360, 360),
    'color_offset_end': lambda value: None if value is None else _number(-360, 360)(value),
    'color_morning_offset': _number(-360, 360),
    'color_speed': _number(0.01, 360),
}

@dataclass(frozen = True)
class Settings:
    """ The 'circadian:' settings of one light. Times and durations in seconds. """

    ramp_up: float
    wake_window: Tuple[float, float]
    wind_down: Any                  # seconds, or a sunrise / sunset relative text
    wind_down_orLater: Any
    wind_down_min: float
    dimmed_by: float
    brightness_start: int
    brightness_max: int
    brightness_end: int
    kelvin_warm: Optional[float]
    kelvin_cool: Optional[float]
    morning_cool: float
    send_color: bool
    transition: float
    join_transition: float
    interval: int
    tick_transition: float
    max_step: int
    color_wheel: bool = False
    color_morning_start: float = 20
    color_morning_end: float = 0
    color_morning_until: Any = 'sunrise + 01:00:00'     # seconds, or a sunrise / sunset relative text
    color_morning_until_orLater: Any = 11 * 3600.0
    color_evening_end: float = 240
    color_direction: str = 'reverse'
    color_offset: float = 0
    color_offset_end: float = 0
    color_morning_offset: float = 0
    color_speed: float = 1

    @property
    def has_colour(self) -> bool:
        """ The curve sends a colour temperature. """
        return self.send_color and (self.kelvin_warm is not None or self.kelvin_cool is not None)

def resolve_settings(room_block = None, light_block = None) -> Tuple[Settings, List[Tuple[str, str]]]:
    """ Defaults, then the block of the room, then the block of the light (the light wins).
    Returns (settings, [(where, text)]): one text per bad or unknown key, with where = 'room' / 'light'.
    A bad value leaves the key as it was. A block without a value (None, True) is a block with defaults. """

    values = {key: _PARSERS[key](value) for key, value in DEFAULTS.items()}
    problems: List[Tuple[str, str]] = []
    for where, block in (('room', room_block), ('light', light_block)):
        if block is None or block is True or block is False:
            continue
        if not isinstance(block, dict):
            problems.append((where, f"'circadian' must be a list of keys, got {block!r}. The defaults are used."))
            continue
        for key, value in block.items():
            if key not in _PARSERS:
                problems.append((where, f"Unknown key '{key}' in 'circadian' is ignored."))
                continue
            if where == 'light' and key in ROOM_ONLY_KEYS:
                problems.append((where, f"'{key}' in 'circadian' is a setting of the room. It is ignored on a light."))
                continue
            try:
                values[key] = _PARSERS[key](value)
            except (TypeError, ValueError) as e:
                problems.append((where, f"Not able to use '{key}: {value}' in 'circadian' ({e}). The default is used."))
    if values['color_offset_end'] is None:
        values['color_offset_end'] = values['color_offset']
    return Settings(**values), problems


# ---- The S-curve
def smoothstep(x: float) -> float:
    """ 3x^2 - 2x^3 with x kept in 0..1: exactly 0 and 1 at the ends, with no slope there. """

    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    return x * x * (3 - 2 * x)

def smoothstep_inverse(y: float) -> float:
    """ The x in 0..1 that smoothstep(x) = y is true for. """

    if y <= 0:
        return 0.0
    if y >= 1:
        return 1.0
    return 0.5 - math.sin(math.asin(1 - 2 * y) / 3)

def round_half_up(value: float) -> int:
    return int(math.floor(value + 0.5))


# ---- The day
@dataclass(frozen = True)
class Day:
    """ The anchors of one day that do not depend on when the room wakes up. """

    wind_start: float               # D: the wind-down starts
    dimmed_by: float                # E: the end level is reached
    sunrise: Optional[float] = None
    sunset: Optional[float] = None

    @property
    def noon(self) -> Optional[float]:
        """ Solar noon: the middle of sunrise and sunset. None without a sun. """
        if self.sunrise is None or self.sunset is None or self.sunset <= self.sunrise:
            return None
        return (self.sunrise + self.sunset) / 2

def make_day(settings: Settings, sunrise: Optional[float] = None, sunset: Optional[float] = None,
             wind_down: Optional[float] = None, or_later: Optional[float] = None) -> Day:
    """ *wind_down* / *or_later*: today's clock time of the two settings (None: not known, e.g. no sunset).
    The wind-down starts at the later of the two, and at the latest 'wind_down_min' before the end time. """

    end = settings.dimmed_by
    known = [t for t in (wind_down, or_later) if t is not None]
    start = max(known) if known else end - settings.wind_down_min
    start = max(0.0, min(start, end - settings.wind_down_min))
    return Day(wind_start = start, dimmed_by = end, sunrise = sunrise, sunset = sunset)


# ---- Brightness
def brightness_at(settings: Settings, day: Day, t: float, anchor: Optional[float]) -> float:
    """ The brightness at *t*. *anchor*: the time the rise starts at the start level; None or later than
    *t*: the night hold (the end level). """

    if anchor is None or t < anchor:
        return float(settings.brightness_end)
    low, high, end = settings.brightness_start, settings.brightness_max, settings.brightness_end
    rise = smoothstep((t - anchor) / settings.ramp_up) if settings.ramp_up > 0 else 1.0
    length = day.dimmed_by - day.wind_start
    fall = smoothstep((t - day.wind_start) / length) if length > 0 else (1.0 if t >= day.dimmed_by else 0.0)
    return min(low + (high - low) * rise, high - (high - end) * fall)

def continuity_anchor(settings: Settings, t: float) -> float:
    """ The anchor that makes the rise pass through the end level (the night hold) at *t*, for a light that
    is lit on the night hold when its day starts. With an end level at or below the start level: *t*. """

    low, high, end = settings.brightness_start, settings.brightness_max, settings.brightness_end
    if end <= low or high <= low:
        return t
    return t - settings.ramp_up * smoothstep_inverse((end - low) / (high - low))


# ---- Colour temperature
def sun_share(day: Day, t: float) -> float:
    """ How high the sun is, 0..1: 1 at solar noon, 0 at sunrise and sunset and while the sun is down. """

    noon = day.noon
    if noon is None:
        return 0.0
    half = (day.sunset - day.sunrise) / 2
    return max(0.0, 1 - ((t - noon) / half) ** 2)

def colour_share(settings: Settings, day: Day, t: float, anchor: Optional[float]) -> float:
    """ How far the colour is from warm (0) to cool (1) at *t*. The night hold is warm. From the anchor
    until solar noon the share is at least 'morning_cool'. Without a sun the middle of the anchor and the
    end time is used as noon. """

    if anchor is None or t < anchor:
        return 0.0
    share = sun_share(day, t)
    noon = day.noon
    if noon is None:
        noon = (anchor + day.dimmed_by) / 2
    if t < noon:
        share = max(share, settings.morning_cool)
    return share

def colour_temp_at(settings: Settings, day: Day, t: float, anchor: Optional[float]) -> Optional[Tuple[int, int]]:
    """ (mired, kelvin) of the curve at *t*, None when the curve sends no colour. Whole mired; kelvin is
    that mired as kelvin, kept inside the configured bounds so they are sent as written. One kelvin key:
    that colour temperature at all times. """

    if not settings.has_colour:
        return None
    warm, cool = settings.kelvin_warm, settings.kelvin_cool
    if warm is None or cool is None:
        fixed = warm if warm is not None else cool
        return round_half_up(1000000 / fixed), fixed
    share = colour_share(settings, day, t, anchor)
    if share <= 0:
        return round_half_up(1000000 / warm), warm
    if share >= 1:
        return round_half_up(1000000 / cool), cool
    mired = round_half_up(1000000 / warm + (1000000 / cool - 1000000 / warm) * share)
    kelvin = round_half_up(1000000 / mired)
    return mired, max(min(warm, cool), min(max(warm, cool), kelvin))


# ---- Colour conversions. RGB and hue / saturation are read as sRGB (D65 white, sRGB transfer curve):
# the real gamut of a lamp is not known here.
_RGB_TO_XYZ = (
    (0.4124564, 0.3575761, 0.1804375),
    (0.2126729, 0.7151522, 0.0721750),
    (0.0193339, 0.1191920, 0.9503041),
)
_XYZ_TO_RGB = (
    (3.2404542, -1.5371385, -0.4985314),
    (-0.9692660, 1.8760108, 0.0415560),
    (0.0556434, -0.2040259, 1.0572252),
)
_D65 = (0.3127, 0.3290)

def xy_to_uv(x: float, y: float) -> Tuple[float, float]:
    """ CIE 1931 xy to CIE 1976 u'v', where equal steps look about equal. """

    d = -2 * x + 12 * y + 3
    return 4 * x / d, 9 * y / d

def uv_to_xy(u: float, v: float) -> Tuple[float, float]:
    d = 6 * u - 16 * v + 12
    return 9 * u / d, 4 * v / d

def rgb_to_xy(r: float, g: float, b: float) -> Tuple[float, float]:
    """ The colour of an RGB value (0-255) without its brightness. Black is read as white. """

    linear = []
    for c in (r, g, b):
        c = max(0.0, min(255.0, float(c))) / 255
        linear.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    X, Y, Z = (sum(m * c for m, c in zip(row, linear)) for row in _RGB_TO_XYZ)
    total = X + Y + Z
    if total <= 0:
        return _D65
    return X / total, Y / total

def xy_to_rgb(x: float, y: float) -> Tuple[int, int, int]:
    """ The RGB value (0-255) of a colour at full brightness. A colour outside sRGB is cut to it. """

    if y <= 0:
        return 255, 255, 255
    XYZ = (x / y, 1.0, (1 - x - y) / y)
    linear = [max(0.0, sum(m * c for m, c in zip(row, XYZ))) for row in _XYZ_TO_RGB]
    top = max(linear)
    if top <= 0:
        return 255, 255, 255
    out = []
    for c in linear:
        c = c / top
        c = 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
        out.append(max(0, min(255, round_half_up(c * 255))))
    return out[0], out[1], out[2]

def hs_to_rgb(hue: float, saturation: float) -> Tuple[int, int, int]:
    """ Hue 0-360 and saturation 0-100 at full brightness as RGB. """

    r, g, b = colorsys.hsv_to_rgb((float(hue) % 360) / 360, max(0.0, min(100.0, float(saturation))) / 100, 1.0)
    return round_half_up(r * 255), round_half_up(g * 255), round_half_up(b * 255)

def rgb_to_hs(r: float, g: float, b: float) -> Tuple[float, float]:
    h, s, _ = colorsys.rgb_to_hsv(float(r) / 255, float(g) / 255, float(b) / 255)
    return h * 360, s * 100

def kelvin_to_xy(kelvin: float) -> Tuple[float, float]:
    """ Where a colour temperature lies on the blackbody curve, as CIE xy.
    Cubic approximation of Kang, Moon, Hong, Lee, Cho and Kim (2002), the one in the Wikipedia article
    'Planckian locus', for 1667 K to 25000 K. The coefficients match the colour-science reference
    implementation (colour.temperature.CCT_to_xy_Kang2002, which cites the paper): 6504.389 K gives
    (0.313426, 0.323596) in both. Wikipedia prints the second x coefficient as 0.2343580e6 instead of
    0.2343589e6; the difference is below 1e-6 in x. """

    t = max(1667.0, min(25000.0, float(kelvin)))
    if t <= 4000:
        x = -0.2661239e9 / t ** 3 - 0.2343589e6 / t ** 2 + 0.8776956e3 / t + 0.179910
    else:
        x = -3.0258469e9 / t ** 3 + 2.1070379e6 / t ** 2 + 0.2226347e3 / t + 0.240390
    if t <= 2222:
        y = -1.1063814 * x ** 3 - 1.34811020 * x ** 2 + 2.18555832 * x - 0.20219683
    elif t <= 4000:
        y = -0.9549476 * x ** 3 - 1.37418593 * x ** 2 + 2.09137015 * x - 0.16748867
    else:
        y = 3.0817580 * x ** 3 - 5.87338670 * x ** 2 + 3.75112997 * x - 0.37001483
    return x, y


# ---- What a light_data writes
_BRIGHTNESS_ABSOLUTE = ('brightness', 'value')
_BRIGHTNESS_OTHER = ('brightness_pct', 'brightness_step', 'brightness_step_pct')
BRIGHTNESS_KEYS = _BRIGHTNESS_ABSOLUTE + _BRIGHTNESS_OTHER
_COLOUR_TEMP_KELVIN = ('color_temp_kelvin', 'kelvin')
_COLOUR_OTHER = ('rgbw_color', 'rgbww_color', 'color_name', 'white', 'gradient', 'gradient_scene')

@dataclass(frozen = True)
class Colour:
    """ A colour a glide can start or end at. """

    key: str                                    # the light_data key it was written with
    raw: Any                                    # its value as written
    form: str                                   # how it is written back: kelvin, mired, xy_color, rgb_color,
                                                # hs_color, color.xy, color.rgb, color.hex, color.hs
    mired: Optional[float] = None               # a colour temperature
    xy: Optional[Tuple[float, float]] = None    # any other colour

    def as_xy(self) -> Tuple[float, float]:
        return self.xy if self.xy is not None else kelvin_to_xy(1000000 / self.mired)

@dataclass(frozen = True)
class Look:
    """ What a light_data writes, by attribute group. """

    brightness: Optional[float] = None          # 'brightness' / 'value' as a number
    brightness_key: Optional[str] = None
    own_brightness: bool = False                # writes a brightness in any form
    colour: Optional[Colour] = None             # a colour that can glide
    own_colour: bool = False                    # writes a colour, gradient or effect in any form
    effect: bool = False
    stepped: Tuple[str, ...] = ()               # keys that are sent as written and can not glide

def _hex_to_rgb(text: str) -> Tuple[int, int, int]:
    text = text.strip().lstrip('#')
    if len(text) == 3:
        text = ''.join(c * 2 for c in text)
    if len(text) != 6:
        raise ValueError(text)
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)

def _pair(value) -> Tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(value)
    return float(value[0]), float(value[1])

def _triple(value) -> Tuple[float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(value)
    return float(value[0]), float(value[1]), float(value[2])

def _read_colour(key: str, value) -> Optional[Colour]:
    """ The colour of one light_data key, None when it is not one a glide can use. """

    try:
        if isinstance(value, bool):
            return None
        if key in _COLOUR_TEMP_KELVIN:
            return Colour(key, value, 'kelvin', mired = 1000000 / float(value))
        if key == 'color_temp':
            if isinstance(value, str):      # a Zigbee2MQTT preset like 'warmest'
                return None
            return Colour(key, value, 'mired', mired = float(value))
        if key == 'xy_color':
            return Colour(key, value, 'xy_color', xy = _pair(value))
        if key == 'rgb_color':
            return Colour(key, value, 'rgb_color', xy = rgb_to_xy(*_triple(value)))
        if key == 'hs_color':
            hue, saturation = _pair(value)
            return Colour(key, value, 'hs_color', xy = rgb_to_xy(*hs_to_rgb(hue, saturation)))
        if key == 'color' and isinstance(value, dict):
            if 'x' in value and 'y' in value:
                return Colour(key, value, 'color.xy', xy = (float(value['x']), float(value['y'])))
            if all(k in value for k in ('r', 'g', 'b')):
                return Colour(key, value, 'color.rgb', xy = rgb_to_xy(float(value['r']), float(value['g']), float(value['b'])))
            if 'hex' in value:
                return Colour(key, value, 'color.hex', xy = rgb_to_xy(*_hex_to_rgb(str(value['hex']))))
            if 'hue' in value and 'saturation' in value:
                return Colour(key, value, 'color.hs', xy = rgb_to_xy(*hs_to_rgb(float(value['hue']), float(value['saturation']))))
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return None

def read_look(light_data: Optional[dict]) -> Look:
    """ What *light_data* writes: its brightness, its colour, and the keys that can only be sent as written. """

    if not light_data:
        return Look()
    brightness = brightness_key = None
    own_brightness = own_colour = effect = False
    colour: Optional[Colour] = None
    stepped: List[str] = []
    for key, value in light_data.items():
        if key in _BRIGHTNESS_ABSOLUTE:
            own_brightness = True
            if brightness is None and isinstance(value, (int, float)) and not isinstance(value, bool):
                brightness, brightness_key = float(value), key
        elif key in _BRIGHTNESS_OTHER:
            own_brightness = True
            stepped.append(key)
        elif key == 'effect':
            own_colour = effect = True
            stepped.append(key)
        elif key in _COLOUR_OTHER:
            own_colour = True
            stepped.append(key)
        elif key in _COLOUR_TEMP_KELVIN or key in ('color_temp', 'xy_color', 'rgb_color', 'hs_color', 'color'):
            own_colour = True
            found = _read_colour(key, value)
            if found is None:
                stepped.append(key)
            elif colour is None:
                colour = found
    if effect or any(key in _COLOUR_OTHER for key in stepped):
        # The colour rides with an effect / gradient / white channel: sent as written
        colour = None
    return Look(brightness, brightness_key, own_brightness, colour, own_colour, effect, tuple(stepped))


# ---- Glides between stops
def _write_colour(form: str, key: str, xy: Tuple[float, float]):
    """ A colour as the value of *key*, in the form the stop was written in. xy with 3 decimals, RGB and
    hue / saturation as whole numbers. """

    if form == 'xy_color':
        return [round(xy[0], 3), round(xy[1], 3)]
    if form == 'color.xy':
        return {'x': round(xy[0], 3), 'y': round(xy[1], 3)}
    rgb = xy_to_rgb(*xy)
    if form == 'rgb_color':
        return list(rgb)
    if form == 'color.rgb':
        return {'r': rgb[0], 'g': rgb[1], 'b': rgb[2]}
    if form == 'color.hex':
        return {'hex': '#%02X%02X%02X' % rgb}
    hue, saturation = rgb_to_hs(*rgb)
    hue, saturation = round_half_up(hue) % 360, round_half_up(saturation)
    if form == 'hs_color':
        return [hue, saturation]
    return {'hue': hue, 'saturation': saturation}

def _write_mired(form: str, mired: float, a: Colour, b: Colour):
    whole = round_half_up(mired)
    if form == 'mired':
        return whole
    low, high = sorted((1000000 / a.mired, 1000000 / b.mired))
    return max(round_half_up(low), min(round_half_up(high), round_half_up(1000000 / whole)))

def _hue_arc(a: Tuple[float, float], b: Tuple[float, float], x: float, direction: Optional[str] = None) -> Tuple[float, float]:
    """ From colour *a* to *b* round the colour wheel: the hue along the shorter arc, the saturation in a
    straight line. A colour without saturation takes the hue of the other one. *direction*: 'forward' (the
    hue goes up) or 'reverse' (down) instead of the shorter arc. """

    hue_a, sat_a = rgb_to_hs(*xy_to_rgb(*a))
    hue_b, sat_b = rgb_to_hs(*xy_to_rgb(*b))
    if sat_a <= 0:
        hue_a = hue_b
    if sat_b <= 0:
        hue_b = hue_a
    delta = hue_b - hue_a
    if direction == 'forward':
        delta %= 360
    elif direction == 'reverse':
        delta = -((-delta) % 360)
    elif abs(delta) > 180:
        delta -= math.copysign(360.0, delta)
    return rgb_to_xy(*hs_to_rgb((hue_a + delta * x) % 360, sat_a + (sat_b - sat_a) * x))

def _outside_srgb(xy: Tuple[float, float]) -> bool:
    """ True for a colour that sRGB can not show (one of r, g, b would be below 0). """

    x, y = xy
    if y <= 0:
        return False
    XYZ = (x / y, 1.0, (1 - x - y) / y)
    linear = [sum(m * c for m, c in zip(row, XYZ)) for row in _XYZ_TO_RGB]
    return min(linear) < -0.001 * max(linear)

def _hue_arc_kept(a: Tuple[float, float], b: Tuple[float, float], x: float, direction: Optional[str] = None) -> Tuple[float, float]:
    """ _hue_arc, and a stop outside sRGB is still reached without a jump: _hue_arc goes round the wheel
    from and to the colour cut to sRGB, and what the stop lies outside it is added in step with *x*. """

    xy = _hue_arc(a, b, x, direction)
    for stop, weight in ((a, 1 - x), (b, x)):
        if _outside_srgb(stop):
            cut = rgb_to_xy(*xy_to_rgb(*stop))
            xy = (xy[0] + (stop[0] - cut[0]) * weight, xy[1] + (stop[1] - cut[1]) * weight)
    return xy

def glide_colour(a: Colour, b: Colour, x: float, hue: Any = False) -> Tuple[str, Any]:
    """ (key, value) of the colour at share *x* (0..1) of the way from stop *a* to stop *b*.
    Two colour temperatures glide in mired. Anything else glides in CIE u'v' (a colour temperature is
    placed on the blackbody curve) and is written in the key of the stop that is a colour: of *a*, or of
    *b* when *a* is a colour temperature. *hue*: round the colour wheel instead (not with a colour
    temperature): True along the shorter arc, 'forward' / 'reverse' the hue up / down. A stop outside
    sRGB is reached without a jump. At a stop, and between two stops with the same value, the value is
    sent as written. """

    if x <= 0 or (a.key == b.key and a.raw == b.raw):
        return a.key, a.raw
    x = min(1.0, x)
    if a.mired is not None and b.mired is not None:
        if x >= 1 and a.form == b.form and a.key == b.key:
            return b.key, b.raw
        return a.key, _write_mired(a.form, a.mired + (b.mired - a.mired) * x, a, b)
    out = a if a.xy is not None else b
    if x >= 1 and b.form == out.form and b.key == out.key:
        return b.key, b.raw
    if hue and a.xy is not None and b.xy is not None:
        xy = _hue_arc_kept(a.xy, b.xy, x, hue if isinstance(hue, str) else None)
    else:
        ua, va = xy_to_uv(*a.as_xy())
        ub, vb = xy_to_uv(*b.as_xy())
        xy = uv_to_xy(ua + (ub - ua) * x, va + (vb - va) * x)
    return out.key, _write_colour(out.form, out.key, xy)

def glide_number(a: float, b: float, x: float) -> float:
    """ A straight line from *a* to *b*, *x* kept in 0..1. """

    return a + (b - a) * max(0.0, min(1.0, x))


# ---- The edge of the colour wheel
# Degrees are the hue of HSV on the edge of sRGB (full saturation), the scale of the Home Assistant colour
# picker: red 0, yellow 60, green 120, cyan 180, blue 240, magenta 300. The colour moves at an even pace in
# Oklab hue (Bjorn Ottosson 2020), the hue as the eye sees it, so it does not rush through orange and hang
# in yellow-green as even steps of HSV hue would.
_HUE_PATH_MIN_SLOPE = 0.05      # Oklab degrees per HSV degree at least: near blue the Oklab hue of the
                                # sRGB edge runs back a little (0.16 degrees from HSV 231 to 240, at most
                                # 0.01 in xy); the table must rise everywhere

def _srgb_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

def _rim_linear(hue: float) -> Tuple[float, float, float]:
    """ Linear r, g, b (0..1) of the edge of sRGB at an HSV hue. """

    r, g, b = colorsys.hsv_to_rgb((float(hue) % 360) / 360, 1.0, 1.0)
    return _srgb_linear(r), _srgb_linear(g), _srgb_linear(b)

def _oklab_hue(r: float, g: float, b: float) -> float:
    """ The Oklab hue in degrees (0..360) of a linear sRGB colour. Matrices of Ottosson's
    linear_srgb_to_oklab. """

    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l, m, s = (math.copysign(abs(v) ** (1 / 3), v) for v in (l, m, s))
    a = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
    b = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
    return math.degrees(math.atan2(b, a)) % 360

def _make_rim_table() -> List[float]:
    """ Oklab hue of the edge of sRGB at HSV hue 0, 1, ... 360, as one rising turn: _RIM_TABLE[360] is
    _RIM_TABLE[0] + 360. Where the Oklab hue runs back or stands still it rises by _HUE_PATH_MIN_SLOPE,
    and the turn is scaled back to 360 degrees. """

    raw = [_oklab_hue(*_rim_linear(hue)) for hue in range(361)]
    steps = [max(((b - a + 180) % 360) - 180, _HUE_PATH_MIN_SLOPE) for a, b in zip(raw, raw[1:])]
    scale = 360 / sum(steps)
    table = [raw[0]]
    for step in steps:
        table.append(table[-1] + step * scale)
    table[-1] = raw[0] + 360
    if any(b <= a for a, b in zip(table, table[1:])):
        raise ValueError('the hue table of the sRGB edge does not rise')
    return table

_RIM_TABLE = _make_rim_table()

def _rim_unwrapped(hue: float) -> float:
    """ The Oklab hue of an HSV hue, from _RIM_TABLE[0] to _RIM_TABLE[0] + 360. """

    hue = float(hue) % 360
    i = min(359, int(hue))
    return _RIM_TABLE[i] + (_RIM_TABLE[i + 1] - _RIM_TABLE[i]) * (hue - i)

def rim_oklab_hue(hue: float) -> float:
    """ The Oklab hue (0..360) of the edge of sRGB at an HSV hue. """

    return _rim_unwrapped(hue) % 360

def rim_hue_from_oklab(oklab: float) -> float:
    """ The HSV hue (0..360) of the edge of sRGB that has this Oklab hue. """

    first = _RIM_TABLE[0]
    target = first + (float(oklab) - first) % 360
    i = min(359, max(0, bisect.bisect_right(_RIM_TABLE, target) - 1))
    low, high = _RIM_TABLE[i], _RIM_TABLE[i + 1]
    return (i + (target - low) / (high - low)) % 360

def rim_xy(hue: float) -> Tuple[float, float]:
    """ CIE xy of the edge of sRGB at an HSV hue. """

    linear = _rim_linear(hue)
    X, Y, Z = (sum(m * c for m, c in zip(row, linear)) for row in _RGB_TO_XYZ)
    return X / (X + Y + Z), Y / (X + Y + Z)

# ---- The colour wheel ('color_wheel' in the circadian block)
# The shared path of the day: from the start of the day 'color_morning_start' -> 'color_morning_end', reached at
# the end of the morning; then 'color_morning_end' -> 'color_evening_end' at 'dimmed_by', held through the night.
# A light adds its offset: 'color_morning_offset' in the morning, then 'color_offset' (to 'color_offset_end').
# Border rule: red next to pink clashes. While the shared path is in WHEEL_ZONE every offset is 0, and the shared
# path crosses the zone at 'color_speed' degrees per second. Before the zone an offset closes up at that speed,
# after it it opens again. Everything is a function of the settings, the clock and the start of the day, so two
# lights with the same settings in two rooms work out the same colours by themselves.
WHEEL_ZONE = (340.0, 360.0)

def wheel_in_zone(hue: float) -> bool:
    """ True for a hue in the red / pink border zone, 340 to 360 (0 included). """

    h = float(hue) % 360
    return h >= WHEEL_ZONE[0] - 1e-9 or h <= 1e-9

def wheel_morning_until(until: Optional[float], or_later: Optional[float]) -> Optional[float]:
    """ When the morning ends today: 'color_morning_until', never earlier than 'color_morning_until_orLater'.
    None of them known today (no sun): None. """

    known = [t for t in (until, or_later) if t is not None]
    return max(known) if known else None

def _zone_spans(a: float, length: float, forward: bool) -> List[Tuple[float, float]]:
    """ [(from, to)] degrees along the way from hue *a* (*length* degrees in the direction) that lie in the zone. """

    first = (340.0 - a) % 360 if forward else a % 360
    spans = []
    for k in (-1, 0, 1):
        low, high = max(0.0, first + 360 * k), min(length, first + 360 * k + 20)
        if high - low > 1e-9:
            spans.append((low, high))
    return spans

def _arc_hue(a: float, u: float, forward: bool) -> float:
    return (a + u) % 360 if forward else (a - u) % 360

def _oklab_arc(h0: float, h1: float, forward: bool) -> float:
    """ Oklab degrees from hue *h0* to hue *h1* in the direction (less than one turn). """

    return ((_rim_unwrapped(h1) - _rim_unwrapped(h0)) if forward else (_rim_unwrapped(h0) - _rim_unwrapped(h1))) % 360

def _wheel_pieces(a: float, b: float, forward: bool, t0: float, t1: float, speed: float) -> List[tuple]:
    """ The way from hue *a* to hue *b* between *t0* and *t1*: [(start, end, from, to, kind)], from / to in degrees
    along the way. kind 'zone': at *speed* through the border zone; 'slow': at an even Oklab pace in the time
    that is left; 'even': even degrees (the time is too short for the zone speed); 'hold'. Equal hues: no way. """

    length = ((b - a) if forward else (a - b)) % 360
    if length <= 1e-9 or t1 <= t0:
        return []
    zones = _zone_spans(a, length, forward)
    zone_len = sum(b - a for a, b in zones)
    cuts = sorted({0.0, length} | {u for span in zones for u in span})
    parts = [
        (u0, u1, any(z0 - 1e-9 <= u0 and u1 <= z1 + 1e-9 for z0, z1 in zones))
        for u0, u1 in zip(cuts, cuts[1:]) if u1 - u0 > 1e-12
    ]
    span, zone_time = t1 - t0, zone_len / speed
    slow_ok = sum(_oklab_arc(_arc_hue(a, u0, forward), _arc_hue(a, u1, forward), forward)
                  for u0, u1, zone in parts if not zone)
    pieces, t = [], t0
    if zone_time >= span:
        for u0, u1, zone in parts:
            end = t + span * (u1 - u0) / length
            pieces.append((t, end, u0, u1, 'zone' if zone else 'even'))
            t = end
        return pieces
    rest = span - zone_time
    for u0, u1, zone in parts:
        if zone:
            end = t + (u1 - u0) / speed
            pieces.append((t, end, u0, u1, 'zone'))
        else:
            ok = _oklab_arc(_arc_hue(a, u0, forward), _arc_hue(a, u1, forward), forward)
            end = t + (rest * ok / slow_ok if slow_ok > 0 else 0.0)
            pieces.append((t, end, u0, u1, 'slow'))
        t = end
    if t < t1:
        pieces.append((t, t1, length, length, 'hold'))
    return pieces

def _wheel_plan(cfg: Settings, anchor: float, until: float, finish: float) -> Tuple[list, list]:
    """ ([(start, end, from hue, to hue, pieces)] of the parts of the day, [(zone start, zone end, at the start of
    a part)]). The morning only when the day starts before *until*. """

    forward = cfg.color_direction == 'forward'
    parts = []
    if anchor < until:
        parts.append((anchor, until, cfg.color_morning_start, cfg.color_morning_end))
    parts.append((until, max(until, finish), cfg.color_morning_end, cfg.color_evening_end))
    plan, crossings = [], []
    for t0, t1, a, b in parts:
        pieces = _wheel_pieces(a, b, forward, t0, t1, cfg.color_speed)
        plan.append((t0, t1, a, b, pieces))
        for start, end, _, _, kind in pieces:
            if kind == 'zone' and end > start:
                crossings.append((start, end, abs(start - t0) < 1e-9))
    return plan, crossings

def _shared_at(cfg: Settings, plan: list, t: float) -> float:
    forward = cfg.color_direction == 'forward'
    for t0, t1, a, b, pieces in reversed(plan):
        if t < t0:
            continue
        for start, end, u0, u1, kind in pieces:
            if t < end or kind == 'hold':
                x = 0.0 if end <= start else max(0.0, min(1.0, (t - start) / (end - start)))
                if kind == 'slow':
                    h0, h1 = _arc_hue(a, u0, forward), _arc_hue(a, u1, forward)
                    ok = _oklab_arc(h0, h1, forward) * x
                    return rim_hue_from_oklab(_rim_unwrapped(h0) + (ok if forward else -ok))
                return _arc_hue(a, u0 + (u1 - u0) * x, forward)
        return b % 360
    return plan[0][2] % 360

def _wheel_offset(cfg: Settings, crossings: list, t: float, shared: float, until: float, finish: float) -> float:
    """ The offset of the light at *t* on top of the shared hue, with the border rule. """

    speed = cfg.color_speed
    morning_offset = cfg.color_morning_offset
    if t < until:
        wanted = morning_offset
    else:
        p = 1.0 if finish <= until else max(0.0, min(1.0, (t - until) / (finish - until)))
        target = cfg.color_offset + (cfg.color_offset_end - cfg.color_offset) * p
        reach = speed * (t - until)
        # From the morning offset to the offset of the day at 'color_speed'
        wanted = morning_offset + max(-reach, min(reach, target - morning_offset))
    bound = math.inf
    for t_in, t_out, at_start in crossings:
        if t_in <= t <= t_out:
            if at_start:
                # The zone starts where a part of the day starts (the morning ends at red): each light goes from
                # where it is to the end of the zone, and all arrive with the shared path
                return morning_offset * (1 - (t - t_in) / (t_out - t_in))
            return 0.0
        if t < t_in:
            if not at_start:
                bound = min(bound, speed * (t_in - t))
        else:
            bound = min(bound, speed * (t - t_out))
    if wheel_in_zone(shared):
        return 0.0
    return math.copysign(min(abs(wanted), bound), wanted)

def wheel_hue(cfg: Settings, t: float, anchor: Optional[float], until: Optional[float], finish: float,
              shared: bool = False) -> float:
    """ The HSV hue (0..360) of a colour wheel light at *t*. *anchor*: the start of the day (None or later than
    *t*: the night hold, the evening colour). *until*: when the morning ends today (wheel_morning_until; None:
    no morning). *finish*: 'dimmed_by'. *shared*: the shared path, without the offset of the light. """

    evening = cfg.color_evening_end
    if anchor is None or t < anchor:
        if shared:
            return evening % 360
        return evening % 360 if wheel_in_zone(evening) else (evening + cfg.color_offset_end) % 360
    if until is None:
        until = anchor
    plan, crossings = _wheel_plan(cfg, anchor, until, finish)
    hue = _shared_at(cfg, plan, t)
    if shared:
        return hue
    return (hue + _wheel_offset(cfg, crossings, t, hue, until, finish)) % 360

def wheel_windows(cfg: Settings, anchor: Optional[float], until: Optional[float], finish: float) -> List[Tuple[float, float]]:
    """ [(start, end)] of the times the colour of a light moves at 'color_speed' (through the border zone, closing
    up before it, opening after it, from the morning offset to the offset of the day), merged and in order. """

    if anchor is None:
        return []
    if until is None:
        until = anchor
    _, crossings = _wheel_plan(cfg, anchor, until, finish)
    speed = cfg.color_speed
    widest = max(abs(cfg.color_offset), abs(cfg.color_offset_end), abs(cfg.color_morning_offset))
    windows = []
    for t_in, t_out, at_start in crossings:
        windows.append((t_in - (0.0 if at_start else widest / speed), t_out + widest / speed))
    meeting = max(abs(cfg.color_offset - cfg.color_morning_offset), abs(cfg.color_offset_end - cfg.color_morning_offset))
    if meeting > 0:
        windows.append((until, until + meeting / speed))
    merged: List[Tuple[float, float]] = []
    for start, end in sorted(w for w in windows if w[1] > w[0]):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


# ---- Ticks
def first_change(value_at: Callable[[float], float], now: float, horizon: float, step: float) -> Optional[float]:
    """ Seconds from *now* until value_at(t) is *step* away from value_at(now), None when that does not
    happen within *horizon* seconds. Looks at the end of the horizon and halves towards the first time:
    exact enough for a brightness that moves one way inside the horizon. """

    start = value_at(now)
    if horizon <= 0 or abs(value_at(now + horizon) - start) < step:
        return None
    low, high = 0.0, float(horizon)
    for _ in range(12):
        middle = (low + high) / 2
        if abs(value_at(now + middle) - start) >= step:
            high = middle
        else:
            low = middle
    return high
