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

Ask these before you write a room. Never decide them from entity names or areas alone.

1. **Who sends the modes, and which names?** ModeManagement, Home Assistant scripts, or nothing. Do they use a night mode (`night` or a name starting with `night`)? Translated names or another event name (then the `ModeTranslation` app is needed, see Modes)?
2. **Room type:** is the room a bedroom, kitchen, living room, hallway or outdoor? This switches behaviour on (see Room types). Never guess it from the name.
3. **Which entries in the light lists are plugs or switches?** They get only `turn_on` / `turn_off` (see Rules).
4. **Which bulbs ignore the `transition` when brightness and colour come in one command?** IKEA Trådfri does. Only those go in `IKEALights` / `IKEAMQTTLights`.
5. **Home Assistant entity or Zigbee2MQTT topic for each light?** This decides the list and the keys in `light_data`.
6. **Does anything else change these lights?** A wake-up light, Adaptive Lighting, scenes, another app. This matters for `take_manual_control`, `set_once` and `remember`.
7. **Should a change by hand be kept?** That is `take_manual_control`. It is on by default in `roomtype: kitchen` and `livingroom`.
8. **Circadian curve or fixed times?** The day of the curve starts when the room leaves `night` (built in, nothing to configure): what sends `night` in the evening and another mode in the morning? For colour lights: white curve, own colour stops or the colour wheel? Which colours?
9. **Motion:** which sensors, how long the light stays on after motion (`delay`), and should motion work at night (`night_motion`)?
10. **Presence:** whose trackers count for this room, and should the room go `away` when they all leave? Is there a welcome-home look (`presence` mode)?
11. **Bed sensors** (bedrooms): which sensor, and should the room stay in night until the bed is empty?
12. **Media players:** which entity, and which light mode while it is on? Does it report only `on` / `off` (TV: does it report `on` again just after being turned off? then `delay`), or `playing` / `paused` / `idle` (Apple TV, Chromecast: keep the mode between episodes? then `paused_delay`, e.g. 300)? See Media players.
13. **Lux:** should the light stay off when it is bright outside (`lux_constraint`) or in the room (`room_lux_constraint`)? At which lux? Does this room face another side of the house than the ad-Weather sensors (only then a room `OutLux_sensor`)?
14. **Conditions:** should a light only turn on when someone is home, a switch is on, or similar? Which entities?

## Setup steps for the assistant

1. Ask the questions above.
2. The user clones the repo into AppDaemon's `apps` folder (`git clone https://github.com/Pythm/ad-Lightwand`) and updates it with `git pull`. AppDaemon 4.5 or newer (pydantic 2).
3. Back up the YAML file, then write one room app per edit. Only for translated names or another event: add the `ModeTranslation` app once and `dependencies: mode_translation` on every room.
4. Check every name: no `_` in app names or mode names. Quote every time, and `"no"`.
5. Ask the user to check the log (see Log lines).

## Entity types and where to find them

