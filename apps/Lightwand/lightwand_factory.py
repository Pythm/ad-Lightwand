from lightwand_config import Automation, LightSpec, LightConfig, RoomOptions
from lightwand_lights import Light
from lightwand_lights import MQTTLight
from lightwand_lights import ToggleLight
from lightwand_lights import IKEALight
from lightwand_lights import IKEAMQTTLight

def _follows_curve(spec: LightSpec, room: RoomOptions) -> bool:
    """ True for a light that gets 'state: circadian' without it being written: the room has a
    'circadian' block and the light has neither 'automations' nor 'motionlights' in its YAML (a
    'motionlights' key without a value counts as having it). Never with 'circadian: false' on the light,
    for a switch entity, a ToggleLight or a Z-Wave binary switch topic. """

    if getattr(room, 'circadian', None) is None or getattr(spec, 'circadian', None) is False:
        return False
    if spec.automations is not None or spec.motionlights is not None:
        return False
    if getattr(spec, 'toggle', None):
        return False
    return not any(str(light).startswith('switch.') or 'switch_binary' in str(light) for light in spec.lights)

def resolve_light_config(spec: LightSpec, room: RoomOptions) -> LightConfig:
    """ The settings one light is built from. An option set on the light wins over the room's,
    as does an adaptive switch defined on the light.
    A light that follows the circadian curve of the room by itself gets the entry 'state: circadian'.
    That is decided on what is written in the YAML, before the light adds its fallback entries. """

    def option(name: str):
        return spec.options.get(name, getattr(room, name)) if spec.options else getattr(room, name)

    automations = spec.automations
    if _follows_curve(spec, room):
        automations = [Automation(state = 'circadian')]

    config = LightConfig(
        lights = spec.lights,
        light_modes = spec.light_modes,
        automations = automations,
        motionlight = spec.motionlights,
        lux_constraint = spec.lux_constraint,
        room_lux_constraint = spec.room_lux_constraint,
        conditions = spec.conditions,
        keep_on_conditions = spec.keep_on_conditions,
        HASS_namespace = room.hass_namespace,
        MQTT_namespace = room.mqtt_namespace,
        night_motion = option('night_motion'),
        dim_while_motion = option('dim_while_motion'),
        take_manual_control = option('take_manual_control'),
        verify_if_executed = option('verify_if_executed'),
        random_turn_on_delay = room.random_turn_on_delay,
        adaptive_switch = spec.adaptive_switch or room.adaptive_switch,
        adaptive_sleep_mode = spec.adaptive_sleep_mode or room.adaptive_sleep_mode,
        settle_time = getattr(spec, 'settle_time', 15),
        hold_off_by_hand = room.hold_off_by_hand,
        circadian = (getattr(room, 'circadian', None), getattr(spec, 'circadian', None)),
        hue_path = getattr(spec, 'hue_path', None),
    )
    if getattr(spec, 'toggle', None):
        config.toggle = spec.toggle
        config.num_dim_steps = spec.num_dim_steps
        config.toggle_speed = spec.toggle_speed
        config.prewait_toggle = spec.prewait_toggle
    return config

def make_light(api,
               spec: LightSpec,
               room: RoomOptions,
               weather,
               mqtt_plugin = None,
               ikea: bool = False) -> Light:
    """ Builds the light object for one entry of a light list. The class follows from the list:
    mqtt_plugin for the MQTT lists, a toggle count for ToggleLights, ikea for the IKEA lists. """

    config = resolve_light_config(spec, room)

    if mqtt_plugin is not None:
        mqtt_class = IKEAMQTTLight if ikea else MQTTLight
        return mqtt_class(api, config, weather, mqtt_plugin)

    if config.toggle:
        return ToggleLight(api, config, weather)

    if ikea:
        return IKEALight(api, config, weather)

    return Light(api, config, weather)

def build_light(api,
                spec: LightSpec,
                mqtt_namespace: str,
                hass_namespace: str,
                mqtt_plugin,
                adaptive_switch,
                adaptive_sleep_mode,
                night_motion,
                dim_while_motion,
                take_manual_control,
                verify_if_executed,
                random_turn_on_delay,
                weather,
                ikea: bool = False) -> Light:
    """ make_light with the room options given one by one. """

    room = RoomOptions(
        hass_namespace = hass_namespace,
        mqtt_namespace = mqtt_namespace,
        night_motion = night_motion,
        dim_while_motion = dim_while_motion,
        take_manual_control = take_manual_control,
        verify_if_executed = verify_if_executed,
        random_turn_on_delay = random_turn_on_delay,
        adaptive_switch = adaptive_switch,
        adaptive_sleep_mode = adaptive_sleep_mode,
    )
    return make_light(api, spec, room, weather, mqtt_plugin = mqtt_plugin, ikea = ikea)
