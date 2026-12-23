""" Lightwand by Pythm

    @Pythm / https://github.com/Pythm
"""

__version__ = "2.6.0"

from appdaemon.plugins.hass.hassapi import Hass
from dataclasses import replace
import json
import os
from typing import Optional, Set

from translations_lightmodes import translations
from weather_data import OutdoorWeather

from lightwand_utils import _parse_mode_and_room, cancel_timer_handler, cancel_listen_handler
from lightwand_builder import _convert_dict_to_light_spec
from lightwand_factory import make_light
from lightwand_config import MediaPlayer, RoomOptions, Sensor
import lightwand_bridge
import lightwand_curve

from ast_evaluator import safe_eval_logged

MOTION = ('on', 'open')
NOT_A_STATE = ('unavailable', 'unknown', None)
PRESENCE_DELAY = 600                    # seconds the 'presence' mode is held when 'delay' is not given
_START_WAIT = 3                         # seconds to wait for the device lists of Zigbee2MQTT at start-up
# Media player states: paused / idle hold the media mode for 'paused_delay', the off states for 'delay'.
# Every other state (on, playing, buffering ...) is on. A missing entity (None) is off.
MEDIA_ON, MEDIA_PAUSED, MEDIA_OFF = 0, 1, 2
MEDIA_GROUP = {'paused': MEDIA_PAUSED, 'idle': MEDIA_PAUSED,
               'off': MEDIA_OFF, 'standby': MEDIA_OFF, 'unavailable': MEDIA_OFF, 'unknown': MEDIA_OFF, None: MEDIA_OFF}
_legacy_language_warned:bool = False