| Key | Entity type | Search hint |
|---|---|---|
| `Lights`, `IKEALights` | `light.*`, `switch.*` | Lights and plugs in Home Assistant |
| `MQTTLights`, `IKEAMQTTLights` | MQTT state topic, like `zigbee2mqtt/hall_bulb` | Zigbee2MQTT friendly name, or a Z-Wave topic with `switch_multilevel` / `switch_binary` |
| `ToggleLights` | `switch.*` or `light.*` | A bulb that dims by switching it off and on |
| `motion_sensors` | `binary_sensor.*` (`on` / `open` = motion) | Device class `motion`, `occupancy`, `door` |
| `MQTT_motion_sensors` | MQTT topic | Payload with `occupancy`, `value` (Z-Wave 8 / 0) or `contact` |
| `presence` | `person.*`, `device_tracker.*` | State `home` |
| `bed_sensors` | `binary_sensor.*` (`on` = occupied) | Bed or pressure sensor |
| `mediaplayers` | any entity; on = every state except paused (`paused`, `idle`) and off (`off`, `standby`, `unavailable`, `unknown`) | `media_player.*`, `binary_sensor.*`, `switch.*` |
| `OutLux_sensor`, `RoomLux_sensor` | `sensor.*` in `lx` | Device class `illuminance` |
| `OutLuxMQTT`, `RoomLuxMQTT` | MQTT topic | Payload with `illuminance` or `value` |
| `selector_input` | `input_select.*` | Lightwand writes its options |
| `enable_light_control` | any entity, usually `input_boolean.*` | |
| `listen_sensors` | any entity read in `conditions` | |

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
| `MQTT_namespace` | `mqtt` | The plugin name `MQTT` is fixed; only the namespace is a key |
| `roomtype` | `normal` | `outdoor`, `bedroom`, `hallway`, `livingroom`, `kitchen`. See Room types |
| `options` | none | List, see Options |
| `night_lock_start` / `night_lock_end` | `'10:00:00'` / `'05:00:00'` | Bedroom only, see Room types |
| `mode_turn_off_delay` / `mode_turn_on_delay` | 0 | Seconds, see Mode delays |
| `random_turn_on_delay` | 0 | Seconds, random delay from 0 on every change, also motion. Avoid in motion rooms |
| `motion_sensors` | none | List of `motion_sensor` (or `sensor`), `delay` (0), `motion_constraints` (or `constraints`) |
| `MQTT_motion_sensors` | none | Same keys, with a topic |
| `presence` | none | List of `tracker` (or `sensor`), `delay` (600), `tracker_constraints` (or `constraints`) |
| `bed_sensors` | none | List of `sensor`, `delay` (0), `constraints`, or plain entity ids |
| `mediaplayers` | none | List of `mediaplayer`, `mode`, `delay` (0, seconds the mode is kept after the player goes off), `paused_delay` (0, v2.6.0, seconds it is kept after playing -> `paused` / `idle`). The first in the list that is on, or still kept, wins |
| `OutLux_sensor`, `OutLux_sensor_2`, `OutLuxMQTT`, `OutLuxMQTT_2` | none | Only for a room on another side of the house than the ad-Weather sensors. `_2` is a second sensor: never configure it without the first |
| `RoomLux_sensor` / `RoomLuxMQTT` | none | One room lux sensor |
| `listen_sensors` | none | Entities used in `conditions`; a change re-evaluates the lights |
| `selector_input`, `selector_input_exclude_modes` | none | An `input_select` that shows and sets the room's mode |
| `json_path` | `<config>/persistent/lightwand/` | Folder of the room's JSON file |
| `adaptive_switch`, `adaptive_sleep_mode` | none | Adaptive Lighting switches. See Pitfalls |
| `circadian` | none | The curve block of the room. An empty `circadian:` is a block with the defaults |
| `Lights`, `MQTTLights`, `ToggleLights`, `IKEALights`, `IKEAMQTTLights` | none | Light lists |
| `dependencies` | none | AppDaemon key. `mode_translation` only when that app exists |

`language_file` and `lightwand_language` in a room are deprecated since 2.3.0 (one WARNING). Use the `ModeTranslation` app. Rain has no room key: it always comes from ad-Weather.

### Options

Room `options` is a list. A light's `options` is a list (adds options) or a dict (`{take_manual_control: false}` turns a room option off for that light).

| Option | Where | What it does |
|---|---|---|
| `night_motion` | room or light | Motion works in night modes |
| `dim_while_motion` | room or light | While there is motion, timed motion entries, lux and conditions keep updating the light (it may dim or turn off). Without it the motion look stays until motion ends |
| `take_manual_control` | room or light | Keeps a change by hand, see Manual control |
| `verify_if_executed` | room or light | Checks 17 s + transition after each command and resends up to 3 times, then one WARNING |
| `exclude_from_custom` | room | A house-wide `custom` / `wash` is ignored; `custom_<room>`, `wash_<room>` and the room's selector still work |
| `prevent_off_to_automagical` | room | In `off`, a new `automagical` or `morning` is ignored. `reset` works |
| `prevent_night_to_morning` | room | In a night mode, a new `morning` or `automagical` is ignored. `reset` works |

### Room types

| `roomtype` | What it switches on |
|---|---|
| `outdoor` | `night_motion`, motion in `away`, ignores a house-wide `custom` / `wash` |
| `hallway` | Motion in `away` |
| `bedroom` | Ignores a house-wide `custom` / `wash`. Night lock: in a night mode, `automagical` and `reset` without the room name are ignored between `night_lock_start` and `night_lock_end`. A light turned off by hand stays off (there is no key to turn this off) |
| `livingroom`, `kitchen` | `take_manual_control` |
| `normal` (default) | Nothing |

### Keys of one light-list entry

| Key | Default | What it is |
|---|---|---|
| `lights` | required | List of entity ids or topics. Only the first one is watched for changes by hand |
| `automations` | none | Timed entries for `automagical` |
| `motionlights` | none | Timed entries (list) or one entry (dict) for motion |
| `light_modes` | none | List of modes |
| `lux_constraint`, `room_lux_constraint` | none | Off above this lux. Rain over 1 raises `lux_constraint` by 1.5 |
| `conditions`, `keep_on_conditions` | none | Expressions, see Conditions |
| `options` | room's | See Options |
| `settle_time` | 15 | Seconds a reported change must be stable |
| `circadian` | none | Curve settings of this light over the room's, or `false` |
| `adaptive_switch`, `adaptive_sleep_mode` | room's | |
| `enable_light_control`, `light_control_state` | none, `'on'` | The light is only controlled while that entity has that state (read at start; restart the app after a change) |
| `toggle`, `num_dim_steps`, `toggle_speed`, `prewait_toggle` | 3, 3, 1, 0 | `ToggleLights` only |

