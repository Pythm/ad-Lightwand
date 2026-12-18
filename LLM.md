# ad-Lightwand: notes for an AI assistant

Read this with [README.md](README.md). The workflow for finding the user's real entity ids (token, `ha_snapshot.py`, asking when several match) is in the [Pythm_AppdaemonApps LLM guide](https://github.com/Pythm/Pythm_AppdaemonApps/blob/master/LLM_GUIDE.md). Follow its rules: use ids from the index only, ask when several match, one app per `apps.yaml` edit, back up first, no commit or push unasked.

## What the app does

One Lightwand app is one room (`class: Room`). It turns the lights of the room on, off and to a brightness or colour from:
- the room's **mode** (a `MODE_CHANGE` event, or the room's `selector_input`),
- timed entries (`automations`), motion (`motionlights`), presence trackers, media players and bed sensors,
- outdoor and room lux, and rain from the [ad-Weather](https://github.com/Pythm/ad-Weather) app,
- a built-in circadian curve (2.6.0 and later).

It does not send modes itself. Something else (ModeManagement, Home Assistant scripts, the user) sends them.

## ALWAYS ask the user first

Ask these before you write a room. Never decide them from entity names alone.

1. **Who sends the modes, and which names?** ModeManagement, Home Assistant scripts, or nothing. Do they use a night mode (`night` or a name starting with `night`)? Translated names or another event name (then the `ModeTranslation` app is needed, see Modes)?
2. **Which entries in the light lists are plugs or switches?** They get only `turn_on` / `turn_off` (see Rules).
3. **Which bulbs ignore the `transition` when brightness and colour come in one command?** IKEA Trådfri does. Only those go in `IKEALights` / `IKEAMQTTLights`.
4. **Home Assistant entity or Zigbee2MQTT topic for each light?** This decides the list and the keys in `light_data`.
5. **Does anything else change these lights?** A wake-up light, Adaptive Lighting, scenes, another app. This matters for `take_manual_control`, `set_once` and `remember`.
6. **Should a change by hand be kept?** That is `take_manual_control`. It is on by default in `roomtype: kitchen` and `livingroom`.
7. **Circadian curve or fixed times?** The curve needs a night mode.
8. **Motion:** which sensors, how long the light stays on after motion (`delay`), and should motion work at night (`night_motion`)?
9. **Lux:** should the light stay off when it is bright outside (`lux_constraint`) or in the room (`room_lux_constraint`)?

## Config (apps.yaml)

```yaml
livingroom:                           # app name = room name. No underscore in it
  module: lightwand
  class: Room
  # everything below is optional
  roomtype: livingroom
  options:
    - night_motion
  circadian:
    kelvin_warm: 2200
    kelvin_cool: 5000
  motion_sensors:
    - motion_sensor: binary_sensor.living_room_motion
      delay: 120
  Lights:
    - lights:
      - light.living_room_ceiling       # follows the curve
  MQTTLights:
    - lights:
      - zigbee2mqtt/living_room_plug
      circadian: false                  # a plug without automations would follow the curve
```

A room without any light list starts, but does nothing.

### Room keys

| Key | Default | What it is |
|---|---|---|
| `module`, `class` | required | `lightwand`, `Room` |
| `HASS_namespace` | `default` | |
| `MQTT_namespace` | `mqtt` | |
| `roomtype` | `normal` | `outdoor`, `bedroom`, `hallway`, `livingroom`, `kitchen`. See README "Room Types" |
| `options` | none | List: `exclude_from_custom`, `night_motion`, `dim_while_motion`, `take_manual_control`, `verify_if_executed`, `prevent_off_to_automagical`, `prevent_night_to_morning` |
| `night_lock_start` / `night_lock_end` | `'10:00:00'` / `'05:00:00'` | Bedroom only |
| `mode_turn_off_delay` / `mode_turn_on_delay` | 0 | Seconds. Off delay for `away`, `off`, `night`; on delay for `automagical`, `morning` |
| `random_turn_on_delay` | 0 | Seconds, random delay on every change, also motion |
| `motion_sensors` | none | List of `motion_sensor` (or `sensor`), `delay` (0), `motion_constraints` (or `constraints`) |
| `MQTT_motion_sensors` | none | Same keys, with a topic. Reads `occupancy`, Z-Wave `value` 8 / 0, or `contact` |
| `presence` | none | List of `tracker` (or `sensor`), `delay` (0), `tracker_constraints` (or `constraints`) |
| `bed_sensors` | none | List of `sensor`, `delay` (0), `constraints`, or plain entity ids |
| `mediaplayers` | none | List of `mediaplayer`, `mode`, `delay` (0). First in the list wins |
| `OutLux_sensor`, `OutLux_sensor_2`, `OutLuxMQTT`, `OutLuxMQTT_2` | none | Only for a room on another side of the house than the ad-Weather sensors |
| `RoomLux_sensor` / `RoomLuxMQTT` | none | One room lux sensor |
| `listen_sensors` | none | Entities used in `conditions`; a change re-evaluates the lights |
| `selector_input`, `selector_input_exclude_modes` | none | An `input_select` that shows and sets the room's mode |
| `json_path` | `<config>/persistent/lightwand/` | Folder of the room's JSON file |
| `adaptive_switch`, `adaptive_sleep_mode` | none | Adaptive Lighting switches. See Pitfalls |
| `circadian` | none | The curve block of the room. An empty `circadian:` is a block with the defaults |
| `Lights`, `MQTTLights`, `ToggleLights`, `IKEALights`, `IKEAMQTTLights` | none | Light lists |
| `dependencies` | none | AppDaemon key. `mode_translation` only when that app exists |

`language_file` and `lightwand_language` in a room are deprecated since 2.3.0. Use the `ModeTranslation` app.

### Keys of one light-list entry

| Key | Default | What it is |
|---|---|---|
| `lights` | required | List of entity ids or topics. Only the first one is watched for changes by hand |
| `automations` | none | Timed entries for `automagical` |
| `motionlights` | none | Timed entries (list) or one entry (dict) for motion |
| `light_modes` | none | List of modes |
| `lux_constraint`, `room_lux_constraint` | none | Off above this lux. Rain over 1 raises `lux_constraint` by 1.5 |
| `conditions`, `keep_on_conditions` | none | Expressions, see Conditions |
| `options` | room's | List: `night_motion`, `dim_while_motion`, `take_manual_control`, `verify_if_executed`. A dict like `{take_manual_control: false}` turns a room option off for this light |
| `settle_time` | 15 | Seconds a reported change must be stable |
| `circadian` | none | Curve settings of this light over the room's, or `false` |
| `adaptive_switch`, `adaptive_sleep_mode` | room's | |
| `enable_light_control`, `light_control_state` | none, `'on'` | The light is only controlled while that entity has that state (read at start) |
| `toggle`, `num_dim_steps`, `toggle_speed`, `prewait_toggle` | 3, 3, 1, 0 | `ToggleLights` only |

An unknown key in a light entry, in a mode or in a `motionlights` dict stops the room from starting (ERROR in the log). Unknown keys in an `automations` / `motionlights` list entry are ignored without a warning. Never invent keys.

### Keys of a timed entry and of a mode

- Timed entry (`automations`, `motionlights` list): `time` (`'00:00:00'`), `orLater`, `fixed` (false), `dimrate`, `glide` (`hue`), `direction` (`forward` / `reverse`, only with `glide: hue`), `state`, `light_data`, `offset`, `max_brightness_pct` / `min_brightness_pct` (for `adaptive`). An entry can also be a bare state string.
- Mode (`light_modes`): `mode` (required), `noMotion`, `automations`, `motionlights`, `state`, `light_data`, `offset`, `toggle`, `max_brightness_pct`, `min_brightness_pct`.
- A list whose first entry is not at `00:00:00` gets a `turn_off` at midnight added.

## Light lists and their keys

| List | Entities | Colour keys in `light_data` |
|---|---|---|
| `Lights` | `light.*`, `switch.*` | Home Assistant: `color_temp_kelvin`, `xy_color`, `hs_color`, `rgb_color`, `effect`. Brightness 1-254 |
| `MQTTLights` | Zigbee2MQTT state topic, like `zigbee2mqtt/hall_bulb` | Zigbee2MQTT: `color_temp` (mired), `color: {x: .., y: ..}` (or `hex`, `r/g/b`, `hue/saturation`), `effect` |
| `IKEALights` | `light.*` | As `Lights`. Brightness and colour go as separate commands, in the order written |
| `IKEAMQTTLights` | MQTT topic | As `MQTTLights`, separate commands |
| `ToggleLights` | `switch.*` or a light that dims by toggling | Only `toggle` in modes. No motion, no timed entries, no `set_once` / `remember`, no manual control |

- MQTT lights get commands on `<topic>/set`. Z-Wave topics with `switch_multilevel` take `value` 0-99; `switch_binary` is on / off.
- Never mix the key sets: `color_temp_kelvin` in an MQTT list or `color: {x, y}` in `Lights` does not work.

## Modes

- Built-in names: `automagical`, `morning`, `away`, `off`, `night`, `custom`, `fire`, `false-alarm`, `wash`, `reset`. A name starting with `night` or `off` acts as night / off.
- `<mode>_<appName>` changes only that room. Do not use `_` in app names or mode names.
- `morning` sent to a room where no light defines it is taken as `automagical`.
- `presence` is the mode of the presence trackers; media players set the mode named in `mediaplayers`. Both sit on top of the room's mode.
- Automations send `automagical`. User input sends `reset` (it ends manual locks).
- The event is `MODE_CHANGE` with `mode` in its data, on `HASS_namespace`. Other names or another event need the `ModeTranslation` app (`module: mode_translation`, `class: ModeTranslation`, `language_file`, `language`) and `dependencies: mode_translation` on every room and on every other app that uses mode names. Add the dependency only when that app exists: AppDaemon starts **no app** if a dependency is missing.

## States: how to choose

One `state` per entry. Without one, the mode decides (`turn_on` in `automagical` and own modes, `turn_off` in `away`, `off`, `night`).

| State | Use it for |
|---|---|
| `turn_on` / `turn_off` | Plain on and off. The only states for plugs and switches |
| `pass` | On with `light_data` only when the light is off, also at motion. A light that is on is left alone, so another app's program (a wake-up sunrise) is not restarted |
| `adjust` | Never turns on or off. Adjusts a light that is on, and gives the level when it is turned on by hand. Use it instead of `pass` for "never on by motion, only off when motion ends". Without a brightness, in a room/light with a `circadian:` block, the level comes from the curve (and modes without a state build on it) |
| `set_once` | Full `light_data` the first turn on of the day, then only ON, so the light keeps what someone set |
| `remember` | Like `set_once`, but sends what was changed on the light while the entry was active (stored after `settle_time`) |
| `manual` | Lightwand does not touch the light at all, also not at motion |
| `lux_controlled` | On while the lux is below the constraint |
| `adaptive` | Hands brightness to Adaptive Lighting (`adaptive_switch` needed) |
| `circadian` | Brightness and colour from the curve. With a brightness or colour in `light_data` the entry is a stop |

- `set_once` / `remember` only work in entries with a `time`, and not in `ToggleLights`.
- Ask about wake-up lights: put the `set_once` / `remember` time after the latest possible wake-up time (often a dynamic `input_datetime`), or the wake-up look is stored or resumed.
- `remember` stores only changes made after the entry starts. Tell the user to set the wanted look once after the start time. Zigbee2MQTT reports the last sent effect, so setting the same effect again is no change; set another effect first.
- An entry with no `light_data` and no `state` sends a bare ON. The bulb then resumes its own last state, for example the dark start of an interrupted sunrise. Prefer `set_once` / `remember` with `light_data`.

## Times: the `orLater` trap

- An entry with `orLater` runs at the later of `time` and `orLater`.
- **Every later entry without `fixed: true` is then moved later by the gap between that entry's `time` and `orLater`, whichever of the two was later.** Clock entries are always moved. Sunrise entries are moved after a sunrise-based `orLater`; a sunset entry after a sunrise-based `orLater` stops the moving.
- An entry that ends up before the one above it (for example moved past midnight) is deleted that day, with only a DEBUG line. A `fixed` entry wins and deletes earlier entries that are later than it.
- Any time that must stay at the clock (a turn off at 23:00, a test) needs `fixed: true`. After writing an `orLater` entry, check the order of every later time for a short winter day and a long summer day.
- Quote every time: `'22:00:00'`.

## Circadian lighting

- **A night mode is required.** The day starts when the room leaves a night mode (for any mode except another night mode, `off` or `away`). Without night mode the day starts at the end of `wake_window` (`'11:00:00'` by default). There is no `wake` key.
- A room `circadian:` block makes every light without `automations` and without `motionlights` follow the curve (an implicit `state: circadian`). An empty `motionlights:` key counts as having motionlights.
- Lights with their own `automations` get the curve only in entries with `state: circadian`. A light with `motionlights` needs `state: circadian` in its motion entries for the curve during motion.
- `switch.` entities, `ToggleLights` and Z-Wave binary topics never follow by themselves. A plug in `MQTTLights` or `Lights` (as `light.*`) looks like a bulb: give it `circadian: false`.
- Settings (all optional, room block, then light block): `ramp_up`, `wake_window` (room only), `wind_down`, `wind_down_orLater`, `wind_down_min`, `dimmed_by`, `brightness_start` (80), `brightness_max` (254), `brightness_end` (50), `kelvin_warm`, `kelvin_cool`, `morning_cool` (0.7), `send_color`, `transition`, `join_transition`, `interval`, `tick_transition`, `max_step` (1-10). Defaults and ranges are in the README table. No kelvin key: brightness only.
- ModeManagement: keep `wake_window` around `morning_start_listen_time` and `execute_morning_at`. Set `dimmed_by` at or before `night_start_listen_time`.
- `offset` in a mode or `motionlights` is relative to the curve only when the entry it builds on is `state: circadian`, and only for a mode / motion entry with no state (or `lux_controlled`). A mode with `state: turn_on` takes nothing from the curve.
- `morning` can be an `offset` on the curve or its own `light_data`.
- Stops: `state: circadian` entries with a colour or brightness. The light glides to the next stop and holds the last one until midnight. Repeat a colour to hold it. Use the colour keys of the list (see Light lists). `glide: hue` goes round the colour wheel, the shorter way. Add `direction: forward` (hue up: red, yellow, green, blue) or `direction: reverse` (hue down: red, magenta, blue) to choose the way.
- Colour wheel: `color_wheel: true` in the room's or a light's `circadian:` block makes a colour light go round the colour wheel instead of the white curve (brightness stays the curve's). Keys (room or light block, the light wins): `color_morning_start` (20), `color_morning_end` (0), `color_morning_until` (`'sunrise + 01:00:00'`), `color_morning_until_orLater` (`'11:00:00'`), `color_evening_end` (240), `color_direction` (`reverse`: degrees go down, red -> magenta -> blue; or `forward`), `color_offset` (0), `color_offset_end` (same as `color_offset`), `color_morning_offset` (0), `color_speed` (1 degree per second). Degrees are the Home Assistant colour picker hue (red 0, yellow 60, green 120, cyan 180, blue 240, magenta 300). The day: morning from the start of the day (`color_morning_start` -> `color_morning_end`, with `color_morning_offset`), then the day path `color_morning_end` -> `color_evening_end` at `dimmed_by` (with `color_offset`), the evening colour held at night. Border rule (fixed): while the shared path is in 340-360 every offset is 0 and the path crosses at `color_speed`; offsets close up before and open after at `color_speed`. The same colour at both ends of a part holds it. `send_color: false` turns the colour off. Modes and stops with their own colour win.
- Two lights that should match: `color_wheel: true` on both, and `color_offset` (and `color_morning_offset`) on the second. Rooms do not talk to each other: the day path follows the clock, so the same settings give the same colours after the morning. `color_offset` 15-40 gives calm neighbours, 120 a lively look, 180 opposite colours. `color_offset_end: 0` gives both the same colour at `dimmed_by`.
- Preview: `tools/lightwand_preview.py --ha-url URL --config apps.yaml --room NAME --entity TOPIC=light.x [--minutes 3] [--circle] [--reset] [--dry]`, token in the environment variable `HA_TOKEN`. It plays the room's colour wheel on the real lights through Home Assistant. The lights get locked by `take_manual_control` while it runs: tell the user to use `--reset` or change the mode afterwards.
- Brightness on the curve is 1-254. `brightness_pct`, `effect`, `gradient` and similar are sent as written, with a WARNING.
- `dimrate` is not used with `state: circadian`.
- An earlier `orLater` can push a `state: circadian` entry out of order. It is then left out that day with a WARNING. Use `fixed: true`.
- After a restart nothing is evaluated until the next event. Send `reset` to set the lights at once.

## Manual control

- `take_manual_control` (room or light option; default on in `kitchen` and `livingroom`): brightness, colour or effect changed by hand is kept as a look lock. Motion still turns the light off and brings the look back. On / off by hand locks everything.
- The lock ends with a new mode name, `reset`, the light settling back at the automation's look, or turning the light back by hand. Not with the same mode again, a media player or `presence`.
- `roomtype: bedroom`, also without the option: a light turned off by hand stays off until a new mode, `reset`, or it is turned on by hand.
- Lightwand cannot tell a hand from another app. A wake-up light, a scene or Adaptive Lighting changing such a light locks it. Suggest a timed `state: manual` entry over that window, or no `take_manual_control` for that light.
- Log lines (INFO): `Manual Override detected for <light> ...` and `Manual Override ended for <light>: <reason>`.

## Conditions and `self`

- In a light's `conditions` and `keep_on_conditions`, `self` is the **light**: use `self.ADapi.get_state(...)`, `self.ADapi.now_is_between(...)`. `self.get_state(...)` does not exist there and counts as false.
- In the `constraints` of motion sensors, trackers and bed sensors, `self` is the **room**: `self.get_state(...)` and `self.ADapi.get_state(...)` both work.
- Only read-only calls are allowed. Anything else counts as false with one WARNING. Put every entity a condition reads in `listen_sensors`.
- `conditions` default to `all`, `keep_on_conditions` to `any`. A first item `any` or `all` changes that.

## Behaviour that is intentional

Do not "fix" these in the config or the code:
- Motion never dims a light that is brighter (unless `dim_while_motion`).
- Only the first light of a `lights` list is watched for changes by hand.
- The JSON file is only written when the app stops (spares SD cards).
- `take_manual_control` also locks against other apps and scenes.
- A curve refresh never turns a light on or off, and skips a light locked by hand. `max_step` is never above 10, so a refresh is never taken as a change by hand.
- A Zigbee2MQTT plug on the curve gets a plain ON and no refreshes.
- The curve holds `brightness_end` and the warm colour through the night.
- `state: manual` wins over `motionlights`.
- A bedroom in night ignores `automagical` / `reset` without the room name between `night_lock_start` and `night_lock_end`.

## Pitfalls

- `adaptive_sleep_mode` on the room is given to every light. In a night mode such a light only turns the sleep switch on and is not turned off. Put it on the lights that use `state: adaptive`, not on the room.
- `motionlights` with `offset` does nothing in a mode without `automations`.
- A mode name with `_` is read as `<mode>_<room>`.
- An unquoted time like `22:00:00` is read by YAML as a number.
- `bed_sensors` entries take `sensor`, not `bed_sensor`.
- Several lights in one `lights` list: a change by hand to any but the first is not seen. Use a group in Home Assistant or Zigbee2MQTT, or one list entry per light.

## Rules for the assistant

- Never configure `motionlights` with a negative `offset`: motion would dim the light. The app allows it, but do not suggest it.
- Plugs and switches: only `turn_on` / `turn_off` states. No `light_data`, no `offset`, no `state: circadian`, never `color_wheel`. In a room with a `circadian:` block give a plug in a light list `circadian: false`.
- Colour wheel and `direction`: ask the user which colours (morning start and end, evening end, as colour names or picker degrees), which way round the wheel and the offset of a second light. Never guess them. Use `color_wheel` only on lights that can show colour; suggest the preview tool to try a look.
- Use the IKEA lists only for bulbs the user names as ignoring the transition.
- Do not copy the ad-Weather sensors into a room. Add a room lux sensor only for another side of the house.
- Do not edit the `.py` files to change behaviour unless the user asks.
- After a change, ask the user to check the log: no ERROR from the room at start, no WARNING about `circadian` keys, and the `Manual Override` INFO lines when they test a change by hand.