class Room(Hass):

    def initialize(self):
        # Set first so terminate() works even if initialize stops early
        self.selector_input = None
        self.selector_input_options:list = []
        self._selector_echo:list = []
        self.weather = None
        self.json_storage = None
        self._curve_lights:list = []        # the lights that use the circadian curve
        self._bridges:list = []             # what Zigbee2MQTT tells about its lights, one per base topic
        self._bridge_warned: Set[str] = set()   # the lists of Zigbee2MQTT that could not be read
        self._media:list[MediaPlayer] = []  # the mediaplayers entries, in list order (first wins)
        self.active_motion_sensors: Set[str] = set()
        self._restored_motion:list[Sensor] = [] # sensors with motion / presence, or in their delay, when the app stopped

        self.mqtt = self.get_plugin_api('MQTT')
        # Namespaces for HASS and MQTT
        self.HASS_namespace:str = self.args.get('HASS_namespace', 'default')
        MQTT_namespace:str = self.args.get('MQTT_namespace', 'mqtt')

        self.roomlight:list = []

        # Legacy way of setting translations. The ModeTranslation app is the preferred way.
        if 'language_file' in self.args or 'lightwand_language' in self.args:
            global _legacy_language_warned
            if not _legacy_language_warned:
                _legacy_language_warned = True
                self.log(
                    "language_file and lightwand_language in a room app is deprecated since 2.3.0. "
                    "Move them to the ModeTranslation app (module: mode_translation) and add "
                    "'dependencies' on it. See the Lightwand README, 'Translating or Changing Modes'.",
                    level = 'WARNING'
                )
            try:
                translations.configure(
                    language_file = self.args.get('language_file', None),
                    language = self.args.get('lightwand_language', None)
                )
            except Exception as e:
                self.log(
                    f"Not able to set language_file {self.args.get('language_file', None)} / "
                    f"lightwand_language {self.args.get('lightwand_language', None)}: {e}",
                    level = 'WARNING'
                )

        self.LIGHT_MODE:str = 'none'
        # All known modes that the room can enter
        self.all_modes: Set[str] = {
            translations.automagical,
            translations.away,
            translations.off,
            translations.night,
            translations.custom,
            translations.fire,
            translations.false_alarm,
            translations.wash,
            translations.reset,
        }
        # Mode to apply when the bed is exited. None: automagical
        self.getOutOfBedMode = None
        self.LIGHT_MODE = translations.automagical

        night_motion:bool = False
        dim_while_motion:bool = False
        self.prevent_off_to_normal:bool = False
        self.prevent_night_to_morning:bool = False

        # Options defined in configurations
        self.roomtype = self.args.get('roomtype', 'normal')

        options = self.args.get('options', [])
        opts = set(options)
        # custom/wash stay valid modes for the room, but a house-wide event does not set them.
        # They are only applied by <mode>_<appName> or by the room's own selector_input.
        self.explicit_custom_wash: bool = (
            'exclude_from_custom' in opts or self.roomtype in ('outdoor', 'bedroom')
        )

        night_motion      = 'night_motion'      in opts or self.roomtype == 'outdoor'
        dim_while_motion  = 'dim_while_motion'  in opts
        take_manual_control = 'take_manual_control' in opts or self.roomtype in ('livingroom', 'kitchen')
        verify_if_executed  = 'verify_if_executed' in opts
        self.prevent_off_to_normal   = 'prevent_off_to_normal' in opts or 'prevent_off_to_automagical' in opts
        self.prevent_night_to_morning = 'prevent_night_to_morning' in opts

        # Bedroom: time window where automagical/reset without room name does not end night
        self.night_lock_start:str = self.args.get('night_lock_start', '10:00:00')
        self.night_lock_end:str = self.args.get('night_lock_end', '05:00:00')

        # Reaction delay to mode
        self.mode_turn_off_delay:int = self.args.get('mode_turn_off_delay', 0)
        self.mode_turn_on_delay:int = self.args.get('mode_turn_on_delay',0)
        self.mode_delay_handler = None
        self._delay_map = {
            translations.away: self.mode_turn_off_delay,
            translations.off: self.mode_turn_off_delay,
            translations.night: self.mode_turn_off_delay,
            translations.automagical: self.mode_turn_on_delay,
            translations.morning: self.mode_turn_on_delay,
        }
        random_turn_on_delay:int = self.args.get('random_turn_on_delay',0)

        # Adaptive Lighting
        adaptive_switch:str = self.args.get('adaptive_switch', None)
        adaptive_sleep_mode:str = self.args.get('adaptive_sleep_mode', None)

        # Presence detection. The 'presence' mode is held for 'delay' seconds after a tracker comes home
        # (default PRESENCE_DELAY; motion and bed sensors default to 0)
        self.trackers = [
            Sensor.from_yaml({'delay': PRESENCE_DELAY, **item}) for item in self.args.get('presence', [])
        ]
        ishome = not self.trackers
        for tracker in self.trackers:
            self.listen_state(self.presence_change, tracker.sensor,
                namespace = self.HASS_namespace,
                tracker = tracker
            )
            if self.get_state(tracker.sensor, namespace = self.HASS_namespace) == 'home':
                ishome = True

        if not ishome:
            self.LIGHT_MODE = translations.away

        # Motion detection
        motion_sensors = [Sensor.from_yaml(item) for item in self.args.get('motion_sensors', [])]
        for sensor in motion_sensors:
            self.listen_state(self.motion_state, sensor.sensor,
                namespace = self.HASS_namespace,
                sensor = sensor
            )

        MQTT_motion_sensors = [Sensor.from_yaml(item) for item in self.args.get('MQTT_motion_sensors', [])]
        for sensor in MQTT_motion_sensors:
            self.mqtt.mqtt_subscribe(sensor.sensor)
            self.mqtt.listen_event(self.MQTT_motion_event, 'MQTT_MESSAGE',
                topic = sensor.sensor,
                namespace = MQTT_namespace,
                sensor = sensor
            )

        self.bed_sensors: list[Sensor] = self._parse_bed_sensors()

        # Weather sensors
        self.weather = OutdoorWeather(
            api = self,
            on_change = self.reactToChange,
            react_blocked = self._mode_delay_running,
            HASS_namespace = self.HASS_namespace,
            MQTT_namespace = MQTT_namespace,
            lux_sensor = self.args.get('OutLux_sensor'),
            lux_sensor_mqtt = self.args.get('OutLuxMQTT'),
            lux_sensor_2 = self.args.get('OutLux_sensor_2'),
            lux_sensor_2_mqtt = self.args.get('OutLuxMQTT_2'),
            room_lux_sensor = self.args.get('RoomLux_sensor'),
            room_lux_sensor_mqtt = self.args.get('RoomLuxMQTT'),
        )

        self.listen_sensors = self.args.get('listen_sensors', [])
        self.mediaplayers:list = self.args.get('mediaplayers', [])

        # Circadian curve: the 'circadian' block of the room. A key without a value is a block with the
        # defaults; without the key (or with false) the room has no block.
        circadian = None
        if self.args.get('circadian', False) is not False:
            circadian = self.args['circadian'] if isinstance(self.args['circadian'], dict) else {}
            _, problems = lightwand_curve.resolve_settings(self.args['circadian'])
            for _, text in problems:
                self.log(f"{self.name}: {text}", level = 'WARNING')

        # (YAML key, light class options). The order is the order the lights are built in.
        light_lists = (
            ('MQTTLights', {'mqtt_plugin': self.mqtt}),
            ('Lights', {}),
            ('ToggleLights', {'toggle': True}),
            ('IKEAMQTTLights', {'mqtt_plugin': self.mqtt, 'ikea': True}),
            ('IKEALights', {'ikea': True}),
        )
        room_options = RoomOptions(
            hass_namespace = self.HASS_namespace,
            mqtt_namespace = MQTT_namespace,
            night_motion = night_motion,
            dim_while_motion = dim_while_motion,
            take_manual_control = take_manual_control,
            verify_if_executed = verify_if_executed,
            random_turn_on_delay = random_turn_on_delay,
            adaptive_switch = adaptive_switch,
            adaptive_sleep_mode = adaptive_sleep_mode,
            # Bedroom: a light Lightwand has on that is turned off by hand stays off until a new mode
            hold_off_by_hand = self.roomtype == 'bedroom',
            circadian = circadian,
        )
        sleep_switches: list = [adaptive_sleep_mode]
        for key, kind in light_lists:
            for raw in self.args.get(key, []):
                light = self._build_light_from_yaml(
                    raw = raw,
                    room = room_options,
                    mqtt_plugin = kind.get('mqtt_plugin'),
                    toggle = kind.get('toggle', False),
                    ikea = kind.get('ikea', False),
                )
                if light is not None:
                    self.roomlight.append(light)
                    sleep_switches.append(raw.get('adaptive_sleep_mode'))
        # Every sleep switch of the room once, also when more lights name the same one
        self._sleep_switches: list = list(dict.fromkeys(switch for switch in sleep_switches if switch))
        self._sleep_switches_on: Optional[bool] = None      # what they were last set to
        self._curve_lights = [light for light in self.roomlight if light._curve is not None]
        self._listen_to_bridges(MQTT_namespace)

        # Makes a list of all valid modes for room
        for light in self.roomlight:
            for mode in light.light_modes:
                if not mode.mode in self.all_modes:
                    self.all_modes.add(mode.mode)
                    modename, roomname = _parse_mode_and_room(mode.mode)
                    if  roomname is not None and roomname != str(self.name):
                        self.log(
                            f"Your mode name: {mode.mode} might get you into trouble. Please do not use mode names with underscore.\n"
                            "You can read more about this change in version 1.4.4 in the documentation. ",
                            level = 'WARNING'
                        )

        self.selector_input = self.args.get('selector_input', None)
        if self.selector_input is not None:
            selector_input_exclude_modes = self.args.get('selector_input_exclude_modes', [])
            self.run_in(self.setup_selector_input, 30, selector_input_exclude_modes = selector_input_exclude_modes)

        # Persistent storage for storing mode and lux data.
        # Written only here (new file), in terminate() and once after a start that restored motion, to spare SD cards.
        legacy_storage = None
        if 'json_path' in self.args:
            json_dir = str(self.args['json_path'])
            if not json_dir.endswith(os.sep):
                # Before 2.4.0 the file name was appended without a separator
                legacy_storage = f"{json_dir}{self.name}.json"
        else:
            json_dir = os.path.join(str(self.AD.config_dir), 'persistent', 'lightwand')
        self.json_storage = os.path.join(json_dir, f"{self.name}.json")

        storage = self.json_storage
        if (
            legacy_storage is not None
            and not os.path.exists(self.json_storage)
            and os.path.exists(legacy_storage)
        ):
            storage = legacy_storage
        lightwand_data = self._read_json(storage)
        if lightwand_data is None:
            self._write_json()
        else:
            self._restore_from_json(lightwand_data)
            self._restore_motion(lightwand_data.get('motion'), [*motion_sensors, *MQTT_motion_sensors, *self.trackers])
            if storage != self.json_storage:
                self._write_json()

        # Listen sensors for when to update lights
        for sensor in self.listen_sensors:
            self.listen_state(self.state_changed, sensor,
                namespace = self.HASS_namespace
            )

        # Media players for setting mediaplayer mode. A window is not kept over a restart.
        for mediaplayer in self.mediaplayers:
            player = MediaPlayer.from_yaml(mediaplayer)
            player.group = MEDIA_GROUP.get(self.get_state(player.entity, namespace = self.HASS_namespace), MEDIA_ON)
            self._media.append(player)
            self.listen_state(self._media_change, player.entity,
                namespace = self.HASS_namespace,
                player = player
            )

        # Verifies your room names
        modename, roomname = _parse_mode_and_room(str(self.name))
        if roomname is not None:
            self.log(
                f"Your app name: {self.name} might get you into trouble. Please do not use names with underscore.\n"
                "You can read more about this change in version 1.4.4 in the documentation.",
                level = 'WARNING'
            )

        # Sets lights at startup. A room with Zigbee2MQTT lights on the circadian curve waits for the lists that
        # tell what its lights can do: they come after initialize has started, and the first commands would
        # miss brightness or colour
        self._set_sleep_switches()
        if not self._bridges:
            self.check_mediaplayers_off()

        """ This listens to events fired as MODE_CHANGE with data beeing mode = 'yourmode'
            self.fire_event('MODE_CHANGE', mode = 'normal')
            If you already have implemented someting similar in your Home Assistant setup you can easily change
            MODE_CHANGE in translation.json to receive whatever data you are sending """
        self.listen_event(self.mode_event, translations.MODE_CHANGE,
            namespace = self.HASS_namespace
        )

        if self._bridges:
            self.run_in(self._start_after_wait, _START_WAIT, motion_sensors = motion_sensors)
        else:
            self._start_motion(motion_sensors)

    def _start_after_wait(self, **kwargs) -> None:
        """ The start-up commands of a room that waited for the lists of Zigbee2MQTT. """

        self.check_mediaplayers_off()
        self._start_motion(kwargs['motion_sensors'])

    def _start_motion(self, motion_sensors: list) -> None:
        """ Initialize sensors with correct state. """

        for sensor in motion_sensors:
            if self.get_state(sensor.sensor, namespace = self.HASS_namespace) in MOTION:
                motion_data:dict = {'occupancy': True}
                self._process_sensor(sensor, motion_data)

        # Motion / presence from before the restart that is not there now: the whole delay runs again and ends it
        # as always. Not for a sensor that has reported since the start
        if not self._restored_motion:
            return
        detected = {sensor.sensor for sensor in self._restored_motion if sensor.last_state is True}
        for sensor in self._restored_motion:
            if (
                sensor.sensor in self.active_motion_sensors
                and sensor.sensor not in detected
                and sensor.handler is None
            ):
                sensor.handler = self.run_in(self.MotionEnd, sensor.delay, sensor = sensor)
        self._restored_motion = []
        # Used once: after a power cut the file must not bring back motion from an earlier stop
        self._write_json(with_motion = False)

    def _restore_motion(self, stored, sensors: list) -> None:
        """ Motion / presence that was active, or in its delay, when the app stopped is active again, so the lights
        it has set find their way back to the mode of the room. _start_motion starts the delay.
        *stored*: the names from the room's JSON, *sensors*: all motion sensors and trackers of the room. """

        if not isinstance(stored, list):
            return
        self._restored_motion = [sensor for sensor in sensors if sensor.sensor in stored]
        self.active_motion_sensors.update(sensor.sensor for sensor in self._restored_motion)

        # Presence alone does not count as motion for a light
        if all(sensor in self.trackers for sensor in self._restored_motion):
            return
        is_night_mode = self.LIGHT_MODE.startswith(translations.night)
        for light in self.roomlight:
            if self._motion_applies(light, is_night_mode):
                light.motion = True
                light._schedule_active_list()

    def _build_light_from_yaml(self, raw: dict, room: RoomOptions, mqtt_plugin = None,
                               toggle: bool = False, ikea: bool = False):
        """ Builds one light from a MQTTLights / Lights / ToggleLights / IKEA*Lights entry.
        *room*: the options every light of the room gets.
        Returns None when enable_light_control says the light is not to be controlled. """

        if 'enable_light_control' in raw:
            light_control_state = raw.get(str('light_control_state'), 'on')
            if self.get_state(raw['enable_light_control'], namespace = self.HASS_namespace) != light_control_state:
                return None

        spec = _convert_dict_to_light_spec(raw)
        if toggle:
            spec.toggle = raw.get('toggle', 3)
            spec.num_dim_steps = raw.get('num_dim_steps', 3)
            spec.toggle_speed = raw.get('toggle_speed', 1)
            spec.prewait_toggle = raw.get('prewait_toggle', 0)
            # Toggle lights have no brightness to check
            room = replace(room, take_manual_control = False, verify_if_executed = False)
            room = replace(room, hold_off_by_hand = False)
        return make_light(api = self,
                          spec = spec,
                          room = room,
                          weather = self.weather,
                          mqtt_plugin = mqtt_plugin,
                          ikea = ikea)

    def _listen_to_bridges(self, MQTT_namespace: str) -> None:
        """ Circadian curve: listens to the retained device and group lists of Zigbee2MQTT, which tell what
        its lights can do. Once per list for the whole room, and nothing without such lights. """

        topics = [topic for light in self._curve_lights if (topic := light._curve_bridge_topic()) is not None]
        for base in dict.fromkeys(base for topic in topics for base in lightwand_bridge.bases(topic)):
            bridge = lightwand_bridge.Bridge(base)
            self._bridges.append(bridge)
            for kind in (lightwand_bridge.DEVICES, lightwand_bridge.GROUPS):
                list_topic = f"{base}/{kind}"
                self.mqtt.listen_event(self._bridge_event, 'MQTT_MESSAGE',
                    topic = list_topic,
                    namespace = MQTT_namespace,
                    bridge = bridge,
                    kind = kind
                )
                # The broker sends the retained list to a new subscription only, and AppDaemon does not
                # subscribe again to a topic it has: without the unsubscribe only the first room would get
                # the list, and none after a reload. The listener comes first, so the answer is not missed.
                try:
                    self.mqtt.mqtt_unsubscribe(list_topic, namespace = MQTT_namespace)
                except Exception:
                    pass    # at worst the lights are learned from their reports
                self.mqtt.mqtt_subscribe(list_topic, namespace = MQTT_namespace)

    def _bridge_event(self, event_name, data, **kwargs) -> None:
        """ A device or group list of Zigbee2MQTT: at start-up (retained) and when Zigbee2MQTT changes it.
        It is read once here; every light on the curve then gets what it can do. """

        bridge: lightwand_bridge.Bridge = kwargs['bridge']
        list_topic = f"{bridge.base}/{kwargs['kind']}"
        try:
            if not bridge.update(kwargs['kind'], data['payload']):
                return
        except Exception as e:
            if list_topic not in self._bridge_warned:
                self._bridge_warned.add(list_topic)
                self.log(f"Not able to read {list_topic}: {e}. What the lights can do is kept as it was.", level = 'WARNING')
            return
        self._bridge_warned.discard(list_topic)
        for light in self._curve_lights:
            topic = light._curve_bridge_topic()
            if topic is not None:
                answers = (bridge.abilities(topic) for bridge in self._bridges)
                light._curve_set_abilities(next((answer for answer in answers if answer is not None), None))

    def _parse_bed_sensors(self):
        raw = self.args.get('bed_sensors', [])
        parsed = []

        for entry in raw:
            if isinstance(entry, str):
                parsed.append(Sensor(sensor=entry))
            elif isinstance(entry, dict):
                parsed.append(Sensor(**entry))
            else:
                self.log(
                    f"bed_sensors entry must be a string or dict, got {type(entry)}: {entry}"
                )

        return parsed

    def setup_selector_input(self, **kwargs):
        """ Setup the selector input for the room mode """

        selector_input_exclude_modes = kwargs.get('selector_input_exclude_modes', [])
        exclude = {translations.fire, translations.false_alarm, translations.reset ,'presence'} | set(selector_input_exclude_modes)
        self.selector_input_options = [m for m in self._ordered_modes() if m not in exclude]

        self.call_service("input_select/set_options",
            entity_id = self.selector_input,
            options = self.selector_input_options,
            namespace = self.HASS_namespace
        )
        self.listen_state(self.mode_update_from_selector, self.selector_input,
            namespace = self.HASS_namespace
        )


        """ End initial setup for Room """

    def _ordered_modes(self) -> list:
        """ all_modes in a stable order: built-in modes first, then the light modes as configured. """

        ordered = [
            translations.automagical,
            translations.away,
            translations.off,
            translations.night,
            translations.custom,
            translations.fire,
            translations.false_alarm,
            translations.wash,
            translations.reset,
        ]
        for light in self.roomlight:
            ordered.extend(mode.mode for mode in light.light_modes)
        modes = [m for m in dict.fromkeys(ordered) if m in self.all_modes]
        return modes + sorted(m for m in self.all_modes if m not in modes)

    def _read_json(self, path:str):
        """ Returns the stored data, or None if there is no usable file. """

        try:
            with open(path, 'r') as json_read:
                lightwand_data = json.load(json_read)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            self.log(f"Ignoring {path}, not able to read it: {e}", level = 'WARNING')
            return None
        if not isinstance(lightwand_data, dict) or 'mode' not in lightwand_data:
            self.log(f"Ignoring {path}, it has no stored mode: {lightwand_data!r}", level = 'WARNING')
            return None
        return lightwand_data

    def _restore_from_json(self, lightwand_data:dict) -> None:
        mode = lightwand_data['mode']
        # Unknown modes (renamed, translation changed, 'normal' from before 2.1.0) and reset start as automagical
        if not isinstance(mode, str) or mode not in self.all_modes or mode == translations.reset:
            self.log(f"Stored mode {mode!r} is not a mode for {self.name}. Starting in {translations.automagical}", level = 'INFO')
            mode = translations.automagical
        self.LIGHT_MODE = mode

        remember = lightwand_data.get('remember')
        if isinstance(remember, dict):
            for light in self.roomlight:
                light._once_import(remember.get(light.lights[0]))

        # Circadian curve: the start of the day of each light (only used when it is from today)
        circadian = lightwand_data.get('circadian')
        if isinstance(circadian, dict):
            for light in self._curve_lights:
                light._curve_import(circadian.get(light.lights[0]))

        # Stored lux is only a fallback until an own lux sensor has reported
        if 'lux' in lightwand_data and not self.weather._own_lux_reporting():
            try:
                self.weather.out_lux = float(lightwand_data['lux'])
            except (TypeError, ValueError):
                pass

    def _write_json(self, with_motion: bool = True) -> None:
        if getattr(self, 'json_storage', None) is None:
            return
        weather = getattr(self, 'weather', None)
        lightwand_data = {
            'mode' : getattr(self, 'LIGHT_MODE', translations.automagical),
            'lux' : weather.out_lux if weather is not None else None
        }
        # Motion / presence that is active or in its delay
        motion = sorted(getattr(self, 'active_motion_sensors', ()))
        if motion and with_motion:
            lightwand_data['motion'] = motion
        # States 'set_once' / 'remember': last full send and the light_data stored from the lights
        remember: dict = {}
        for light in getattr(self, 'roomlight', []):
            try:
                data = light._once_export()
            except Exception:
                data = None
            if data:
                remember[light.lights[0]] = data
        if remember:
            lightwand_data['remember'] = remember
        # Circadian curve: the start of the day of each light
        circadian: dict = {}
        for light in getattr(self, '_curve_lights', []):
            try:
                data = light._curve_export()
            except Exception:
                data = None
            if data:
                circadian[light.lights[0]] = data
        if circadian:
            lightwand_data['circadian'] = circadian
        tmp_storage = f"{self.json_storage}.tmp"
        try:
            os.makedirs(os.path.dirname(self.json_storage) or '.', exist_ok = True)
            with open(tmp_storage, 'w') as json_write:
                json.dump(lightwand_data, json_write, indent = 4)
            os.replace(tmp_storage, self.json_storage)
        except Exception as e:
            self.log(f"Not able to store to {self.json_storage} : {e}", level = 'WARNING')

    def terminate(self) -> None:
        """ Writes out data to persistent storage before terminating. """

        self._write_json()

        if getattr(self, 'selector_input', None) is not None:
            try:
                self.call_service("input_select/set_options",
                    entity_id = self.selector_input,
                    options = self.LIGHT_MODE,
                    namespace = self.HASS_namespace
                )
            except Exception as e:
                self.log(f"Not able to set options for {self.selector_input} : {e}", level = 'WARNING')

    def mode_event(self, event_name, data, **kwargs) -> None:
        """ New mode events. Updates lights if conditions are met. """

        mode = data.get('mode') if isinstance(data, dict) else None
        if not isinstance(mode, str) or not mode:
            self.log(f"{event_name} without a valid mode: {data}", level = 'DEBUG')
            return

        modename, roomname = _parse_mode_and_room(mode)
        if roomname is not None and roomname != str(self.name):
            return

        if (
            roomname is None
            and self.explicit_custom_wash
            and modename in (translations.custom, translations.wash)
        ):
            self.log(f"{self.name} is excluded from {modename} unless {modename}_{self.name} is used", level = 'DEBUG')
            return

        if modename == translations.fire:
            # Fire is applied at once, regardless of any block, bed or delay
            self._apply_mode(modename)
            return

        if modename not in self.all_modes:
            if modename == translations.morning:
                modename = translations.automagical
            else:
                return

        if (
            self.LIGHT_MODE == translations.off
            and modename in (translations.automagical, translations.morning)
            and self.prevent_off_to_normal
        ):
            return

        if self.LIGHT_MODE.startswith(translations.night):
            # A full block on automations to take room out of night
            if (
                modename in (translations.morning, translations.automagical)
                and self.prevent_night_to_morning
            ):
                return
            # A block to prevent user or automation to take room out of night unless _roomname is provided
            if (
                modename in (translations.automagical, translations.reset) and
                roomname is None and
                self.roomtype == 'bedroom' and
                self.now_is_between(self.night_lock_start, self.night_lock_end)
            ):
                self.log(f"Night lock: {self.name} stays in night, ignores {modename}") ###
                return
            # Waiting for bedsensors to be empty before ending night
            if (
                not modename.startswith(translations.night)
                and modename != translations.off
                and self._bed_occupied()
            ):
                self._start_bed_wait(modename)
                return

        self._apply_mode(modename)

    def _apply_mode(self, modename:str) -> None:
        """ Sets the room mode from a mode event, with the mode delay if defined. """

        self._cancel_bed_wait()
        cancel_timer_handler(ADapi = self, handler = self.mode_delay_handler)
        self.mode_delay_handler = None

        old_mode = self.LIGHT_MODE
        self.LIGHT_MODE = modename
        self._curve_day_start(old_mode, modename)

        delay = self._delay_map.get(modename, 0)
        if delay > 0:
            self.mode_delay_handler = self.run_in(self.set_Mode_with_delay, delay)
            return

        self.reactToChange()

        if modename == translations.reset:
            self.LIGHT_MODE = translations.automagical

        self._set_selector_input()

    def _curve_day_start(self, old_mode: str, new_mode: str) -> None:
        """ Circadian curve: the room leaves a night mode for any mode except another night mode, off or
        away. That starts the day of the lights on the curve. Called where the room mode is set, before
        the lights are told about the new mode. """

        if not self._curve_lights or not old_mode.startswith(translations.night):
            return
        if new_mode.startswith(translations.night) or new_mode in (translations.off, translations.away):
            return
        now = self.datetime().replace(tzinfo = None)
        for light in self._curve_lights:
            light._curve_start_event(now)

    def _set_selector_input(self) -> None:
        # Options are empty until setup_selector_input has run
        if self.selector_input is not None and self.LIGHT_MODE in self.selector_input_options:
            # Remember what Lightwand wrote, so the state change it causes is not taken as a user selection
            if not self._selector_echo or self._selector_echo[-1] != self.LIGHT_MODE:
                self._selector_echo.append(self.LIGHT_MODE)
            try:
                self.call_service("input_select/select_option",
                    entity_id = self.selector_input,
                    option = self.LIGHT_MODE,
                    namespace = self.HASS_namespace
                )
            except Exception as e:
                self.log(f"Could not set mode to {self.selector_input}. Error: {e}", level = 'DEBUG')

    def mode_update_from_selector(self, entity, attribute, old, new, kwargs) -> None:
        """ Updates mode based on HA selector update. """

        if new in NOT_A_STATE or not isinstance(new, str):
            self.log(f"Ignoring {new} from {entity}", level = 'DEBUG')
            return
        if new in self._selector_echo:
            # Written by Lightwand. Echoes arrive in the order they were written
            del self._selector_echo[:self._selector_echo.index(new) + 1]
            return
        self._selector_echo.clear()

        modename, roomname = _parse_mode_and_room(new)
        if roomname is not None and roomname != str(self.name):
            return
        if modename not in self.all_modes:
            self.log(f"Ignoring {new} from {entity}: not a mode for {self.name}", level = 'DEBUG')
            return
        if modename == translations.automagical:
            modename = translations.reset
        if modename == self.LIGHT_MODE:
            return

        self._cancel_bed_wait()
        old_mode = self.LIGHT_MODE
        self.LIGHT_MODE = modename
        self._curve_day_start(old_mode, modename)
        self.reactToChange()

        if modename == translations.reset:
            self.LIGHT_MODE = translations.automagical

    def set_Mode_with_delay(self, kwargs):
        """ Sets mode with defined delay. """

        cancel_timer_handler(ADapi = self, handler = self.mode_delay_handler)
        self.mode_delay_handler = None

        self.reactToChange()

        if self.LIGHT_MODE == translations.reset:
            self.LIGHT_MODE = translations.automagical

        self._set_selector_input()

        # Motion and presence
    def motion_state(self, entity, attribute, old, new, **kwargs) -> None:
        """ Listens to motion state. """

        sensor: Sensor = kwargs['sensor']
        if new in MOTION:
            motion_data:dict = {'occupancy': True}
        else:
            motion_data:dict = {'occupancy': False}

        self._process_sensor(sensor, motion_data)

    def MQTT_motion_event(self, event_name, data, **kwargs) -> None:
        """ Listens to motion MQTT event.  """

        try:
            motion_data = json.loads(data['payload'])
        except (KeyError, TypeError, ValueError) as e:
            self.log(f"Not able to read motion payload {data}: {e}", level = 'DEBUG')
            return
        if not isinstance(motion_data, dict):
            self.log(f"Motion payload is not a json object: {data}", level = 'DEBUG')
            return
        sensor: Sensor = kwargs['sensor']

        """ Test your MQTT settings. Uncomment line below to get logging when motion detected """
        #self.log(f"Motion detected: {sensor} Motion Data: {motion_data}") # FOR TESTING ONLY

        self._process_sensor(sensor, motion_data)

    def _process_sensor(self, sensor: Sensor, motion_data):
        match motion_data:
            case {'occupancy': True}:
                self._activate(sensor)

            case {'occupancy': False}:
                if sensor.last_state is not False:
                    self._deactivate(sensor)

            case {'value': 8}:
                self._activate(sensor)

            case {'value': 0}:
                if sensor.last_state is not False:
                    self._deactivate(sensor)

            case {'contact': False}:
                self._activate(sensor)

            case {'contact': True}:
                if sensor.last_state is not False:
                    self._deactivate(sensor)

    def _activate(self, sensor: Sensor) -> None:
        constraints_ok = True
        if sensor.constraints is not None:
            constraints_ok = safe_eval_logged(sensor.sensor, sensor.constraints, {'self': self}, self.log)

        if not constraints_ok:
            return

        self.active_motion_sensors.add(sensor.sensor)
        cancel_timer_handler(ADapi = self, handler = sensor.handler)
        sensor.handler = None
        sensor.last_state = True
        self._newMotion()

    def _deactivate(self, sensor: Sensor) -> None:
        cancel_timer_handler(ADapi = self, handler = sensor.handler)
        sensor.handler = None
        sensor.last_state = False
        sensor_delay:int = getattr(sensor, 'delay', 60)
        sensor.handler = self.run_in(self.MotionEnd, sensor_delay, sensor = sensor)

    def _newMotion(self) -> None:
        if not self.check_mediaplayers_off():
            return
        is_night_mode = self.LIGHT_MODE.startswith(translations.night)

        for light in self.roomlight:
            use_motion = self._decide_to_activate_motion(
                light,
                is_night_mode
            )
            if use_motion:
                light.setMotion(lightmode=self.LIGHT_MODE)

    def out_of_bed(self, entity, attribute, old, new, **kwargs) -> None:
        """ Check if all bed sensors are empty and if so change to the pending mode. """

        if self._bed_occupied():
            return
        modename = self.getOutOfBedMode or translations.automagical
        self.log(f"Bed exited: {self.name} changes to {modename}") ###
        self._cancel_bed_wait()

        old_mode = self.LIGHT_MODE
        self.LIGHT_MODE = modename
        self._curve_day_start(old_mode, modename)
        self.reactToChange()

        if self.LIGHT_MODE == translations.reset:
            self.LIGHT_MODE = translations.automagical

        self._set_selector_input()

    def _bed_occupied(self) -> bool:
        """Return True if any bed sensor reports 'on' and its constraints are met."""

        return any(
            self.get_state(sensor.sensor, namespace = self.HASS_namespace) == 'on'
            and safe_eval_logged(sensor.sensor, sensor.constraints, {'self': self}, self.log)
            for sensor in self.bed_sensors
        )

    def _start_bed_wait(self, modename:str) -> None:
        """ Room stays in night until the bed is exited, then applies *modename* (newest wins). """

        self._cancel_bed_wait()
        self.log(f"Bed occupied: {self.name} stays in night, {modename} waits until the bed is exited") ###
        for sensor in self.bed_sensors:
            sensor.handler = self.listen_state(
                self.out_of_bed,
                sensor.sensor,
                new = 'off',
                duration = sensor.delay,
                namespace = self.HASS_namespace,
                sensor = sensor,
            )
        self.getOutOfBedMode = modename

    def _cancel_bed_wait(self) -> None:
        """ Ends waiting for the bed to be exited and drops the pending mode. """

        for sensor in self.bed_sensors:
            cancel_listen_handler(ADapi = self, handler = sensor.handler)
            sensor.handler = None
        self.getOutOfBedMode = None

    def presence_change(self, entity, attribute, old, new, **kwargs) -> None:
        """ Listens to tracker/person state change. """

        tracker: Sensor = kwargs['tracker']

        # A tracker that drops out (HA restart, glitch) has not left
        if new in NOT_A_STATE:
            return

        if new == 'home':
            constraints_ok = True
            if tracker.constraints is not None:
                constraints_ok = safe_eval_logged(tracker.sensor, tracker.constraints, {'self': self}, self.log)

            if self.LIGHT_MODE in (translations.automagical, translations.away) and self.check_mediaplayers_off():
                self.LIGHT_MODE = translations.automagical
                self._set_selector_input()

            if not constraints_ok or 'presence' not in self.all_modes:
                self.reactToChange()
                return

            else:
                self.active_motion_sensors.add(tracker.sensor)
                cancel_timer_handler(ADapi = self, handler = tracker.handler)
                tracker.handler = None
                for light in self.roomlight:
                    light._set_overlay_mode('presence')
                tracker_delay:int = getattr(tracker, 'delay', 300)
                tracker.handler = self.run_in(self.MotionEnd, tracker_delay, sensor = tracker)
                return

        elif old == 'home':
            for tracker in self.trackers:
                if self.get_state(tracker.sensor, namespace = self.HASS_namespace) == 'home':
                    self.reactToChange()
                    return
            if self.LIGHT_MODE not in (translations.off, translations.custom):
                self._cancel_bed_wait()
                self.LIGHT_MODE = translations.away
                self.reactToChange()
                self._set_selector_input()
                return

        self.reactToChange()

    def MotionEnd(self, **kwargs) -> None:
        """ Motion / Presence countdown ended. Turns lights back to current mode. """

        sensor: Sensor = kwargs['sensor']
        self.active_motion_sensors.discard(sensor.sensor)
        cancel_timer_handler(ADapi = self, handler = sensor.handler)
        sensor.handler = None
        
        if self.active_motion_sensors:
            return
        # State manual for the motion: motion end leaves the light as it is
        is_night_mode = self.LIGHT_MODE.startswith(translations.night)
        manual = [
            light for light in self.roomlight
            if light.motion
            and self._motion_applies(light, is_night_mode)
            and light.is_manual(lightmode = self.LIGHT_MODE, motion = True)
        ]
        # Motion has ended also when a media player is on
        for light in self.roomlight:
            light.motion = False
            light.last_motion_brightness = 0
        if self.check_mediaplayers_off():
            for light in self.roomlight:
                if light not in manual:
                    light.setLightMode(lightmode = self.LIGHT_MODE)

    def state_changed(self, entity, attribute, old, new, kwargs) -> None:
        """ Update light settings when state of a HA entity is updated. """

        self.reactToChange()

    def _mode_delay_running(self) -> bool:
        return self.mode_delay_handler is not None and self.timer_running(self.mode_delay_handler)

    def reactToChange(self):
        """ This function is called when a sensor has new values and based upon mode and if motion is detected,
            it will either call 'setMotion' or 'setLightMode' to adjust lights based on the updated sensors. """

        self._set_sleep_switches()
        if not self.check_mediaplayers_off():
            return

        is_night_mode = self.LIGHT_MODE.startswith(translations.night)

        for light in self.roomlight:
            use_motion = self._decide_to_activate_motion(
                light,
                is_night_mode
            )
            if use_motion:
                light.setMotion(lightmode=self.LIGHT_MODE)
            else:
                light.setLightMode(lightmode = self.LIGHT_MODE)

    def _set_sleep_switches(self) -> None:
        """ Adaptive Lighting: the sleep switches of the room are on in a night mode and off in any other mode.
        Called at start and before the lights are told about a new mode. Sends only when that changes. """

        night = self.LIGHT_MODE.startswith(translations.night)
        if night == self._sleep_switches_on:
            return
        self._sleep_switches_on = night
        for switch in self._sleep_switches:
            if night:
                self.turn_on(switch, namespace = self.HASS_namespace)
            else:
                self.turn_off(switch, namespace = self.HASS_namespace)

    def _decide_to_activate_motion(self,
                                   light,
                                   is_night_mode: bool,
    ) -> bool:
        """ Decide which mode to use for a single light. """

        if not self.active_motion_sensors:
            return False

        return self._motion_applies(light, is_night_mode)

    def _motion_applies(self, light, is_night_mode: bool) -> bool:
        """ True if motion steers *light* in the current mode. """

        if is_night_mode and not light.night_motion:
            return False

        if self.LIGHT_MODE in (translations.off, translations.custom):
            return False

        if self.LIGHT_MODE == translations.away and self.roomtype not in ('outdoor', 'hallway'):
            return False

        return bool(light.motionlight)

        # Media Player / sensors
    def _media_change(self, entity, attribute, old, new, **kwargs) -> None:
        """ A media player changed state. Only a move between the groups on / paused / off does anything.
            On -> paused starts the paused window (paused_delay), on -> off the off window (delay), paused -> off
            replaces a paused window with the off window. Off -> paused keeps a running window. While a window
            runs the room keeps the media mode; back on inside it cancels the window. """

        player: MediaPlayer = kwargs['player']
        group = MEDIA_GROUP.get(new, MEDIA_ON)
        if group == player.group:
            return
        was = player.group
        player.group = group

        if group == MEDIA_ON:
            if player.handler is not None:
                cancel_timer_handler(ADapi = self, handler = player.handler)
                player.handler = None
            player.paused_window = False
            self.media_on(entity, attribute, old, new, {})
            return

        if was == MEDIA_ON:
            window = player.paused_delay if group == MEDIA_PAUSED else player.delay
        elif group == MEDIA_OFF and player.paused_window:
            window = player.delay
            cancel_timer_handler(ADapi = self, handler = player.handler)
            player.handler = None
            player.paused_window = False
        else:
            # Off -> paused keeps a running window. Without a window the player was not in media
            return

        if window > 0:
            player.paused_window = group == MEDIA_PAUSED
            player.handler = self.run_in(self._media_window_end, window, player = player)
        else:
            self.media_off(entity, attribute, old, new, {})

    def _media_window_end(self, **kwargs) -> None:
        """ The player has been paused / off for its window: the media mode ends. """

        player: MediaPlayer = kwargs['player']
        if player.group == MEDIA_ON:
            return
        player.handler = None
        player.paused_window = False
        self.media_off(player.entity, 'state', None, None, {})

    def media_on(self, entity, attribute, old, new, kwargs) -> None:
        if self.LIGHT_MODE == translations.morning:
            self.LIGHT_MODE = translations.automagical
            self._set_selector_input()
        self.check_mediaplayers_off()

    def media_off(self, entity, attribute, old, new, kwargs) -> None:
        self.reactToChange()

    def check_mediaplayers_off(self) -> bool:
        """ Returns true if media player sensors is off or self.LIGHT_DATA != 'normal'/'night'.
            If not it updates lightmode to the first detected media player. """

        if self.LIGHT_MODE in (translations.automagical, translations.reset) or self.LIGHT_MODE.startswith(translations.night):
            for player in self._media:
                # On, or paused / off inside its window
                if player.group == MEDIA_ON or player.handler is not None:
                    force_change = self.LIGHT_MODE == translations.reset
                    for light in self.roomlight:
                        if ((light.checkConditions(light.conditions) and light.checkLuxConstraints()) or
                            light.current_keep_on_Condition or
                            light.is_manual(lightmode = player.mode)
                        ):
                            # Turned off here for lux / conditions: that off stored no conditions, so the
                            # light would dedupe against the old ones and stay off. Send the media mode again.
                            force_light = force_change or light._media_turned_off
                            light._media_turned_off = False
                            light._set_overlay_mode(player.mode, force_change = force_light, reset = force_change)
                        else:
                            if force_change:
                                light._end_manual_override('reset', resend = True)
                            if not light.manual_override:
                                # A light in manual override is left as it is
                                light.turn_off_lights()
                                light._media_turned_off = True

                    return False
        return True