An unknown key in a light entry, in a mode without an `automations` list or in a `motionlights` dict stops the room from starting (error in the AppDaemon log). `state` directly on a light entry is such an error: put it in an entry or a mode. Unknown keys in an `automations` / `motionlights` list entry are ignored without a warning. Never invent keys.

### Keys of a timed entry and of a mode

- Timed entry (`automations`, `motionlights` list): `time` (`'00:00:00'`), `orLater`, `fixed` (false), `dimrate`, `glide` (`hue`), `direction` (`forward` / `reverse`, only with `glide: hue`), `state`, `light_data`, `offset`, `max_brightness_pct` / `min_brightness_pct` (for `adaptive`). An entry can also be a bare state string.
- Mode (`light_modes`): `mode` (required), `noMotion`, `automations`, `motionlights`, `state`, `light_data`, `offset`, `toggle`, `max_brightness_pct`, `min_brightness_pct`.
- A mode with a non-empty `automations` list ignores its own `state`, `light_data` and `offset` (silently). Put them in the entries.
- A list whose first entry is not at `00:00:00` gets a `turn_off` at midnight added. That added entry has no timer: nothing happens at midnight, and a motion-only light keeps following motion. A `00:00:00` `turn_off` the user writes is carried out at midnight.
- Only the timers of the active list (normal automations, motion or the current mode) run.

### `light_data`

- `light_data` with only colour keys or only `effect` turns the light on and keeps the brightness.
- Brightness is 1-254. Z-Wave `value` is 0-99 (a higher value is sent as 99).
- `dimrate: N` in an entry dims from the previous entry's brightness by 1 every N minutes. When the entry has an `effect`, each step sends only the brightness (and the `transition`, if set), so the effect keeps running (v2.6.0; before, every step started the effect again). A light that is not on gets the whole `light_data`.
- Tip: the Hue effect `sunset` starts from the brightness the light gets or already has, and dims down from it. The user is free to set a `brightness` together with it.

## Light lists and their keys

| List | Entities | Colour keys in `light_data` |
|---|---|---|
| `Lights` | `light.*`, `switch.*` | Home Assistant: `color_temp_kelvin`, `xy_color`, `hs_color`, `rgb_color`, `effect`. Brightness 1-254 |
| `MQTTLights` | Zigbee2MQTT state topic, like `zigbee2mqtt/hall_bulb` | Zigbee2MQTT: `color_temp` (mired), `color: {x: .., y: ..}` (or `hex`, `r/g/b`, `hue/saturation`), `effect` |
| `IKEALights` | `light.*` | As `Lights`. Brightness and colour go as separate commands, in the order written, `transition` + 1 s apart |
| `IKEAMQTTLights` | MQTT topic | As `MQTTLights`, separate commands |
| `ToggleLights` | `switch.*` or a light that dims by toggling | Only `toggle` or `state` in modes. No motion, no timed entries, no `set_once` / `remember`, no manual control |

- MQTT lights get commands on `<topic>/set`. Z-Wave topics with `switch_multilevel` take `value` 0-99; `switch_binary` is on / off. Every other topic is treated as Zigbee2MQTT.
- Never mix the key sets: `color_temp_kelvin` in an MQTT list or `color: {x, y}` in `Lights` does not work. Convert the keys when a light moves between an MQTT list and a Home Assistant list.

## Modes

- Built-in names: `automagical`, `morning`, `away`, `off`, `night`, `custom`, `fire`, `false-alarm`, `wash`, `reset`.
  - `automagical`: the automations, lux and conditions. Automations send it.
  - `morning`: like `automagical`, with its own look where a light defines it. Sent to a room where no light defines it, it is taken as `automagical`.
  - `away`, `off`, `night`: off. Every name that starts with `night` acts as night. `off` is only the exact name; `offKitchen` is not special.
  - `fire`, `wash`: maximum brightness. `fire` is applied at once, past every block, delay and bed hold.
  - `false-alarm`: ends a fire; the lights do what they do in `automagical`.
  - `custom`: Lightwand does nothing.
  - `reset`: like `automagical`, and it ends manual locks. User input sends it.
- **One room:** `<mode>_<appName>`, mode first. `off_kitchen` turns off the room `kitchen`, `night_bedroom` sets only the bedroom to night. `kitchen_off` does not work: it is read as the mode `kitchen` for a room named `off`, and ignored. Never use `_` in app names or mode names.
- A room ignores a mode that no light in it defines, unless it is a built-in name.
- A light that does not define the room's mode does what it does in `automagical`, except in the built-in off modes (off), `fire` / `wash` (max) and `custom` (nothing).
- `presence` is the mode of the presence trackers; media players set the mode named in `mediaplayers`. Both sit on top of the room's mode and do not end manual locks.
- The event is `MODE_CHANGE` with `mode` in its data, on `HASS_namespace`. Other names or another event need the `ModeTranslation` app (`module: mode_translation`, `class: ModeTranslation`, `language_file`, `language`) and `dependencies: mode_translation` on every room and on every other app that uses mode names. Add the dependency only when that app exists: AppDaemon starts **no app** if a dependency is missing.
- Quote the language: `language: "no"`. Unquoted `no` is read as false by YAML, and the language stays English.

