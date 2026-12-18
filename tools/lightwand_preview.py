#!/usr/bin/env python3
""" Lightwand preview: plays the circadian colour wheel of one room on the real lights through Home Assistant.

A whole day (from --wake to dimmed_by, then a little of the night hold) is played in --minutes. The moments the
colour moves at color_speed (the border zone, offsets closing up and opening) are played in real time, the rest
faster. --circle plays one full turn of the wheel instead, with each light's color_offset, to see how two lights
look together all round.

Settings come from the room in your AppDaemon config (the room's circadian block and each light's circadian
block, as Lightwand reads them). Only lights with color_wheel are played.

    export HA_TOKEN=...            # a long-lived access token of Home Assistant (never stored by this tool)
    python3 tools/lightwand_preview.py --ha-url http://homeassistant.local:8123 \\
        --config /path/to/apps/lightwand.yaml --room living_room \\
        --entity zigbee2mqtt/living_room_strip=light.living_room_strip --minutes 3 --reset

Zigbee2MQTT topics need --entity TOPIC=light.entity_id: the preview talks to Home Assistant.
--light light.x (repeatable) plays only those lights; without --config they get the default look.
--dry prints what would be sent and sends nothing.

While the preview runs, Lightwand sees the lights changed by hand: with take_manual_control they are locked
afterwards. Use --reset (sends the mode reset_<room>) or change the mode when you are done.

Needs Python 3.8+ and PyYAML for a YAML config (pip install pyyaml). A JSON config works without it.
"""
import argparse, importlib.util, json, math, os, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CURVE_PATH = os.path.join(os.path.dirname(HERE), 'apps', 'Lightwand', 'lightwand_curve.py')
LIGHT_LISTS = ('MQTTLights', 'Lights', 'IKEAMQTTLights', 'IKEALights', 'ToggleLights')

