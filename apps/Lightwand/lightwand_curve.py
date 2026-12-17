""" The circadian curve of Lightwand as plain maths. Nothing here talks to AppDaemon or to a light.

Brightness follows the person: it rises from the anchor (the start of the day), stays at the day level and
winds down to 'dimmed_by'. Colour temperature follows the sun: coolest at solar noon, warm at sunrise and
sunset and after sunset, with a floor in the morning ('morning_cool').

Times are seconds since midnight, local clock, of the day the curve is for. """

from __future__ import annotations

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

def _hue_arc(a: Tuple[float, float], b: Tuple[float, float], x: float) -> Tuple[float, float]:
    """ From colour *a* to *b* round the colour wheel: the hue along the shorter arc, the saturation in a
    straight line. A colour without saturation takes the hue of the other one. """

    hue_a, sat_a = rgb_to_hs(*xy_to_rgb(*a))
    hue_b, sat_b = rgb_to_hs(*xy_to_rgb(*b))
    if sat_a <= 0:
        hue_a = hue_b
    if sat_b <= 0:
        hue_b = hue_a
    delta = hue_b - hue_a
    if abs(delta) > 180:
        delta -= math.copysign(360.0, delta)
    return rgb_to_xy(*hs_to_rgb((hue_a + delta * x) % 360, sat_a + (sat_b - sat_a) * x))

def glide_colour(a: Colour, b: Colour, x: float, hue: bool = False) -> Tuple[str, Any]:
    """ (key, value) of the colour at share *x* (0..1) of the way from stop *a* to stop *b*.
    Two colour temperatures glide in mired. Anything else glides in CIE u'v' (a colour temperature is
    placed on the blackbody curve) and is written in the key of the stop that is a colour: of *a*, or of
    *b* when *a* is a colour temperature. *hue*: round the colour wheel instead (not with a colour
    temperature). At a stop, and between two stops with the same value, the value is sent as written. """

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
        xy = _hue_arc(a.xy, b.xy, x)
    else:
        ua, va = xy_to_uv(*a.as_xy())
        ub, vb = xy_to_uv(*b.as_xy())
        xy = uv_to_xy(ua + (ub - ua) * x, va + (vb - va) * x)
    return out.key, _write_colour(out.form, out.key, xy)

def glide_number(a: float, b: float, x: float) -> float:
    """ A straight line from *a* to *b*, *x* kept in 0..1. """

    return a + (b - a) * max(0.0, min(1.0, x))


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