### Selector

- `selector_input` options are written 30 s after start; `fire`, `false-alarm`, `reset` and `presence` are left out, plus `selector_input_exclude_modes`.
- Choosing `automagical` works as `reset`. A choice is applied at once: the bedroom night lock, the `prevent_*` options, mode delays and a bed hold do not stop it.

### Mode delays

- `mode_turn_off_delay` is used for `away`, `off` and `night`; `mode_turn_on_delay` for `automagical` and `morning`. Night variants (`nightKid`), `fire` and other modes have none. They exist to avoid flooding Zigbee / Z-Wave when the whole house changes mode.
- A new mode cancels a running delay. Motion end, presence, the end of a media mode and `listen_sensors` changes apply the current mode at once, without waiting.

## Motion, presence, media players and beds

### Motion
- Motion is used only when the light has `motionlights`, and not in `off`, `custom`, a night mode (unless `night_motion`), `away` (unless `roomtype: hallway` / `outdoor`), or while a media player is on or its `delay` / `paused_delay` runs.
- A Home Assistant sensor is motion when `on` or `open`. Every other state, also `unavailable` / `unknown`, is no motion and starts the `delay` countdown (intentional).
- Motion never makes a light darker (unless `dim_while_motion`). In a mode, motion uses the mode's own `motionlights` if it has them; otherwise the light's `motionlights`, but the mode's look stays when it is brighter. A mode with `state: manual` or `pass`, or with `noMotion: true`, ignores motion.
- A mode with only `motionlights` keeps the light off without motion. `state: turn_off` in `automations` together with `motionlights` means off when there is no motion (by design).
- `motionlights` with `offset` does nothing in a mode without `automations`.
- Restart of AppDaemon or Home Assistant during motion, its `delay` or `presence`: the whole `delay` runs again after the start, then the room's mode applies. Not after a power cut (the lights wait for the next event).

### Presence
- A tracker coming home: the room goes from `automagical` / `away` to `automagical`. If a light defines the mode `presence` and the tracker's constraints pass, `presence` is applied and held for that tracker's `delay` seconds (default 600), like motion. Motion and bed sensors keep `delay` 0.
- All trackers not home: the room goes to `away` (not from `off` or `custom`). This also ends a bed hold.
- A tracker going `unavailable` / `unknown` is ignored. Coming home after leaving during the night gives `automagical`, not night (intentional).
- At start-up the stored mode (JSON) wins over the trackers (intentional).