def load_curve():
    spec = importlib.util.spec_from_file_location('lightwand_curve', CURVE_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules['lightwand_curve'] = module         # its dataclasses look the module up while it loads
    spec.loader.exec_module(module)
    return module

C = load_curve()

# ---------------------------------------------------------------- config
def load_config(path: str) -> dict:
    """ The AppDaemon config. YAML with PyYAML; '!secret' and other tags are read as text, never resolved. """

    text = open(path, encoding='utf-8').read()
    try:
        import yaml
    except ImportError:
        try:
            return json.loads(text)
        except ValueError:
            sys.exit("PyYAML is needed to read a YAML config: pip install pyyaml")

    class Loader(yaml.SafeLoader):
        pass

    def any_tag(loader, suffix, node):
        if isinstance(node, yaml.ScalarNode):
            return f"<{suffix} {loader.construct_scalar(node)}>"
        return None

    Loader.add_multi_constructor('!', any_tag)
    return yaml.load(text, Loader = Loader) or {}

def room_lights(config: dict, room: str):
    """ [(light name, settings)] of the room's lights with the colour wheel on, and the room's problems. """

    if room not in config or not isinstance(config[room], dict):
        sys.exit(f"Room '{room}' is not in the config. Rooms: {', '.join(k for k, v in config.items() if isinstance(v, dict))}")
    args = config[room]
    room_block = args.get('circadian')
    if room_block is False:
        room_block = None
    found = []
    for key in LIGHT_LISTS:
        for entry in args.get(key) or []:
            if not isinstance(entry, dict) or not entry.get('lights'):
                continue
            light_block = entry.get('circadian')
            if light_block is False:
                continue
            settings, problems = C.resolve_settings(room_block if isinstance(room_block, dict) else None,
                                                    light_block if isinstance(light_block, dict) else None)
            name = str(entry['lights'][0])
            for where, text in problems:
                print(f"WARNING {name} ({where} block): {text}", file = sys.stderr)
            if settings.color_wheel and settings.send_color:
                found.append((name, settings))
    return found

# ---------------------------------------------------------------- times
def hhmm(value: str) -> float:
    parts = [float(p) for p in value.split(':')] + [0, 0]
    return parts[0] * 3600 + parts[1] * 60 + parts[2]

def clock_text(seconds: float) -> str:
    seconds = int(round(seconds)) % 86400
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"

def at(value, sunrise: float, sunset: float):
    """ A circadian time (seconds or 'sunrise + 01:00:00') in seconds, with the given sun. """

    if not C.is_sun_time(value):
        return value
    text = value.strip()
    base = sunrise if text.startswith('sunrise') else sunset
    rest = text[len('sunrise' if text.startswith('sunrise') else 'sunset'):].strip()
    if rest:
        base += (1 if rest[0] == '+' else -1) * hhmm(rest[1:].strip())
    return base

class Light:
    def __init__(self, name, entity, settings, wake, sunrise, sunset):
        self.name, self.entity, self.cfg, self.wake = name, entity, settings, wake
        self.until = C.wheel_morning_until(at(settings.color_morning_until, sunrise, sunset),
                                           at(settings.color_morning_until_orLater, sunrise, sunset))
        self.day = C.make_day(settings, sunrise, sunset, at(settings.wind_down, sunrise, sunset),
                              at(settings.wind_down_orLater, sunrise, sunset))

    def hue(self, t):
        return C.wheel_hue(self.cfg, t, self.wake, self.until, self.cfg.dimmed_by)

    def brightness(self, t, fixed):
        if fixed is not None:
            return fixed
        return max(1, min(254, C.round_half_up(C.brightness_at(self.cfg, self.day, t, self.wake))))

    def windows(self):
        return C.wheel_windows(self.cfg, self.wake, self.until, self.cfg.dimmed_by)

# ---------------------------------------------------------------- Home Assistant
class HomeAssistant:
    def __init__(self, url, token, dry):
        self.url, self.token, self.dry = (url or '').rstrip('/'), token, dry

    def post(self, path, body):
        if self.dry:
            return
        request = urllib.request.Request(self.url + path, json.dumps(body).encode(), method = 'POST', headers = {
            'Authorization': f'Bearer {self.token}', 'Content-Type': 'application/json'})
        urllib.request.urlopen(request, timeout = 10).read()

    def light(self, entity, hue, brightness, transition):
        x, y = C.rim_xy(hue)
        self.post('/api/services/light/turn_on', {'entity_id': entity, 'xy_color': [round(x, 4), round(y, 4)],
                                                  'brightness': brightness, 'transition': transition})

# ---------------------------------------------------------------- playing
def day_times(lights, minutes, step):
    """ [(day time, real seconds to the next one)]: real time inside the windows of colour speed, faster outside. """

    start = min(l.wake for l in lights)
    end = max(l.cfg.dimmed_by for l in lights) + 1800
    windows = sorted(w for l in lights for w in l.windows())
    fast = sum(max(0.0, min(b, end) - max(a, start)) for a, b in windows)
    budget = max(30.0, minutes * 60 - fast)
    rate = max(1.0, (end - start - fast) / budget)        # day seconds per real second outside the windows
    times, t = [], start
    while t < end:
        inside = any(a <= t < b for a, b in windows)
        nxt = t + (step if inside else step * rate)
        if not inside:
            # do not jump over the start of a window
            nxt = min([nxt] + [a for a, _ in windows if a > t])
        times.append((t, (nxt - t) if inside else (nxt - t) / rate))
        t = nxt
    times.append((end, step))
    return times

def circle_times(lights, minutes, step):
    n = max(2, int(minutes * 60 / step))
    return [(k / n, step) for k in range(n + 1)]

def circle_hue(light, share):
    """ One turn from color_morning_end in color_direction, with the light's color_offset: 0 in the border zone,
    closing up over the offset's own size before it and opening after it. """

    cfg = light.cfg
    sign = 1 if cfg.color_direction == 'forward' else -1
    shared = (cfg.color_morning_end + sign * 360 * share) % 360
    if C.wheel_in_zone(shared):
        return shared
    distance = min(min(abs(shared - edge) % 360, 360 - abs(shared - edge) % 360) for edge in (340.0, 0.0))
    size = abs(cfg.color_offset)
    offset = cfg.color_offset if size == 0 or distance >= size else math.copysign(distance, cfg.color_offset)
    return (shared + offset) % 360

def main(argv = None):
    parser = argparse.ArgumentParser(description = __doc__.split('\n\n')[0])
    parser.add_argument('--config', help = 'AppDaemon config (apps.yaml / lightwand.yaml)')
    parser.add_argument('--room', help = 'the room (app name) in the config')
    parser.add_argument('--entity', action = 'append', default = [], metavar = 'NAME=light.entity_id',
                        help = 'Home Assistant entity of a light named otherwise in the config (Zigbee2MQTT topic)')
    parser.add_argument('--light', action = 'append', default = [], metavar = 'light.entity_id',
                        help = 'play only these lights (without --config: the default look)')
    parser.add_argument('--ha-url', help = 'Home Assistant URL, e.g. http://homeassistant.local:8123')
    parser.add_argument('--minutes', type = float, default = 3, help = 'length of the preview (default 3)')
    parser.add_argument('--circle', action = 'store_true', help = 'one full turn of the wheel with the offsets')
    parser.add_argument('--brightness', type = int, help = 'fixed brightness 1-254 (default: the curve)')
    parser.add_argument('--wake', default = '07:00', help = 'when the room leaves night (default 07:00)')
    parser.add_argument('--sunrise', default = '08:00', help = 'sunrise of the day played (default 08:00)')
    parser.add_argument('--sunset', default = '16:00', help = 'sunset of the day played (default 16:00)')
    parser.add_argument('--step', type = float, default = 2, help = 'seconds between commands (default 2)')
    parser.add_argument('--reset', action = 'store_true', help = 'send the mode reset_<room> at the end')
    parser.add_argument('--mode-event', default = 'MODE_CHANGE', help = 'event name of the modes (default MODE_CHANGE)')
    parser.add_argument('--dry', action = 'store_true', help = 'print only, send nothing')
    args = parser.parse_args(argv)

    if args.config and not args.room:
        parser.error('--config needs --room')
    if not args.config and not args.light:
        parser.error('give --config and --room, or --light')
    token = os.environ.get('HA_TOKEN')
    if not args.dry and (not args.ha_url or not token):
        parser.error('--ha-url and the environment variable HA_TOKEN are needed (or use --dry)')
    if args.reset and not args.room:
        parser.error('--reset needs --room')

    wake, sunrise, sunset = hhmm(args.wake), hhmm(args.sunrise), hhmm(args.sunset)
    mapping = dict(item.split('=', 1) for item in args.entity if '=' in item)
    if args.config:
        named = room_lights(load_config(args.config), args.room)
    else:
        default, _ = C.resolve_settings(None, {'color_wheel': True})
        named = [(entity, default) for entity in args.light]
    lights = []
    for name, settings in named:
        entity = mapping.get(name, name if name.startswith('light.') else None)
        if entity is None:
            print(f"skip {name}: give --entity {name}=light.<entity_id>", file = sys.stderr)
            continue
        if args.light and entity not in args.light:
            continue
        lights.append(Light(name, entity, settings, wake, sunrise, sunset))
    if not lights:
        sys.exit('No light with color_wheel to play.')

    ha = HomeAssistant(args.ha_url, token, args.dry)
    print('lights: ' + ', '.join(f"{l.entity} (offset {l.cfg.color_offset:g})" for l in lights), flush = True)
    if args.circle:
        for share, wait in circle_times(lights, args.minutes, args.step):
            parts = []
            for l in lights:
                h = circle_hue(l, share)
                ha.light(l.entity, h, l.brightness(0, args.brightness or 150), wait)
                parts.append(f"{l.entity} {h:5.1f}")
            print(f"turn {share * 100:5.1f}%  " + '  '.join(parts), flush = True)
            time.sleep(0 if args.dry else wait)
    else:
        for t, wait in day_times(lights, args.minutes, args.step):
            parts = []
            for l in lights:
                h, b = l.hue(t), l.brightness(t, args.brightness)
                ha.light(l.entity, h, b, wait)
                parts.append(f"{l.entity} {h:5.1f} {b:3d}")
            print(f"{clock_text(t)}  " + '  '.join(parts), flush = True)
            time.sleep(0 if args.dry else wait)
    if args.reset:
        ha.post(f'/api/events/{args.mode_event}', {'mode': f'reset_{args.room}'})
        print(f"mode reset_{args.room} sent" + (' (dry run)' if args.dry else ''), flush = True)
    else:
        print('done. The lights may be locked by take_manual_control: change the mode or use --reset.', flush = True)

if __name__ == '__main__':
    main()