### Media players
- Used only while the room is in `automagical`, `reset` or a night mode. A media player turning on in `morning` sets the room to `automagical` first.
- Three groups (fixed, no key): paused = `paused`, `idle`; off = `off`, `standby`, `unavailable`, `unknown`, or an entity that does not exist; on = every other state (`on`, `playing`, `buffering` ...). Lightwand reacts at once to any move into or out of the on group, from any state. No template sensor is needed for a `media_player`.
- `delay` (default 0): the media mode is kept for that many seconds after the player enters the off group (counted from that moment; `on` -> `unavailable` waits too). Use it for a TV that reports `on` again just after it was turned off.
- `paused_delay` (default 0, v2.6.0): the media mode is kept for that many seconds after on -> paused. 0 = paused / idle end the media mode at once. Apple TV, Chromecast: suggest `paused_delay: 300` (most gaps between two episodes are shorter).
- Paused -> off: `delay` starts at that moment and replaces the paused time (`delay: 0` ends the mode at once). Off -> paused (a player that wakes up to `idle`): a running `delay` is kept, `paused_delay` is not started. Changes inside one group do nothing. Back to on while the mode is kept: it continues, nothing is sent.
- While the mode is kept, every path treats the player as on: motion start and end, lux, `listen_sensors`, presence, bed exit. Mode events are unchanged: in `automagical`, `reset` and night modes the media mode is kept until the time ends; other modes apply at once.
- The kept time is not stored over an AppDaemon restart; a player that is paused or off at start counts as off.
- The first entry in the list that is on or still kept decides the mode (an Apple TV in its `paused_delay` above a TV that is on keeps the Apple TV's mode).
- No log lines for media players.
- A light whose conditions or lux fail in the media mode is turned off, unless `keep_on_conditions` pass or its media mode is `state: manual`. It turns on again in the media mode when they pass while the media mode lasts (v2.6.0; before, it stayed off until the media mode changed).

### Bed sensors
- While a bed is occupied (`on` and its `constraints` true) and the room is in a night mode, every mode that would leave night (`automagical`, `morning`, `reset`, `away` ...) waits. The newest waiting mode is applied when all beds have been empty for `delay` seconds, else `automagical`. Only this room changes; Lightwand never sends a house-wide mode for it.
- Applied at once: `fire`, `off`, another night mode, a selector choice, and `away` from the presence trackers.

## States: how to choose

One `state` per entry. Without one, the mode decides (`turn_on` in `automagical` and own modes, `turn_off` in `away`, `off`, `night`).

| State | Use it for |
|---|---|
| `turn_on` / `turn_off` | Plain on and off. The only states for plugs and switches |
| `pass` | On with `light_data` only when the light is off, also at motion. A light that is on is left alone, so another app's program (a wake-up sunrise) is not restarted |
| `adjust` | Never turns on or off. Adjusts a light that is on, and gives the level as soon as it is reported on after a turn on by hand (not counted as a change by hand; a brightness set by hand after that is). Use it instead of `pass` for "never on by motion, only off when motion ends". Without a brightness, in a room/light with a `circadian:` block, the level comes from the curve (and modes without a state build on it) |
| `set_once` | Full `light_data` the first turn on of the day, then only ON, so the light keeps what someone set. Another entry's or mode's `light_data` in between makes the next turn on send it in full again |
| `remember` | Like `set_once`, but sends what was changed on the light while the entry steered it (stored after `settle_time`; under `motionlights` only during motion) |
| `manual` | Lightwand does not touch the light at all: no motion start or end, no off on failing lux or conditions. Wins over `motionlights` |
| `lux_controlled` | On while the lux is below the constraint |
| `adaptive` | Hands brightness to Adaptive Lighting (`adaptive_switch` needed) |
| `circadian` | Brightness and colour from the curve. With a brightness or colour in `light_data` the entry is a stop |

- `set_once` / `remember` only work in entries with a `time` (without one: `turn_on` and one WARNING), and not in `ToggleLights`.
- Ask about wake-up lights: put the `set_once` / `remember` time after the latest possible wake-up time (often a dynamic `input_datetime`), or the wake-up look is stored or resumed.
- `remember` stores only changes made after the entry starts and while it steers the light: not in another mode, night, fire, wash or `custom`, and for a `motionlights` entry only during motion. Tell the user to set the wanted look once after the start time, with motion in the room, and at least 15 seconds (plus the transition) after Lightwand sent a full look (first turn on of the day, back from another mode). After a plain turn on by motion there is no wait. After a change in `custom` the stored look is sent again. Zigbee2MQTT reports the last sent effect, so setting the same effect again is no change; set another effect first.
- `remember` on a Hue gradient strip (Zigbee2MQTT): only `gradient` is stored, and it is sent in the opposite order, because Zigbee2MQTT turns it round when it sets it. A `gradient` in the YAML is sent as written: its first colour ends up last in the reported list. Style, scale and offset are not stored.
- An entry with no `light_data` and no `state` sends a bare ON. The bulb then resumes its own last state, for example the dark start of an interrupted sunrise. Prefer `set_once` / `remember` with `light_data`.

## Times: the `orLater` trap

- An entry with `orLater` runs at the later of `time` and `orLater`.
- **Every later entry without `fixed: true` is then moved later by the gap between that entry's `time` and `orLater`, whichever of the two was later.** Clock entries are always moved. Sunrise entries are moved after a sunrise-based `orLater`; a sunset entry after a sunrise-based `orLater` stops the moving.
- An entry that ends up before the one above it (for example moved past midnight) is deleted that day, with only a DEBUG line. A `fixed` entry wins and deletes earlier entries that are later than it.
- Any time that must stay at the clock (a turn off at 23:00, a test) needs `fixed: true`. After writing an `orLater` entry, check the order of every later time for a short winter day and a long summer day.
- Sun times (`'sunset + 00:30:00'`) are computed once a day from that day's sun.
- Quote every time: `'22:00:00'`.

## Circadian lighting

- **The room must go to night and leave it again.** `night` is built in and turns the lights off, so the user does not have to define it. The day starts when the room leaves a night mode (for any mode except another night mode, `off` or `away`; `fire` counts). A room that never goes to night starts its day at the end of `wake_window` (`'11:00:00'` by default). There is no `wake` key.
- Start before `wake_window` opens: the lights hold the night level until it opens. No start by the end of the window: the end counts, but the window never turns a light on. A lit light never drops back to the start level; it continues the ramp.
- A room `circadian:` block makes every light without `automations` and without `motionlights` follow the curve (an implicit `state: circadian`). An empty `motionlights:` key counts as having motionlights.
- Lights with their own `automations` get the curve only in entries with `state: circadian`. A light with `motionlights` needs `state: circadian` in its motion entries for the curve during motion.
- `switch.` entities, `ToggleLights` and Z-Wave binary topics never follow by themselves. A plug in `MQTTLights` or `Lights` (as `light.*`) looks like a bulb: give it `circadian: false`.
- Settings (all optional, room block, then light block; the light wins): `ramp_up` (`'00:30:00'`), `wake_window` (room only, `['04:00:00', '11:00:00']`), `wind_down` (`'sunset'`), `wind_down_orLater` (`'19:00:00'`), `wind_down_min` (`'01:00:00'`), `dimmed_by` (`'22:00:00'`), `brightness_start` (80), `brightness_max` (254), `brightness_end` (50), `kelvin_warm`, `kelvin_cool` (not set, 1000-25000), `morning_cool` (0.7), `send_color` (true), `transition` (2), `join_transition` (60), `interval` (300), `tick_transition` (20), `max_step` (10, 1-10). Both kelvin keys: the colour follows the sun. One: that colour temperature all day. None: brightness only. A bad value or an unknown key: WARNING, default kept.
- `dimmed_by` is when the light reaches the end level to prepare for sleep, not bedtime. After it the light holds `brightness_end` and the warm colour through the night. A light lit in night (`night_motion`, or a night mode with `state: circadian`) gets that night hold plus its own `offset`.
- ModeManagement: Lightwand does not read its settings. Keep `wake_window` around `morning_start_listen_time` and `execute_morning_at`. Set `dimmed_by` at or before `night_start_listen_time`.
- Modes and motion on the curve: a mode or motion entry with no state (or `lux_controlled`) builds on the curve when the entry under it is `state: circadian` (or an `adjust` entry without a brightness). `offset` is added to the curve. A brightness written in a mode is sent as written (a movie mode at 3 stays 3), the colour comes from the curve. A brightness written in a motion entry is a floor: motion never goes below the curve. Motion while a light mode is active: the mode's look, the motion offset is not added. A mode with `state: turn_on` (or any other state) takes nothing from the curve.
- `morning` can be an `offset` on the curve or its own `light_data`. From `morning` to `automagical` a lit light joins the curve over `join_transition`.
- What a light can show: Home Assistant lights always get brightness; colour only when `supported_color_modes` has a colour mode. Zigbee2MQTT lights get `brightness`, `color_temp`, `color` when Zigbee2MQTT's retained lists (`<base topic>/bridge/devices`, `<base topic>/bridge/groups`, read by Lightwand itself, no key) say the device has them; a group gets what all members have; the first light of a `lights` list decides. Not in the lists, several endpoints, or an unknown group member: learned from the light's own reports (plain ON first after a restart). A plug gets a plain ON and no refreshes. Z-Wave dimmers get `value`. `light_data` the user writes is always sent as written.
- Stops: `state: circadian` entries with a colour or brightness. The light glides to the next stop and holds the last one until midnight. Repeat a colour to hold it. Use the colour keys of the list (see Light lists). `glide: hue` goes round the colour wheel, the shorter way. Add `direction: forward` (hue up: red, yellow, green, blue) or `direction: reverse` (hue down: red, magenta, blue) to choose the way. Both stops of a `glide: hue` need a colour.
- Colour wheel: `color_wheel: true` in the room's or a light's `circadian:` block makes a colour light go round the colour wheel instead of the white curve (brightness stays the curve's). Keys (room or light block, the light wins): `color_morning_start` (20), `color_morning_end` (0), `color_morning_until` (`'sunrise + 01:00:00'`), `color_morning_until_orLater` (`'11:00:00'`), `color_evening_end` (240), `color_direction` (`reverse`: degrees go down, red -> magenta -> blue; or `forward`), `color_offset` (0), `color_offset_end` (same as `color_offset`), `color_morning_offset` (0), `color_speed` (1 degree per second). Degrees are the Home Assistant colour picker hue (red 0, yellow 60, green 120, cyan 180, blue 240, magenta 300). The day: morning from the start of the day (`color_morning_start` -> `color_morning_end`, with `color_morning_offset`), then the day path `color_morning_end` -> `color_evening_end` at `dimmed_by` (with `color_offset`), the evening colour held at night. Border rule (fixed): while the shared path is in 340-360 every offset is 0 and the path crosses at `color_speed`; offsets close up before and open after at `color_speed`. The same colour at both ends of a part holds it. Every part goes in `color_direction`: a colour "behind" in that direction goes nearly all the way round. `send_color: false` turns the colour off. Modes and stops with their own colour win. `color_wheel: true` alone gives a tuned default look.
- Two lights that should match: `color_wheel: true` on both, and `color_offset` (and `color_morning_offset`) on the second. Rooms do not talk to each other: the day path follows the clock, so the same settings give the same colours after the morning. `color_offset` 15-40 gives calm neighbours, 120 a lively look, 180 opposite colours. `color_offset_end: 0` gives both the same colour at `dimmed_by`.
- Preview: `tools/lightwand_preview.py --ha-url URL --config apps.yaml --room NAME --entity TOPIC=light.x [--minutes 3] [--circle] [--reset] [--dry]`, token in the environment variable `HA_TOKEN`, PyYAML for a YAML config. It plays the room's colour wheel on the real lights through Home Assistant. The lights get locked by `take_manual_control` while it runs: tell the user to use `--reset` or change the mode afterwards.
- Brightness on the curve is 1-254. `brightness_pct`, `effect`, `gradient` and similar are sent as written, with a WARNING.
- `dimrate` is not used with `state: circadian`.
- An earlier `orLater` can push a `state: circadian` entry out of order. It is then left out that day with a WARNING. Use `fixed: true`.
- After a restart nothing is evaluated until the next event, except a media player that is on, motion, and motion / presence from before the restart (its `delay` runs again, then the room's mode applies). A room with Zigbee2MQTT lights on the curve waits 3 seconds for Zigbee2MQTT's lists before it acts on those two. Send `reset` to set the lights at once.

## Manual control

- `take_manual_control` (room or light option; default on in `kitchen` and `livingroom`): brightness, colour or effect changed by hand is kept as a look lock. Motion still turns the light off and brings the look back. On / off by hand locks everything.
- The lock ends with a new mode name, `reset`, the light settling back within 10 brightness (and colour tolerance) of what the automation would send now, or turning the light back by hand. Not with the same mode again, a mode the light does not define, a media player or `presence`. A restart clears all locks.
- Never locked: on / off by hand on a `state: adjust` entry, anything while the state is `manual`, a light going unavailable, `ToggleLights`.
- A change counts after `settle_time`; brightness when it is more than 10 from what Lightwand sent. Lightwand's own commands and curve refreshes never lock.
- `roomtype: bedroom`, also without the option: a light turned off by hand stays off until a new mode, `reset`, or it is turned on by hand. There is no key to turn this off; do not invent one.
- Lightwand cannot tell a hand from another app. A wake-up light, a scene or Adaptive Lighting changing such a light locks it. Suggest a timed `state: manual` entry over that window, or no `take_manual_control` for that light. This is a config fix, not a code change.
- Without `take_manual_control` a change by hand stays until Lightwand's next command for the light.

## Conditions and `self`

- In a light's `conditions` and `keep_on_conditions`, `self` is the **light**: use `self.ADapi.get_state(...)`, `self.ADapi.now_is_between(...)`. `self.get_state(...)` does not exist there and counts as false.
- In the `constraints` of motion sensors, trackers and bed sensors, `self` is the **room**: `self.get_state(...)` and `self.ADapi.get_state(...)` both work.
- Only read-only calls are allowed. Anything else counts as false with one WARNING. Put every entity a condition reads in `listen_sensors`.
- `conditions` default to `all`, `keep_on_conditions` to `any`. A first item `any` or `all` changes that.
- `conditions` must pass (with the lux constraints) for the light to turn on in `automagical`, `morning`, at motion and at timed entries. `keep_on_conditions` keep the light on when the lux constraints would turn it off. Without `keep_on_conditions` the light follows the automation.

## Lux

- `lux_constraint` uses the outdoor lux from ad-Weather, or the room's own `OutLux_sensor` / `OutLuxMQTT` while they report (20 minutes). With two own sensors the higher fresh value is used.
- `room_lux_constraint` uses the room lux sensor, which also sees the room's own light: the light can lift the lux and turn itself off. Set it well above what the light adds, or use `keep_on_conditions` (intentional, not a bug).
- Lux changes are applied at most every 2 minutes; a change during that time or during a mode delay is applied afterwards.

## Behaviour that is intentional

Do not "fix" these in the config or the code:
- Motion never dims a light that is brighter (unless `dim_while_motion`).
- A motion sensor going `unavailable` counts as no motion.
- Only the first light of a `lights` list is watched for changes by hand.
- The JSON file (mode, active motion / presence, `remember` looks, start of the curve day) is only written when the app stops, and once after a start during motion or presence (spares SD cards). After a power cut the last clean stop counts; a broken file starts the room in `automagical`.
- The stored mode wins over the trackers at start-up. Coming home after leaving at night gives `automagical`. Everyone leaving ends a bed hold.
- `take_manual_control` also locks against other apps and scenes.
- A curve refresh never turns a light on or off, and skips a light locked by hand. `max_step` is never above 10, so a refresh is never taken as a change by hand.
- A Zigbee2MQTT plug on the curve gets a plain ON and no refreshes.
- The curve holds `brightness_end` and the warm colour through the night.
- `state: manual` wins over `motionlights`.
- A bedroom in night ignores `automagical` / `reset` without the room name between `night_lock_start` and `night_lock_end`.

## Pitfalls

- `adaptive_sleep_mode` can be on the room or the light. The room turns every such switch on in a night mode (`night*`) and off in any other mode, one call per change, also at start; with a mode delay when the mode is applied. It does not depend on `state: adaptive`.
- In a night mode a light is turned off, unless it has `state: adaptive` and an `adaptive_sleep_mode`, and Adaptive Lighting controls it at that moment. `custom` and `state: manual` take the light from Adaptive Lighting, so the night after them turns it off. When motion ends in a night mode the light goes back to how it was before the motion: Adaptive Lighting, or off. A light with `state: adaptive` that is on after a restart in a night mode is left on. A `night` mode in the light's own `light_modes` decides instead.
- A mode name with `_` is read as `<mode>_<room>`. An app name with `_` breaks room modes. Both log a WARNING at start.
- An unquoted time like `22:00:00` is read by YAML as a number. An unquoted `no` is read as false.
- `bed_sensors` entries take `sensor`, not `bed_sensor` (the room does not start).
- Several lights in one `lights` list: a change by hand to any but the first is not seen. Recommend a Zigbee2MQTT group (or a Z-Wave group / association) as one light instead: less radio traffic, one report, and what the group can show comes from Zigbee2MQTT's group list. In a list the first light decides that for all, so do not mix plugs and bulbs. Else one list entry per light.
- `enable_light_control` is read at start only.

## Log lines

The room's lines are in the AppDaemon log, with the app name.

| Line (level) | Meaning / fix |
|---|---|
| An error with a traceback for the room at start | Often an unknown key in a light entry, a mode or a `motionlights` dict. Remove or move it |
| `Your app name: ... Please do not use names with underscore` (WARNING) | Rename the app without `_` |
| `Your mode name: ... might get you into trouble` (WARNING) | Rename the mode without `_` |
| `language_file and lightwand_language in a room app is deprecated` (WARNING) | Move them to the `ModeTranslation` app |
| `Mode translation ready. Language: ...` (INFO) | The names the `ModeTranslation` app uses. Check the language |
| `Unknown key '...' in 'circadian' is ignored` / `Not able to use '...' in 'circadian'` (WARNING) | Fix the key or the value in the block |
| `'wake_window' in 'circadian' is a setting of the room` (WARNING) | Move it to the room's block |
| `... is left out today` (WARNING) | An `orLater` pushed a `state: circadian` entry out of order. Use `fixed: true` |
| `... can not show a colour` / `... does not show colours` (WARNING) | `color_wheel` on a light without colour. Remove it |
| `'direction: ...' ... is not used` / `'glide: hue' ... needs a colour` (WARNING) | `direction` needs `glide: hue`; both stops need a colour |
| `State 'set_once' ... has no time` (WARNING) | Give the entry a `time` |
| `Condition '...' for ... failed and counts as false` (WARNING) | Wrong `self`, a typo or a blocked call in a condition |
| `... did not follow the command after 3 resends` (WARNING) | `verify_if_executed`: the light does not react. Check the device |
| `Stored mode ... is not a mode for ...` (INFO) / `Ignoring ..., not able to read it` (WARNING) | The JSON file is old or broken; the room starts in `automagical` |
| `Adaptive lighting switch not defined` (WARNING) | `state: adaptive` without `adaptive_switch` |
| `Not able to read <base topic>/bridge/devices: ...` (WARNING) | Zigbee2MQTT's device or group list is not as expected. What the lights can show is kept as it was; check Zigbee2MQTT |
| `The gradient of <light> came back in the opposite order: ...` (WARNING) | A new Zigbee2MQTT version sets gradients in another order. Lightwand has changed with it; turn round a `gradient` written in the YAML |
| `Manual Override detected for <light> ...` / `Manual Override ended for <light>: <reason>` (INFO) | A lock started or ended |

## Rules for the assistant

- Never configure `motionlights` with a negative `offset`: motion would dim the light. The app allows it, but do not suggest it.
- Plugs and switches: only `turn_on` / `turn_off` states. No `light_data`, no `offset`, no `state: circadian`, never `color_wheel`. In a room with a `circadian:` block give a plug in a light list `circadian: false`.
- Colour wheel and `direction`: ask the user which colours (morning start and end, evening end, as colour names or picker degrees), which way round the wheel and the offset of a second light. Never guess them. Use `color_wheel` only on lights that can show colour; suggest the preview tool to try a look.
- Use the IKEA lists only for bulbs the user names as ignoring the transition.
- Do not copy the ad-Weather sensors into a room. Add a room lux sensor only for another side of the house.
- Check every app name and mode name for `_` before writing, and every `orLater` list for the order of the later times.
- Do not edit the `.py` files to change behaviour unless the user asks.
- After a change, ask the user to check the log: no error from the room at start, no WARNING from the table above, and the `Manual Override` INFO lines when they test a change by hand.
