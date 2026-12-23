# Lightwand by Pythm  
**An [AppDaemon](https://github.com/AppDaemon/appdaemon) app for advanced lighting control via Home Assistant or MQTT**  
Automate your lights based on time of day, use Mode Change events or environmental conditions like lux levels, rain, and sensors like motion, presence and media players.  

> 🤖 **Set up with an AI assistant:** the [LLM guide](https://github.com/Pythm/Pythm_AppdaemonApps/blob/master/LLM_GUIDE.md) helps an AI assistant find your own entity ids in Home Assistant and write the configuration. Notes for the assistant about this app: [LLM.md](LLM.md).

> ☕ **Free to use, not free to make.** If this app is useful to you, a small [donation](https://github.com/sponsors/Pythm) helps cover the costs and keeps me maintaining and developing it.

![AI-Generated Illustration](/_d4d6a73c-b264-4fa6-b431-6d403c01c1f5.jpg)  

---

## 📌 Key Features
- **Mode-based automation** with `MODE_CHANGE` events
- **Lux-based lighting** with rain and time configurations
- **Multiple sensor inputs** for maximum flexibility

---

## 📱 Supported Platforms

This app is designed to work with:

- [AppDaemon](https://github.com/AppDaemon/appdaemon)
- [Home Assistant](https://www.home-assistant.io/)

Home Assistant is a popular open-source home automation platform that offers a wide range of features and integrations with various smart home devices. If you're not already using Home Assistant, I recommend checking it out.

AppDaemon is a loosely coupled, multi-threaded, sandboxed Python execution environment for writing automation apps for various types of home automation software, including Home Assistant and MQTT.

---

## 📦 Installation and Configuration

1. Have Home Assistant and AppDaemon **4.5 or newer** up and running. Lightwand needs pydantic 2, which AppDaemon 4.5 and later include.

2. `git clone` into your [AppDaemon](https://appdaemon.readthedocs.io/en/latest/) `apps` directory. Update later with `git pull`.
3. Add one app per room to a `.yaml` file in your `apps` directory. The app name is the room name; do not use `_` in it (see Change Mode in One Room).

**Minimum Configuration** 
```yaml
livingroom:
  module: lightwand
  class: Room
  Lights:
    - lights:
      - light.yourLight
```

---

## 🎯 Configuration Overview  

### 📌 Lights Configuration  
Define lights using `Lights`, `MQTTLights`, `ToggleLights`, `IKEALights` or `IKEAMQTTLights`.

> [!TIP]
> You can configure multiple lights under each `-lights:` but look into creating groups in your controller, for a better network health.

#### ✅ `Lights` (Home Assistant Entities)  
Use Home Assistant switches/lights. Example:  
```yaml
Lights:
  - lights:
    - light.living_room_ceiling
```

#### ✅ `MQTTLights` (Direct MQTT Control)  
Use MQTT for devices like Zigbee2MQTT.
```yaml
MQTTLights:
  - lights:
    - zigbee2mqtt/YourLight
```

#### ✅ `ToggleLights` (Dimming via Toggles)  
For bulbs that dim with toggle actions:  
```yaml
ToggleLights:
  - lights:
    - switch.toggle_bulb
    toggle: 2  # Number of toggles to reach desired brightness
    num_dim_steps: 3  # Steps in bulb dimming
    toggle_speed: 0.8 # Set time in seconds between each toggle

    light_modes:
      - mode: night
        toggle: 3
```
Toggle lights does not support motion or time based automations, only a mode with a toggle. If you need motion use Light with only on/off.

#### ✅ `IKEALights` and `IKEAMQTTLights` (One Attribute per Command)  
Some bulbs, for example IKEA Trådfri, ignore the `transition` when brightness and colour come in the same command. Put them in `IKEALights` (Home Assistant entities) or `IKEAMQTTLights` (MQTT, like `MQTTLights`) and Lightwand sends brightness and colour as separate commands. The options are the same as for `Lights` / `MQTTLights`.
```yaml
IKEAMQTTLights:
  - lights:
    - zigbee2mqtt/IkeaBulb
    automations:
      - time: '18:00:00'
        light_data:
          brightness: 230
          color_temp: 404
          transition: 3
```
- The commands go in the order you write the keys in `light_data`. The example sets brightness 230 first, and colour temperature 404 four seconds later. Write `color_temp` above `brightness` to set the colour first.
- `transition` is sent with every command. The next command waits `transition` + 1 second, so the bulb has finished the last one. Without `transition` the gap is 1 second.
- Brightness keys (`brightness`, `brightness_pct`, `value`) form one command and colour keys (`color_temp`, `color_temp_kelvin`, `xy_color`, `hs_color`, `rgb_color`, `color`, ...) another. Other keys, such as `state` or `effect`, go with the first command. `light_data` with only brightness or only colour is sent as one command.
- A new command, turning the light off, or a manual change detected by `take_manual_control` cancels the commands that have not been sent yet.
- `IKEALights` are sent through Home Assistant's `light.turn_on`, so `light_data` uses Home Assistant keys (`xy_color: [0.15, 0.26]`, `color_temp_kelvin: 2475`). The Zigbee2MQTT keys (`color: {x: .., y: ..}`, `color_temp`) only work in `IKEAMQTTLights`.

---

## 🧭 Mode Change Events  

### 🔁 Triggering Modes  
Use `MODE_CHANGE` events to activate predefined or custom modes.  

#### ✅ From AppDaemon:  
```python
self.fire_event("MODE_CHANGE", mode='your-mode-name')
```

#### ✅ From Home Assistant:  
```yaml
day:
  alias: "your_mode_name"
  sequence:
    - event: MODE_CHANGE
      event_data:
        mode: 'your-mode-name'
```

> [!TIP]  
> Check out [ModeManagement](https://github.com/Pythm/ad-ModeManagement) example code if you want to automate `away`, `morning`, or `night` modes.  

> [!TIP]  
> Already using events in your automations? Check out the [translation section](https://github.com/Pythm/ad-Lightwand?tab=readme-ov-file#translating-or-changing-modes) on how to listen for a different event than `"MODE_CHANGE"` and using translated mode names.

> [!IMPORTANT]
> As of version 2.1.0 the default automation mode is now called '`automagical`' changed from '`normal`' to better reflect what the mode actually does to avoid confuson. To still keep using the `normal` mode name, keep or change the translations.json to "automagical": "normal". 

---

### 📌 Predefined Mode Names  

| Mode Name | Behavior |  
|----------|----------|  
| `automagical` | Default automation mode for day-to-day usage with lux constraints and conditions. |  
| `morning` | Acts like `automagical` mode with lux/conditions but can be used with specific light settings. |  
| `reset` | Resets modes or adustments on lights back to their `automagical` mode settings. |  
| `away` | Defaults to **off** with motion detection disabled (except `roomtype: hallway` and `outdoor`). |
| `night` | Defaults to **off** with motion detection disabled (except with `night_motion`). Every mode name that starts with `night` acts the same. |  
| `off` | Defaults to **off** with motion detection disabled. Only the exact name `off`: a name that only starts with `off` is not special. |  
| `fire` / `wash` | Turns lights on with **maximum brightness**. `fire` is applied at once in every room, also during a mode delay or a bed hold. |  
| `false-alarm` | Ends a `fire`: the lights go back to what they do in `automagical`. |  
| `custom` | Manual control — **disables all automation**. |  
| `presence` | Not sent as an event. Set by the presence trackers, see Motion Sensors and Presence Trackers. |  

> [!NOTE]  
> These are the names that can be translated to your preference in the translations.json file

**Custom Mode Names**  
- With the exception of `automagical`, `custom` and `reset`, you can define **any** mode name in `light_modes`.  
- You can **overwrite** default behavior by configuring the mode.  
- In addition to `night` (or its translation, such as `nacht`) mode you can configure modes beginning with night, for instance `nightKid`. All modes starting with night will by default turn the light off and disable motion detection. This is not the case for `off`: only the exact name `off` is the built-in off. To turn off one room, send `off_<appName>` (see Change Mode in One Room).
- A room only reacts to a mode that one of its lights defines in `light_modes`, or to a built-in name. Any other mode is ignored by that room. `morning` sent to a room where no light defines it is taken as `automagical`.

---

### 🔄 Setting `automagical` vs `reset` Mode from Automations  
- **Automagical**: Safe for automations; does **not override** manual changes.  
- **Reset**: Forces lights back to their **original `automagical` settings**.  

The design is to use `automagical` in your automations / mode management apps and use `reset` from any user input.
---

### 🏠 Change Mode in One Room  
To change the mode for a single room, use the mode name + `_appName`.  
- `appName` is the name you defined for your app in the configuration.  
- The mode always comes first: `off_kitchen` turns off the room `kitchen`, `night_bedroom` sets only the bedroom to night. `kitchen_off` does **not** work: it is read as the mode `kitchen` for a room called `off`, and is ignored.  
- Every built-in name works this way, also `reset_kitchen`, `custom_kitchen` and `wash_kitchen`.

> [!NOTE]  
> Do not use underscore `_` in app names or mode names. Lightwand splits a mode at the first `_` into mode and room, and logs a WARNING at start for an app name or a mode name with `_`.

As an alternative to firing an event, you can use a **Home Assistant selector** with `selector_input`.  
- The app will update the selector options dynamically based on `MODE_CHANGE` events.
- Version 2.0.0 and later auto populates the selector_input with valid modes for the room.
- Use `selector_input_exclude_modes` to exclude mode names from the selector. Note that if the active mode is not in the selector it will show the old name.
- The options are written 30 seconds after the app starts. `fire`, `false-alarm`, `reset` and `presence` are never in the list.
- Choosing `automagical` in the selector works as `reset`. A mode chosen in the selector is applied at once: the bedroom night lock, `prevent_off_to_automagical`, `prevent_night_to_morning`, the mode delays and a bed hold do not stop it.

```yaml
livingroom:
  ...
  selector_input: input_select.livingroom_mode_light
  selector_input_exclude_modes:
    - away
    - wash
```

> [!NOTE]  
> The selector **does not enforce** validation (e.g., preventing invalid mode names).  
> Use `mode_name + _appName` for precise control over individual rooms.  

---


### 🔄 Translating or Changing Modes

#### Steps to Customize Mode Names
> **If you use English mode names and the `MODE_CHANGE` event you do not need to do anything.** The defaults are built in.

1. **Save the File Persistently**  
   Copy the supplied `translations.json` to a location that persists across sessions and updates (for example `/conf/persistent/lightwand/translations.json`).  

2. **Edit the Translation File**  
   Modify the copy to update the mode names and event settings.  
   > **Tip**  
   > You can specify a custom event name (e.g., `"LIGHT_MODE"`) instead of the default `"MODE_CHANGE"` to match your existing automations.  

   **Only translate the words that already exist in the default file.** The json file only contains mode names with a predefined action.

3. **Add the `ModeTranslation` app (Lightwand 2.3.0 and later)**  
   Add it once to your configuration. It loads the file and language, and logs the names it uses at startup:  

   ```yaml
   mode_translation:
     module: mode_translation
     class: ModeTranslation
     language_file: /conf/persistent/lightwand/translations.json
     language: "en"
   ```  

   | Parameter | Required | Description |
   |---|---|---|
   | `language_file` | No | Path to your copy of `translations.json`. The file in the Lightwand folder is used if omitted. |
   | `language` | No | Language key in the file (`en`, `de`, `no` in the supplied file). `en` if omitted. Quote it: `language: "no"`. Without quotes YAML reads `no` as false, and the language is not changed. |

4. **Make the apps that use mode names start after it**  
   Add `dependencies` to every Lightwand room and every other app that uses the mode names (ModeManagement, ElectricalManagement, and so on):  

   ```yaml
   livingroom:
     module: lightwand
     class: Room
     dependencies: mode_translation
   ```  

   > [!WARNING]  
   > AppDaemon will **not start any app** if a name in `dependencies` does not exist as an app in your configuration. This is how AppDaemon works with all dependencies. Only add it when you have added the `ModeTranslation` app, and if you remove or rename the app, remove it from `dependencies` too.  

   Without `dependencies` an app reads the mode names when AppDaemon happens to start it. Apps defined in files that sort before the file with `ModeTranslation`, or listed above it in the same file, can then start with the English names.  

#### Upgrading from Lightwand 2.2.x
Before 2.3.0 you set `language_file` and `lightwand_language` in **one** of your room apps. That still works, but Lightwand logs a warning once at startup. To migrate:  
1. Remove `language_file` and `lightwand_language` from the room app.  
2. Add the `ModeTranslation` app from step 3 above. `lightwand_language` is called `language` there (`lightwand_language` is also accepted).  
3. Add `dependencies: mode_translation` to your rooms and the other apps that use mode names.  

Changes in 2.3.0 that you will notice: a missing or invalid `language_file` no longer empties all translations, the previous file stays active and an error is logged. The event name and the mode names are unchanged.  

4. **Consistency Across the System**  
   If you translate a word (for instance, `"off"` → `"aus"` and `"night"` → `"nacht"`), **every** app that uses the translation will recognize the new word.
   These mode names are pre defined and have some logic behind it and you can then do modes like "nachtKinderzimmer" (nightChildRoom) to treat the room as in night mode. To turn off only in the livingroom you would use "aus_Wohnzimmer". If you have translated `"off"` → `"aus"`, a call like `off_LivingRoom` is not the built-in off: the room ignores it, unless a light defines a mode named `"off"`.

   The translated names will need to be changed throughout your entire setup in everything from scripts to other automations.

> **Note**  
> **Custom Modes Are Your Choice** Any mode that you create *outside* the predefined set is a light mode where you must specify either state or light_data.
> * These do **not** need to be added to `translation.json`.  


---

#### Quick Reference Table

| Default Mode | Example German Translation | Example Usage |
|--------------|---------------------------|---------------|
| `automagical`| `automatik`               | `automatik_LivingRoom` |
| `off`        | `aus`                     | `aus_Kitchen` |
| `night`      | `nacht`                   | `nacht_Bedroom` |
| `reset`      | `zurücksetzen`            | `reset_Garage` |
| `custom`     | `manuell`                 | `manuell_Security` |

---

> **Note**  
> Translating night also results in the app checking if a mode name starts with the translated name (for example `nacht`), to turn off and prevent motion. Off is only matched as the exact (translated) name.

With this approach you can keep your translations clean, maintain logical consistency across your automations, and extend Lightwand with your own custom modes when needed.
---


#### Upgrading to Lightwand 2.4.0
Nothing has to change in your YAML: every new option is optional and the defaults keep the old behaviour. What you will notice:  
- `keep_on_conditions` is now really evaluated (see Conditions and Constraints below). It was ignored before. If you used it, check that the result is what you expect.  
- A `light_data` without `brightness` (only `color_temp`, `rgb_color`, `effect` ...) now turns the light on and leaves the brightness alone. Z-Wave `value` is limited to 99.  
- A command sent shortly after the opposite command (for example off right after a motion on) is no longer dropped.  
- A mode with only `motionlights` keeps turning the light off when there is no motion, also after midnight.  
- A scheduled time only runs for the list that is active (normal automations, motion or the current mode), and a `turn_off` at `00:00:00` that you define yourself is now carried out at midnight.  
- MQTT lights work with any base topic, not only `zigbee2mqtt/...`.  
- New light lists `IKEALights` and `IKEAMQTTLights` for bulbs that need brightness and colour in separate commands (see Lights Configuration).  
- Conditions and constraints use a stricter, safer evaluator. Read-only calls on `self` and `self.ADapi` (`get_*`, `now_is_between`, `sun_up` ...) work as before. A condition that calls anything else, or uses an unknown name, counts as **false** and logs one warning.  
- A tracker that becomes `unavailable` or `unknown` no longer sets the room to `away`.  
- `prevent_off_to_automagical` also stops `morning`.  
- A bed that is occupied now also holds `away` until the bed is exited (see Bed Sensors below).  
- A broken or missing mode file no longer stops the room from starting.  
- The default of `delay` for motion sensors and presence trackers is `0`, which is what the code always used. (Lightwand 2.6.0 changes the presence default to 600 seconds.)  
- `state: manual` now really means no interaction: no on/off from motion, and no turn off when lux or conditions fail. Manual wins over `motionlights`.  
- Rooms with `exclude_from_custom` (and bedroom/outdoor rooms) still ignore a house-wide `custom` or `wash`, but now accept `custom_<room>` / `wash_<room>` and the modes from the room's own `selector_input`.  
- With `verify_if_executed`, a light that did not follow the command is sent the command again (at most 3 times, then one warning).  
- An outdoor lux change that arrives during the 2 minute reaction limit or a mode delay is applied when it ends, instead of being lost.  
New optional keys: `settle_time` (per light), `night_lock_start` and `night_lock_end` (room), and `any` / `all` as the first item in `conditions` / `keep_on_conditions`.  

#### Upgrading to Lightwand 2.5.0
Nothing has to change in your YAML. What you will notice:  
- Lightwand now needs pydantic 2, which AppDaemon 4.5 and later include. Older AppDaemon versions are no longer supported.  
- Bug fix: `state: pass` in `motionlights` now turns the light on with its `light_data` when motion starts and the light is off, as documented. Before, motion did nothing with `pass`. If you used `pass` to never turn the light on by motion and only turn it off when motion ends, use `state: adjust` instead.  
- Sunrise and sunset times are now calculated once per day from that day's sun times, so an entry like `sunset + 00:30:00` changes the light exactly at its time.  
- A rain or outdoor lux value that is not a number (`unavailable`, `unknown`) keeps the previous value.  
- New states `set_once` and `remember` for timed entries in `automations` and `motionlights` (see Setting `state`).  

#### Upgrading to Lightwand 2.6.0
Nothing has to change in your YAML. What you will notice:  
- New: circadian lighting (see Circadian lighting below). Nothing changes in a room without a `circadian:` block or a `state: circadian`.  
- `take_manual_control` (also on by default for `roomtype: kitchen` and `livingroom`) is stricter. See Manual Changes to Lights below.  
  - A brightness, colour or effect set by hand is kept. The light still turns off when motion ends, and comes back with that look at the next motion. Before, the light stayed on until a new mode.  
  - A light turned off by hand stays off, also at the next motion.  
  - A media player, the `presence` mode and the same mode sent again no longer end the lock.  
  - The lock ends by itself when the light is back at the look the automation would give it now.  
  - Colour and effect changes by hand are now detected. Anything else that changes the colour of such a light (Adaptive Lighting on its own, a scene, another app) counts as by hand.  
  - A change counts after `settle_time`, also for MQTT lights. A dimmer that wobbles, or a bulb that reports values on its way, no longer locks the light.  
- Bedrooms (`roomtype: bedroom`), also without `take_manual_control`: a light turned off by hand now stays off until a new mode, `reset`, or you turn it on. Anything that turns the light off counts, also another app.  
- `state: adjust` lights get their level every time they are turned on by hand, as soon as the light reports that it is on. Before, a Home Assistant light got it after `settle_time` (15 seconds) and a brightness set by hand in those seconds was overwritten.  
- Bug fix: a light that Lightwand had decided to keep off (failing `conditions` or lux, or a mode that turns it off) while it was already off, and that was then turned on by hand, was turned off again at the next check (a lux or weather update), with no log line. It is now a change by hand like any other: with `take_manual_control` the light is locked as you set it, without it the light stays on until the next change.  
- Fixed: fire and wash no longer lock a Z-Wave `value` light. A media player with failing lux no longer turns a locked light off. New INFO lines when a lock starts and ends.  
- New: the colour wheel (`color_wheel` and the `color_` keys in the `circadian:` block), see Colour wheel below.  
- New: `glide: hue` on a `state: circadian` stop takes `direction: forward` or `direction: reverse`. A `glide: hue` that ends on a colour outside the colour wheel no longer jumps at the end.  
- New: a `state: adjust` entry without a brightness, in a room or light with a `circadian:` block, takes its level from the curve.  
- New tool: `tools/lightwand_preview.py` plays a colour wheel day on your lights in a few minutes (see Preview).  
- Bug fix: a presence tracker without `delay` now holds the `presence` mode for 600 seconds (10 minutes) after it comes home. Since 2.0.0 the default was 0, so the `presence` light mode ended at once and was never seen. A `delay` you set yourself is unchanged; set `delay: 0` to keep the old behaviour.  
- Media players: Lightwand now sees every change into or out of an on state at once, from any state, also from `unavailable` or `unknown` and from `idle` or `paused` to `playing`. Before, it only reacted to exactly `off` to `on` and `on` to `off`; anything else was seen at the next check (motion, lux, mode).  
- A media player's `delay` now holds the media mode on every path: motion, lux, `listen_sensors`, presence and a bed exit inside the delay no longer end it. Before, only the change to `off` waited. `on` to `unavailable` or `unknown` now waits for the `delay` too.  
- `standby` and a media player entity that does not exist in Home Assistant now count as off. Before, they counted as on (a missing entity held the media mode for ever).  
- New: `paused_delay` on a media player keeps the media mode for that many seconds while the player is `paused` or `idle`, for example between two episodes. Without it (default 0) `paused` and `idle` end the media mode as soon as the player reports them; before, at the next check. See Media Players.  
- Bug fix: a light that was turned off in a media mode because its lux or `conditions` failed is turned on again when they pass while the media mode lasts. Before, it stayed off until the media mode changed.  
- Changed: `dimrate` in an entry with an `effect` sends only the brightness at each step (and the `transition`, if you set one), so the effect keeps running. Before, the effect started again at every step. See Dimming with `dimrate`.  
- Zigbee2MQTT lights on the circadian curve: what a light can show (brightness, colour temperature, colour) is read from Zigbee2MQTT's own device and group lists, so the first command after a start has the whole look. A room with such lights waits 3 seconds at start for these lists before it sets lights for a media player that is on or for motion. It follows Zigbee2MQTT when you swap a bulb for a plug. See What a light can do.  
- Changed: every `adaptive_sleep_mode` switch in a room now follows the room: on in a night mode, off in any other mode, and set to match at start. Before, only lights with `state: adaptive` turned it on.  
- Bug fix: with `adaptive_sleep_mode` on the room, lights without `state: adaptive` were left on in a night mode. Now they are turned off, and so is a light with `state: adaptive` that Adaptive Lighting does not control when the night starts, for example after the `custom` mode.  
- Bug fix: a light under Adaptive Lighting goes back to Adaptive Lighting when motion ends in a night mode. A light that was off goes off.  
- Bug fixes for `remember` on Hue gradient strips (Zigbee2MQTT): a stored gradient came back the wrong way round, and was then lost when the strip reported its first colour. Only the gradient is stored now, and it is sent in the order that gives the look you set. Looks stored by an earlier version are cleaned up when they are read. The look lock of `take_manual_control` has the same fix.  
- Bug fix for `remember`: what the light shows after a command from Lightwand itself is no longer stored as a change by hand, and neither is a look from another mode or from `custom`. After a change in `custom` the stored look is sent again. See Setting `state`.  
- Bug fix: a restart of AppDaemon or Home Assistant during motion, the motion `delay` or the `presence` mode no longer leaves the lights in motionlights / `presence` until the next event. The `delay` starts again after the restart, and then the room's own mode applies. See Persistent Storage.  

## 📈 Configuring Light Behavior

### 🔁 Setting `light_data`
- **`light_data`** contains attributes like brightness, color, and transition. It defines the **specific light settings** for each scenario (e.g., automations, modes, or motion events).

**Example**:
```yaml
      automations:
        - time: '08:00:00'
          light_data:
            brightness: 80
            transition: 3
            color:
              x: 0.5075
              y: 0.4102
```
- `light_data` with only colour keys (`color_temp`, `color`, `xy_color` ...) or only `effect` turns the light on and leaves the brightness as it is.
- Z-Wave dimmers (MQTT topics with `switch_multilevel`) take `value` 0-99. A higher `value` is sent as 99.

> [!TIP]
> The Hue effect `sunset` starts from the brightness the light gets or already has, and dims down from it. You are free to set a `brightness` together with it.

Lightwand can be used together with the [Adaptive Lighting custom component for Home Assistant](https://github.com/basnijholt/adaptive-lighting) to automatically adjust the minimum and maximum brightness in modes, in addition to turning lights on and off. However, Lightwand does not know what brightness level Adaptive Lighting will set, so when combined with motion the light may dim instead of brighten when motion is detected.

- To use **Adaptive Lighting** in automations, motionlights, or modes, define `state: adaptive`. [Check out the wiki for Adaptive Lighting setup](https://github.com/Pythm/ad-Lightwand/wiki/Combining-Lightwand-with-Adaptive-Lighting-Custom-Component).
- Lightwand 2.6.0 and later can make a curve for brightness and colour temperature itself, without Adaptive Lighting. See Circadian lighting below.

---

### 🔁 Setting `state`
- **`state`**: Controls on/off behavior for lights.
  - **Default behavior** depends on the **mode** being used:
    - In **`automagical` and user defined modes**, the default is **`turn_on`**.
    - In **`away`**, **`night`**, or **`off`** modes, the default is **`turn_off`** (as described in the "Mode Change Events" section).
  - If no `state` is explicitly defined, the mode's default behavior applies.

- **`turn_off`**: Turns the light off at the given time or in the specified mode.
- **`adjust`**: Does not turn the light on or off, but adjusts it to the `light_data` defined for the current state. When the light is turned on by hand, the `light_data` level is sent as soon as the light reports that it is on, so a brightness you set right after that is yours (and locked, with `take_manual_control`). This is not counted as a manual change, also with `take_manual_control`. Without a brightness in `light_data`, in a room or light with a `circadian:` block, the level comes from the circadian curve (see Circadian lighting).
- **`pass`**: Lightwand will apply the `light_data` as a "turn on" command, but **will not send a new command** if the light is already on. Lights running a program (e.g., "sunrise" effect in Philips Hue) will **restart the program** every time a new command is sent.
- **`manual`**: Lightwand will **not interact** with the light in this mode. This includes motion start and motion end, and a failing `lux_constraint` or `conditions` does not turn the light off. A light with only `motionlights` also stays as it is when there is no motion, while its active motionlights state is `manual`. `manual` always wins over `motionlights`: if the active automation or mode is `manual`, motion does nothing, even if `motionlights` are defined.
- **`lux_controlled`**: The light will be on if **lux levels are below the defined `lux_constraint`**.
- **`set_once`**: Sends the `light_data` the first time the entry turns the light on each day. After that the light is only turned on, so it comes back the way someone last set it (effect, colour, brightness). A light that is already on is left as it is. The full `light_data` is sent again the next day, and when another entry or a mode has sent its own `light_data` in between (for example a party mode), so returning to the entry restores its look. Modes that do not turn the light on (`automagical`, `away`, `off` ...) do not count. `dimrate` is not used with this state.
- **`remember`**: Works like `set_once`, but sends what the light last showed while the entry was active, instead of the `light_data`. Lightwand stores what changed: brightness on its own, a new effect replaces the colour, and a colour or gradient change drops the effect. Until something is stored, the `light_data` is sent. Changes are only stored while the light is on and the entry steers it (not in another mode, not in `night`, `fire` or `wash`). An entry under `motionlights` steers the light only while there is motion: a change after the motion has ended is not stored. A change is stored once the light has reported the same look for `settle_time` (default 15 seconds), so the values a light reports while it fades in are not stored; a light turned off before that keeps nothing of the change. The stored data is kept over days and restarts (see Persistent Storage).
- **`circadian`**: Brightness and colour temperature come from the circadian curve. An entry that writes a brightness or a colour is a stop of the curve. See Circadian lighting below.

> [!NOTE]
> `set_once` and `remember` only work in entries with a `time`. Without a time it is a static setting and is treated as `turn_on`. They are not supported for `ToggleLights`.

> [!IMPORTANT]
> Anything that changes the light while a `remember` entry is active is stored, also another automation (for example a wake up light with a sunrise effect). With `set_once` the light comes back with that change on the next turn on. Set the time of the entry after the latest time such an automation can run.

What `remember` does with its own commands and with changes in `custom`:

- What the light shows in the first 15 seconds (or `settle_time`, when that is longer) plus the `transition` after Lightwand sent it a look is the result of that command, and is not stored. That is the first turn on of the day and the way back from another mode. After a normal turn on by motion (the light is only turned on) a change is stored right away.
- A change in the `custom` mode is not stored. When the light has shown it for `settle_time`, or was turned off with it, the entry sends its stored look again when it takes over.

On a Hue gradient strip through Zigbee2MQTT:

- A gradient is stored on its own (`gradient`, up to 9 colours), without the `color` that Zigbee2MQTT reports with it. A colour, colour temperature or effect set after it replaces it.
- Zigbee2MQTT turns a gradient round when it sets it, but not when it reports it. Lightwand sends a stored gradient in the opposite order, so the strip shows it as you set it. A `gradient` in your own `light_data` is sent as you wrote it.
- If a later version of Zigbee2MQTT stops doing that, Lightwand notices it after it has sent a stored gradient, logs one WARNING and changes the order. Your own `light_data` you must turn round yourself.
- The style (`mirrored`, `scattered`), scale and offset of a gradient are not stored.
- Setting the effect that Zigbee2MQTT still reports is not seen as a change. Set another effect first.

**Example**:
```yaml
      motionlights:
      - time: '07:55:00'
        state: remember
        light_data:
          brightness: 100
          effect: colorloop
      - time: '21:00:00'
        light_data:
          brightness: 60
          effect: fireplace
```

**Example**:
```yaml
      light_modes:
        - mode: decor
          state: lux_controlled
      lux_constraint: 5000
```

> [!TIP]
> To enable lux control in a mode, include `state: lux_controlled`.

---

### 🌅 Circadian lighting
Lightwand 2.6.0 and later can make the curve itself: brightness follows your day, colour temperature follows the sun. It does not need Adaptive Lighting.

- **Brightness** rises when the room leaves night, stays at the day level, and winds down to the end level at `dimmed_by`.
- **Colour temperature** is coolest at solar noon and warm at sunrise, at sunset and after sunset. Mornings start cooler than evenings end (`morning_cool`).
- **Colour wheel** (optional, `color_wheel: true`): a colour light goes round the colour wheel instead, from a morning colour to an evening colour. See Colour wheel below.

> [!IMPORTANT]
> **The day of the curve starts when the room leaves night.** You do not have to configure a night mode: `night` is built in and turns the lights off. Set the room to `night` in the evening and to another mode in the morning, for example `morning` or `automagical`. A room that never goes to night starts its day at the end of `wake_window`.

#### What follows the curve

| Light in YAML | Result |
|---|---|
| Room has a `circadian:` block, light has neither `automations` nor `motionlights` | Follows the curve |
| Light has `motionlights` (also an empty `motionlights:`) and no `automations` | As before: off without motion. Write `state: circadian` in the motion entry to get the curve during motion |
| Light has its own `automations` | The curve only in entries with `state: circadian` |
| `state: adjust` entry without a brightness, in a room or light with a `circadian:` block | Never turns on or off by itself. When the light is on, or turned on by hand, it gets the brightness (and colour) of the curve, and follows it |
| `switch.` entity, `ToggleLights`, Z-Wave binary switch topic | Never by itself |
| `circadian: false` on the light | Never by itself |
| Room without a block | `state: circadian` still works, with the defaults and the light's own block |

A plug in a light list looks like a bulb to Lightwand. In a room with a `circadian:` block, give it `circadian: false`.

A mode or `motionlights` with no state of its own (or `state: lux_controlled`) builds on the curve when the entry it builds on is `state: circadian`, or a `state: adjust` entry without a brightness:
- `offset` is added to the brightness of the curve.
- A brightness in `light_data` is sent as written, the colour comes from the curve.
- A colour in `light_data` is sent as written, the brightness comes from the curve.
- A brightness written in a motion entry is the lowest it gets: motion never makes the light darker than the curve.

A mode with `state: turn_on` (or any other state) uses its own `light_data` and takes nothing from the curve.

Example: a dining table light that only modes turn on, at the brightness of the curve:

```yaml
    - lights:
      - light.dining_table
      automations:
      - state: adjust          # never on or off by itself; the level comes from the curve
      light_modes:
        - mode: meal           # on, at the brightness of the curve
        - mode: "more light"
          offset: 10           # the curve + 10
        - mode: movie
          state: turn_off
```

#### What a light can do
The curve only sends what a light can show.

- Home Assistant lights: brightness always. A colour temperature only when `supported_color_modes` has `color_temp` or a colour mode. A light with only `brightness` / `onoff` gets brightness.
- Zigbee2MQTT lights: `brightness`, `color_temp` and `color` when Zigbee2MQTT says the device has them. Lightwand reads Zigbee2MQTT's lists at start and when they change (`<base topic>/bridge/devices` and `<base topic>/bridge/groups`, no configuration needed). At start the room waits 3 seconds for the lists before it sets lights for a media player that is on or for motion. A group gets what all its members can show. An on / off plug in a light list gets a plain ON and no refreshes.
  - A light that is not in the lists, a device with several endpoints and a group with an unknown member are learned from their own reports instead: such a bulb gets a plain ON first after a restart, and the rest of its look as soon as it reports.
  - With several lights in one `lights` list, the first one decides.
  - A list that can not be read gives one WARNING, and what was known is kept.
- Z-Wave dimmer topics get the brightness as `value` (0-99), and no colour.
- `light_data` you write yourself (stops, modes, motion) is always sent as written.

#### Settings
All keys are optional. The block of the room applies to every light in the room. A `circadian:` block on a light wins over the room's.

| Key | Default | Meaning |
|---|---|---|
| `ramp_up` | `'00:30:00'` | Length of the rise from the start level to the day level |
| `wake_window` | `['04:00:00', '11:00:00']` | Room only. The start of the day always lies inside it |
| `wind_down` | `'sunset'` | When dimming starts. Clock or sun time, like `'sunset - 00:30:00'` |
| `wind_down_orLater` | `'19:00:00'` | Dimming never starts earlier than this. Clock or sun time |
| `wind_down_min` | `'01:00:00'` | Shortest wind-down. Dimming starts at the latest this long before `dimmed_by` |
| `dimmed_by` | `'22:00:00'` | The light has reached the end level |
| `brightness_start` | 80 | Level when the day starts (1-254) |
| `brightness_max` | 254 | Day level (1-254) |
| `brightness_end` | 50 | Evening level, held through the night (1-254) |
| `kelvin_warm` | not set | Colour at sunrise, sunset and at night (1000-25000) |
| `kelvin_cool` | not set | Colour at solar noon (1000-25000) |
| `morning_cool` | 0.7 | How cool the morning starts, 0-1 of the way from warm to cool. 0 turns it off |
| `send_color` | true | false: brightness only |
| `transition` | 2 | Seconds, for turn on, mode change and motion |
| `join_transition` | 60 | Seconds, when a lit light leaves the `morning` mode for `automagical` |
| `interval` | 300 | Seconds between refreshes of a lit light. 0: no refreshes |
| `tick_transition` | 20 | Seconds, transition of a refresh |
| `max_step` | 10 | Largest brightness step of a refresh (1-10). On a steep part of the curve the refresh comes earlier |

- Both kelvin keys: the colour follows the sun. One kelvin key: that colour temperature all day. None: brightness only.
- The `color_` keys of the colour wheel are in the same block, see Colour wheel below.
- Quote clock times (`'22:00:00'`).
- A wrong value or an unknown key logs a WARNING, and the key keeps its default (or the room's value).
- Without a sunrise and a sunset that day (polar night) the colour is warm, with the morning colour from the start of the day until the middle of the day. One WARNING is logged.

#### Example: a room with the block
```yaml
livingroom:
  module: lightwand
  class: Room
  circadian:
    ramp_up: '00:45:00'
    dimmed_by: '22:00:00'
    brightness_start: 60
    brightness_max: 230
    brightness_end: 40
    kelvin_warm: 2200
    kelvin_cool: 5000
  Lights:
    - lights:
      - light.living_room_ceiling          # follows the curve
      light_modes:
        - mode: morning
          offset: 40                       # curve + 40
        - mode: movie
          offset: -40                      # curve - 40
        - mode: cleaning
          light_data:
            brightness: 254                # 254, colour from the curve
    - lights:
      - light.living_room_floor_lamp
      circadian:
        brightness_max: 180
      automations:
        - state: circadian                 # written, because the light also has motionlights
      motionlights:
        offset: 50
      light_modes:
        - mode: morning                    # its own morning look
          light_data:
            brightness: 90
            color_temp_kelvin: 2400
            transition: 5
```

A winter weekday (sunrise 09:00, sunset 15:30). The room leaves night for `morning` at 06:40:

| Time | Ceiling | Floor lamp |
|---|---|---|
| 06:40 | 100 at 3623 K | 90 at 2400 K |
| 07:25 | 254 at 3623 K | 90 at 2400 K |
| 08:00, `automagical` | 230 at 3623 K over 60 s | 180 at 3623 K over 60 s |
| 13:00 | 230 at 4673 K | 180 at 4673 K |
| 20:30 | 135 at 2200 K | 110 at 2200 K |
| 20:30, mode `movie` | 95 at 2200 K | 110 at 2200 K |
| 20:30, motion | no motionlights | 160 at 2200 K |

The same settings, winter and summer. The room leaves night at 06:30:

| Time | Winter (sun 09:00-15:30) | Summer (sun 04:00-22:40) |
|---|---|---|
| 06:30 | 60 at 3623 K | 60 at 3623 K |
| 07:00 | 186 at 3623 K | 186 at 3623 K |
| 12:00 | 230 at 4950 K | 230 at 4878 K |
| 18:00 | 230 at 2200 K | 230 at 3788 K |
| 20:00 | 181 at 2200 K | 230 at 3030 K |
| 21:30 | 54 at 2200 K | 135 at 2532 K |
| 22:00 | 40 at 2200 K | 40 at 2387 K |

#### Example: colours with stops
`state: circadian` entries with a colour or a brightness are stops. The light glides from one stop to the next, holds the last one until midnight, and takes what an entry does not write from the curve. Repeat a colour to hold it.

```yaml
  MQTTLights:
    - lights:
      - zigbee2mqtt/hall_ledstrip          # Zigbee2MQTT keys. Brightness from the curve
      automations:
        - time: '00:00:00'
          state: circadian
          light_data:
            color: {x: 0.5512, y: 0.3956}  # orange
        - time: '06:30:00'
          state: circadian
          light_data:
            color: {x: 0.5512, y: 0.3956}  # orange held until 06:30
        - time: '07:30:00'
          state: circadian
          light_data:
            color: {x: 0.3127, y: 0.3290}  # white
        - time: '16:00:00'
          state: circadian
          light_data:
            color: {x: 0.5075, y: 0.4102}  # yellow
        - time: 'sunset + 00:30:00'
          orLater: '20:00:00'
          state: circadian
          light_data:
            color: {x: 0.5512, y: 0.3956}  # orange, held until midnight
```

- In `Lights` and `IKEALights` write Home Assistant keys (`color_temp_kelvin`, `xy_color`, `rgb_color`, `hs_color`). In the MQTT lists write Zigbee2MQTT keys (`color_temp` in mired, `color`).
- Colour temperature glides in mired. xy, RGB and hue / saturation glide through CIE u'v'. A brightness glides in a straight line.
- `glide: hue` on an entry takes the way round the colour wheel to the next stop. Both stops need a colour (xy, RGB or hue / saturation).
- With `glide: hue` the shorter way round is taken. Add `direction: forward` (the hue goes up: red, yellow, green, blue) or `direction: reverse` (the hue goes down: red, magenta, blue) to choose the way. `direction` without `glide: hue` logs a WARNING.
- A stop with a colour that is stronger than the colour wheel (like red `0.7006, 0.2993`) is reached without a jump at the end of a `glide: hue`.
- `effect`, `gradient`, `gradient_scene`, `rgbw_color`, `rgbww_color`, `white`, `color_name`, `brightness_pct`, `brightness_step` and `brightness_step_pct` are sent as written and do not glide. One WARNING is logged. A light with an effect gets no refreshes.
- `dimrate` is not used with `state: circadian` (one WARNING).
- If `orLater` or `fixed` pushes a `state: circadian` entry out of order, it is left out that day, with a WARNING.

#### Colour wheel
A fade between two stops goes in a straight line through the colour wheel: red to blue passes a pale pink in the middle. The colour wheel keeps the colour strong all day. The colour moves along the edge of the wheel, as a colour mode of the `circadian:` block next to the white curve.

| | Brightness | White curve | Colour wheel |
|---|---|---|---|
| Day start (leaving night) | `brightness_start` | the morning colour temperature | `color_morning_start` |
| Morning ends | after `ramp_up` | follows the sun | `color_morning_end` at `color_morning_until` |
| Evening (`dimmed_by`), held at night | `brightness_end` | `kelvin_warm` | `color_evening_end` |
| Switched on by | the block | `kelvin_warm` / `kelvin_cool` | `color_wheel: true` |

`color_wheel: true` on a light (or on the room) is all you need: the defaults give a red morning that turns to blue in the evening, through magenta. Brightness still comes from the curve. Lights without the key keep the white curve or their own stops.

```yaml
livingroom:
  module: lightwand
  class: Room
  circadian:                        # times, brightness and the white curve, as before
    dimmed_by: '22:00:00'
    kelvin_warm: 2200
    kelvin_cool: 5000
  MQTTLights:
    - lights:
      - zigbee2mqtt/living_room_strip
      circadian:
        color_wheel: true           # every colour key at its default
    - lights:
      - zigbee2mqtt/living_room_ceiling   # keeps the white curve
```

All keys are optional, in the room's block or a light's block (the light wins). Degrees are the hue of the Home Assistant colour picker: red 0, yellow 60, green 120, cyan 180, blue 240, magenta 300.

| Key | Default | Meaning |
|---|---|---|
| `color_wheel` | false | true: the colour goes round the wheel instead of the white curve |
| `color_morning_start` | 20 | Colour when the room leaves night |
| `color_morning_end` | 0 | Colour the morning arrives at. The day path starts here |
| `color_morning_until` | `'sunrise + 01:00:00'` | When the morning colour is reached. Clock or sun time |
| `color_morning_until_orLater` | `'11:00:00'` | The morning never ends earlier than this |
| `color_evening_end` | 240 | Colour at `dimmed_by`, held through the night |
| `color_direction` | `reverse` | `reverse`: the degrees go down (red, magenta, blue). `forward`: up (red, yellow, green, blue) |
| `color_offset` | 0 | Degrees this light is from the shared path after the morning (-360 to 360) |
| `color_offset_end` | same as `color_offset` | The offset at `dimmed_by`. It changes evenly in between |
| `color_morning_offset` | 0 | Degrees this light is from the shared path during the morning |
| `color_speed` | 1 | Degrees per second when lights close up, move apart or cross the red / pink border |

The day of a colour wheel light:
1. **Morning.** When the room leaves night (the start of the day, as for the brightness), the colour starts at `color_morning_start` and moves to `color_morning_end`. It gets there at the later of `color_morning_until` and `color_morning_until_orLater`.
2. **Day path.** From `color_morning_end` to `color_evening_end` at `dimmed_by`, at an even pace for the eye. It does not rush through orange and hang in yellow-green.
3. **Night.** The evening colour is held. When the room leaves night, a light that is on changes to the morning colour over `join_transition`.

- The morning and the day path both go in `color_direction`. Pick colours so that the way in that direction is the one you want: with `reverse`, a morning from 0 to 40 goes almost all the way round (0, 300, 200, 100, 40).
- The same colour at both ends of a part holds that colour (no turn).
- The day path follows the clock, not the room: two rooms with the same settings show the same colour after the morning, even if they left night at different times.
- `send_color: false` turns the colour off: brightness only.
- Modes and stops with their own colour win, as before. `offset` in a mode still changes the brightness.
- A light that can not show a colour gets only the brightness, with one WARNING. A plug gets a plain on, as before.
- A wrong value or an unknown key logs a WARNING, and the key keeps its default.
- After a restart the light takes the place the clock gives it at the next event.

**The red / pink border.** Red next to pink or magenta clashes. The hues from 340 to 360 are a border zone:
- While the shared path (the path without any offset) is in the zone, every light has offset 0, and the path crosses the zone at `color_speed`.
- Before the zone a light with an offset closes up at `color_speed`, so that it is on the shared path when the path enters the zone. After the zone it moves out again at the same speed.
- When the morning ends in the zone (the default: `color_morning_end` 0, `reverse`), each light goes from its morning colour to the end of the zone (340). They all arrive at the same moment, each at its own speed. A light with an offset then moves out to it.
- It works the same with `forward`: the lights close up before 340, cross 340 to 0 together, then move apart.

**Two lights that look good together.** Give the second light an offset. The rooms do not need to talk to each other.

```yaml
  MQTTLights:
    - lights:
      - zigbee2mqtt/living_room_strip
      circadian:
        color_wheel: true                # 20 in the morning, 0 at the end of it, then 340 ... 240
    - lights:
      - zigbee2mqtt/tv_corner_strip      # may be in the room next door
      circadian:
        color_wheel: true
        color_morning_offset: -10        # 10 in the morning, 350 at the end of it
        color_offset: -40                # after the morning 40 degrees on: 300 ... 200
```

A winter day, sunrise 09:15, leaving night at 07:00:

| Time | living_room_strip | tv_corner_strip |
|---|---|---|
| 07:00 | 20 | 10 |
| 11:00 (end of the morning) | 0 | 350 |
| 11:00:20 | 340 | 340 |
| 11:01 | 340 | 300 |
| 22:00 and the night | 240 | 200 |

- To try other looks, change only `color_offset`: 15 to 40 gives calm neighbours, 120 a lively three-colour look, 180 opposite colours.
- With `reverse` a negative offset is ahead of the other light on its way.
- `color_offset_end: 0` gives both lights the same colour at `dimmed_by`.

**Preview.** `tools/lightwand_preview.py` plays one room's colour wheel on the real lights through Home Assistant: a whole day in a few minutes, or one full turn of the wheel (`--circle`) to see how two lights look together all round. It reads your AppDaemon config and needs a Home Assistant token in the environment variable `HA_TOKEN` (it is never stored).

```bash
export HA_TOKEN=your_long_lived_token
python3 tools/lightwand_preview.py --ha-url http://homeassistant.local:8123 \
    --config /path/to/apps/lightwand.yaml --room livingroom \
    --entity zigbee2mqtt/living_room_strip=light.living_room_strip \
    --entity zigbee2mqtt/tv_corner_strip=light.tv_corner_strip \
    --minutes 3 --sunrise 09:15 --sunset 15:30 --reset
```

- `--entity` gives the Home Assistant entity of a Zigbee2MQTT topic. `--light light.x` plays only that light (without `--config`: the default look).
- `--minutes` (default 3) is the length of the day. The moments the colour moves at `color_speed` are played in real time.
- `--circle` plays one full turn. `--brightness N` uses a fixed brightness instead of the curve.
- `--wake`, `--sunrise`, `--sunset` set the day that is played (default 07:00, 08:00, 16:00).
- `--dry` prints what would be sent and sends nothing.
- While it runs Lightwand sees the lights changed by hand: with `take_manual_control` they are locked afterwards. `--reset` sends the mode `reset_<room>` at the end; or change the mode yourself.
- It needs Python 3 and PyYAML for a YAML config (`pip install pyyaml`).

#### Start of the day
The day starts when the room leaves a night mode for any mode except another night mode, `off` or `away`. That can be a mode event, the room's `selector_input`, or a bed that is exited.

- Inside `wake_window`: the lights start at `brightness_start` and rise for `ramp_up`.
- Before the window: the lights hold the night level until the window opens.
- No start by the end of the window: the end of the window counts. A room that first leaves night at 11:30 turns on 30 minutes into the rise. The window itself turns nothing on.
- A light that is already lit keeps its place and never drops back.
- A light that is lit while the room is in night (`night_motion`, or its own night mode with `state: circadian`) gets the evening level and the warm colour, plus its own `offset`.

`morning` is optional. Give it an `offset` to get more light on the curve, or its own `light_data`. When the room goes from `morning` to `automagical`, a lit light joins the curve over `join_transition`.

#### With ModeManagement
- Keep `wake_window` wide enough for `morning_start_listen_time` and `execute_morning_at`.
- Set `dimmed_by` at or before `night_start_listen_time`: the lights should be down before night mode.

#### Refreshes and changes by hand
A refresh only updates the look of a light that is on by the curve. It never turns a light on or off.
- With `take_manual_control` a light you changed by hand is locked and gets no refreshes until the lock ends (see Manual Changes to Lights).
- Without the option, the next refresh that changes the look sends the curve again.

The start of the day is kept over a restart, see Persistent Storage.

---

### 📈 Automations
Automations are configured by defining an array of time-based rules. These can be **clock-based**, **solar-based** (using sunrise/sunset times), or a combination of both.  

**Key Rules for Automations**:
- When `lightmode` is set to `automagical`, Lightwand checks for defined `light_data` and `state` in `automations`.
- Automations can also be configured under `motionlights` and `light_modes`.  
- **For a light to turn on** when the selected lightmode is an automation, **both `lux_constraint` and `conditions` must pass**.  

#### Defining Times  
- Automations use `time` to define when changes occur.  
- Use `orLater` to combine solar and clock-based times for seasonal accuracy.  
- If `orLater` is used, all subsequent times are shifted by the same `timedelta` unless `fixed: True` is defined.  
- `fixed: True` locks the time from being moved or deleted.  

**Example**:  
```yaml
      automations:
        - time: '08:00:00'
          orLater: 'sunrise + 00:15:00'
        - time: '20:00:00'
          fixed: True
          state: turn_off
```

> [!TIP]  
> You can now set `log_level: DEBUG` for the app to see how times are adjusted.

> [!NOTE]  
> If `time: '00:00:00'` is not defined, a default `turn_off` state will be applied at midnight if other times are configured in automations or motionlights.  

> [!NOTE]  
> A `turn_off` automation at `00:00:00` that you define yourself is carried out at midnight. Without one, nothing happens at midnight (a light that only has `motionlights` keeps following motion).  

> If only `time` is provided in automations, the light will turn on if conditions are met. However, if no `light_data` is defined, nothing will be adjusted.  

---

### 🌫️ Motion Behavior  
Configure `motionlights` to define how lights react to motion detection.  

**Minimum Configuration**:  
```yaml
  motion_sensors:
    - sensor: binary_sensor.yourMotionSensor
  Lights:
    - lights:
      - light.hall_ceiling
      motionlights:
```

**Key Rules for Motion Behavior**:  
- For the light to turn on, **both `lux_constraint` and `conditions` must pass** if the lightmode is `automagical`.  
- If another mode is active, behavior depends on how that mode is configured.  

**Example with `motionlights` and `light_data`**:  
```yaml
      motionlights:
      - time: '00:00:00'
        light_data:
          brightness: 3
      - time: '03:00:00'
        state: turn_off
      - time: '06:50:00'
        light_data:
          brightness: 160
      - time: '08:30:00'
        orLater: 'sunrise + 00:15:00'
        light_data:
          brightness: 180
      - time: 'sunrise + 01:30:00'
        light_data:
          brightness: 120
      - time: '20:00:00'
        orLater: 'sunset + 00:30:00'
        dimrate: 2
        light_data:
          brightness: 3
```

> [!NOTE]  
> When motion is active, the light will **not dim down**. Motion detection will also **not reduce brightness** if another mode sets brightness higher.  

> [!NOTE]  
> Motion detection is **deactivated** while a **media player is on** (or its `delay` / `paused_delay` runs), in `off` and `custom`, in a night mode (unless `night_motion`), and in `away` (unless `roomtype: hallway` or `outdoor`). A light without `motionlights` never reacts to motion.  

---

### 🔄 Configuring Light Modes  
Light modes are defined under `light_modes` as an array. They can include:  
- `automations` for time-based settings and `motionlights`.
- `light_data` for specific attributes  
- `state` (e.g., `lux_controlled`, `turn_off`, or `manual`)  

**Example with Multiple Configurations**:  
```yaml
      light_modes:
        - mode: morning
          light_data:
            brightness: 220
            transition: 3
            color_temp: 427
        - mode: decor
          offset: -20 # Optional offset from brightness defined in automagical mode
        - mode: tv
          state: turn_off
        - mode: away
          state: lux_controlled
        - mode: nightKid
          state: manual
        - mode: night
          automations:
            - time: '00:00:00'
            - time: '03:00:00'
              state: turn_off
            - time: '23:00:00'
          motionlights:
            - time: '00:00:00'
              light_data:
                brightness: 5
                transition: 3
            - time: '06:00:00'
              light_data:
                brightness: 15
                transition: 3
        - mode: lowAutomation
          automations:
            - light_data:
                brightness: 20
```

> [!TIP]  
> Use `noMotion: True` in a mode to **prevent motion detection** from altering the light.  

- A mode with a list in `automations` takes its settings from that list only. `state`, `light_data` and `offset` written directly on the same mode are ignored.
- A mode with its own `motionlights` uses them for motion in that mode. A mode with only `motionlights` keeps the light off when there is no motion.
- Without its own `motionlights`, motion in a mode uses the light's `motionlights`, but never makes the light darker than the mode: if the mode is brighter, the mode's look stays. A mode with `state: manual` or `state: pass` is left as it is at motion.
- A light that does not define the room's current mode does what it does in `automagical`, except in the built-in `away`, `off`, `night` (off), `fire`, `wash` (maximum) and `custom` (nothing).

---

### 🛠️ Additional Options and Configurations  

There are several options to fine-tune how lights behave:  

#### **Dimming with `dimrate`**  
Use `dimrate` in automations to control how quickly brightness changes (e.g., `dimrate: 2` = 1 brightness unit per 2 minutes). The light will **dim from the last timed brightness** until the target brightness is met. When the entry has an `effect`, each step sends only the brightness (and the `transition`, if you set one), so the effect keeps running. A light that is not on gets the whole `light_data`.

#### **Adjust Brightness with `offset`**  
Use `offset` to dynamically increase or decrease brightness for dimmable lights when `motionlights` or `light_modes` are active. The offset is applied to the brightness defined in automations `light_data`.  

**Example**:  
```yaml
  motionlights:
    offset: 35
```

> [!NOTE]  
> If the currently selected light mode is **not configured with automations**, `motionlights` with `offset` will **not activate**.  


#### **Room-Level Options**  
- `exclude_from_custom`: Excludes the room from house-wide `custom` and `wash` events (useful for outdoor or kid’s rooms). The room can still be set explicitly with `custom_<appName>` / `wash_<appName>` or by its own `selector_input`. Bedrooms and outdoor rooms behave the same way.  
- `prevent_off_to_automagical`: While the room is in `off`, a new `automagical` or `morning` is ignored. `reset` and other modes still work.  
- `prevent_night_to_morning`: While the room is in a night mode, a new `morning` or `automagical` is ignored. `reset` and other modes still work.  

> [!TIP]  
> If preventing automagical mode, use `reset` mode or set a light mode for the spesific room to turn on lights.


#### **Light and Room-Level Options**  
- `night_motion`: Enables motion detection during `night` mode.  
- `dim_while_motion`: Enables dimming of lights when motion is detected: while there is motion, timed motion entries, lux and conditions keep updating the light (it may dim or turn off). Without it the motion look stays until motion ends.
- `take_manual_control`: Keeps a light the way you changed it by hand. On by default for `roomtype: kitchen` and `livingroom`. See Manual Changes to Lights below.
- `verify_if_executed`: Checks 17 seconds plus the transition after each command that the light followed it, and sends the command again if not (up to 3 times, then one WARNING).

These options can be configured either for room or for each individual -lights. On a light, `options` can also be a dict that turns a room option off for that light only:
```yaml
    - lights:
      - light.kitchen_table
      options:
        take_manual_control: false
```

#### **Holiday Lights Control**
Set an `input_boolean` (or similar) as `enable_light_control` for switches/lights you only use for special occations like christmas or during winter time.  
The app will control the light/switch only if this switch is ON. The switch is read when the app starts, so restart the app after changing it. Use `light_control_state` on the light to use another state than `on` (for example `light_control_state: 'off'`).  
If the switch is OFF, the app will leave the light untouched, allowing other tasks to use it.

> **NOTE**  
> The Holiday lights control setting is read only at startup, so you must restart AppDaemon (or the app) to enable/disable control.

**Example**:  
```yaml
  # Configure in room
  roomtype: kitchen
  options:
    - exclude_from_custom
    - dim_while_motion
    - prevent_off_to_automagical
    - prevent_night_to_morning
  MQTTLights:
    - lights:
      - zigbee2mqtt/ENTRE_Switch
      # Configure in light
      options:
        - night_motion
        - take_manual_control
      enable_light_control: input_boolean.holiday_light_control
```

> [!TIP]  
> Use one `input_boolean` switch to disable holiday lights and hide related modes in the Home Assistant frontend.  

---

### 🏠 Room Types

With the release of **Lightwand v2.1.0** you can now assign a *room type* to your apps by configuring one of the predefined types with `roomtype`.  
The room type automatically configures a set of default options and some additional behavior that is tailored to the particular space.  
Below is a quick overview of the pre‑configured room types – more advanced options will become available for each type in future releases.

| Room type | Default behaviour |
|-----------|--------------------|
| **outdoor** | • Motion sensors trigger lighting during *away* and *night* modes.<br>• Excludes the room from the *custom* mode and the *wash* mode. |
| **bedroom** | • Excludes the room from the *custom* mode and the *wash* mode.<br>• Logic to prevent *automagical* mode or a *reset* when *night* mode is active, unless the mode name includes the room name between 10:00:00 after morning and until 05:00:00 before morning routine starts. Change the times with `night_lock_start` and `night_lock_end` on the room.<br>• A light turned off by hand stays off until a new mode, `reset`, or you turn it on (see Manual Changes to Lights). |
| **hallway** | • Motion triggers lighting during *away* mode. |
| **livingroom** | • `take_manual_control` is on by default. |
| **kitchen** | • `take_manual_control` is on by default. |

---

## 🌦️ Sensors & Constraints  

### 🌤️ Weather Sensors  

#### 📌 Notes  
- **Weather Data**: Use the [ad-Weather](https://github.com/Pythm/ad-Weather) app for **optimal integration**. It consolidates all your weather sensors into a single app and publishes events for other apps to consume.  
  > ⚠️ **Important**: If a room has its own outdoor lux sensor (`OutLux_sensor`, `OutLuxMQTT`, `_2`), the room uses **those** while they report, and the lux from the `ad-Weather` app if they have been silent for 20 minutes. Use it for a room on another side of the house: configure the main sensor in `ad-Weather` and the other side's sensor in the room. A sensor configured in both places is just used twice. Without own sensors the lux from `ad-Weather` is used. Rain always comes from `ad-Weather`; a value it does not have is sent as `None` and counts as no rain.

You can define **two outdoor lux sensors**. The second sensor can be defined with a suffix of `_2`. The app will use the **higher lux value** or the **last updated value** if the other sensor hasn't updated in the last 15 minutes. Use `OutLux_sensor` for Home Assistant sensors and `OutLuxMQTT` for MQTT sensors. Always configure the first one (`OutLux_sensor` or `OutLuxMQTT`): a `_2` sensor alone is a wrong configuration.

- Only **one room lux sensor** can be defined, and it can be either an MQTT or Home Assistant entity.  
- MQTT lux sensors are read from `illuminance` (Zigbee2MQTT) or `value` (Z-Wave) in the payload.  
- **Rain** comes only from the `ad-Weather` app. With rain above 1, `lux_constraint` is raised by 1.5 times.  
- Lux changes are applied at most once every 2 minutes. A change that comes inside those 2 minutes, or while a mode delay runs, is applied when it ends.  

**Example**:  
```yaml
  OutLux_sensor: sensor.lux_sensor
  OutLuxMQTT_2: zigbee2mqtt/OutdoorHueLux
  RoomLux_sensor: sensor.lux_sensor
  RoomLuxMQTT: zwave/KITCHEN_sensor/sensor_multilevel/endpoint_0/Illuminance
```

---

### 📡 Motion Sensors and Presence Trackers  

You can define the **time delay** (in seconds) after motion detection before the lights return to automagical settings. You can also define **constraints** for each sensor using an python `if` statement checked againts the ast_evaluator.py. These constraints must be `true` for motion to activate. 

**Example**:  
```yaml
  motion_sensors:
    - sensor: binary_sensor.yourMotionSensor
  MQTT_motion_sensors:
    - sensor: zigbee2mqtt/KITCHEN_sensor
      delay: 60
      constraints: "self.now_is_between('06:50:00', '23:00:00') and self.get_tracker_state('person.wife') == 'home' or self.get_state('switch.coffee_machine') == 'on' "
```

- A Home Assistant motion sensor counts as motion when it is `on` or `open`. Any other state, also `unavailable` or `unknown`, counts as no motion and starts the `delay` countdown.  
- An MQTT motion sensor is read from `occupancy` (Zigbee2MQTT), `value` 8 / 0 (Z-Wave) or `contact` (`false` = open = motion).  
- `delay` (default 0) is how long the light stays in its motion look after the last sensor reports no motion.  

> [!TIP]  
> Tracker will set mode as `away` when not home, but there are **no restrictions** on calling new modes or switching to `automagical` when in `away` mode.  

For **presence tracking**, define the trackers in the `presence` section (`tracker` or `sensor`, `delay`, `tracker_constraints` or `constraints`). When a tracker is `home`, the app will switch to `presence` mode.  If `presence` is not defined in `light_modes` or constraints are not met then the room will switch to `automagical` mode. If all defined trackers are **not home**, the room will switch to `away` mode.  
- `presence` works like a welcome-home mode on top of the room's mode: it is applied when a tracker comes home, and held for that tracker's `delay` seconds (default 600, 10 minutes), like motion. Then the room's own mode applies again.  
- A tracker that becomes `unavailable` or `unknown` is ignored: it does not set the room to `away`.  
- A room in `off` or `custom` is not set to `away`.  
- Someone coming home while the room is in `away` (also after leaving during the night) sets the room to `automagical`.  
- At start-up the mode stored in the room's file (see Persistent Storage) wins over the trackers.  

**Example**:  
```yaml
  presence:
    - sensor: person.wife
      constraints: "self.now_is_between('06:30:00', '23:00:00') "
```

> [!NOTE]  
> Trackers will **not change modes** when returning home unless the current mode is `automagical` or `away`.  

---

### 🛏️ Bed Sensors   
- The `bed_sensors` feature keeps the room in **night** mode until the bed is exited.  
  You can define a constraint for the bed sensor that, when it is not true, prevents the bed from being considered *occupied*.
- While a bed is occupied and the room is in night, every mode that would take the room out of night (`automagical`, `morning`, `reset`, `away` ...) is held as the *pending* mode. The newest pending mode wins. When all beds are empty for `delay` seconds the pending mode is applied, or `automagical` if there is none. Only this room changes. Lightwand never sends a house wide mode, so doors and other apps are not affected by someone leaving the bed.  
- `fire` is always applied at once. A new night mode and `off` are also applied at once.
- A mode chosen in the room's `selector_input` is applied at once and ends the wait.
- When everyone leaves (all presence trackers not home), the room goes to `away` at once and the wait ends.
- A bed counts as occupied when its sensor is `on` and its `constraints` (if any) are true. The `constraints` are written like the motion sensor constraints (`self` is the room).
- Bed sensor entries take `sensor`, `delay` and `constraints`, or a plain entity id. `bed_sensor` is not a valid key.

**Example**:  
```yaml
  bed_sensors: 
    - sensor: binary_sensor.bed_occupied
      delay: 5
```

---

### 📺 Media Players  

Sorted by **priority** if more than one media player is defined in a room. You can use any entity (media players, switches, sensors). Lightwand reacts at once when it goes into or out of an on state, from any state.  

- Define the **mode name** for each media player.  
- Define `light_data` in `light_modes` for the corresponding mode.  

**States**:  
- **Paused**: `paused` and `idle`.  
- **Off**: `off`, `standby`, `unavailable`, `unknown`, and an entity that does not exist in Home Assistant.  
- **On**: every other state (`on`, `playing`, `buffering` ...).  

**Keeping the media mode after the player stops**:  
- `delay` (seconds, default 0): the media mode is kept for this long after the player goes to an off state. Use it for a TV that reports `on` again shortly after it is turned off, so the lights do not go up, down and up again.  
- `paused_delay` (seconds, default 0): the media mode is kept for this long after the player goes from playing to `paused` or `idle`. Use it for an Apple TV, Chromecast or similar, so the room stays in the media mode between two episodes or in a short pause.  
- From paused to off, the `delay` starts at that moment and replaces the `paused_delay` (with `delay: 0` the media mode ends at once). A player that wakes up from off to `idle` or `paused` keeps a `delay` that is running and does not start `paused_delay`: nothing was playing.  
- Changes inside one group (`paused` and `idle`, or `off` and `unknown`) change nothing.  
- Back in an on state while the media mode is kept: it simply continues, nothing is sent.  
- While the media mode is kept the room acts as if the player is on: motion, lux, `listen_sensors`, presence and a bed exit do not end it. Mode events work as always (see below); in `automagical`, `reset` and `night*` the media mode is kept until the time runs out.  
- The time is not kept over an AppDaemon restart: a player that is paused or off at start counts as off.  

**Behavior**:  
- The "media mode" will **override** automagical lighting behavior when motion is detected, during `automagical`, `reset` or `night*` modes. A media player that turns on in `morning` sets the room to `automagical` first. In other modes (`away`, `off`, your own modes) media players do nothing.
- The first media player in the list that is on, or whose media mode is still kept, decides the mode. A light that does not define the media mode does what it does in `automagical`.
- A light whose `conditions` or lux fail in the media mode is turned off, unless its `keep_on_conditions` are met or the media mode is `state: manual` for it. It is turned on again in the media mode when they pass while the media mode lasts.
- Motion is not used while a media player is on or its media mode is kept. A media player does not end a manual lock.

> [!TIP]  
> An Apple TV goes to `idle` or `paused` between two episodes, mostly for less than 5 minutes: `paused_delay: 300` keeps the movie light. A TV that reports `on` shortly after being turned off: `delay: 30`.  

**Example**:  
```yaml
  mediaplayers:
    - mediaplayer: media_player.apple_tv
      mode: movie
      paused_delay: 300
    - mediaplayer: media_player.tv
      mode: tv
      delay: 30
```

---

## 🛠️ Advanced Configurations  

### 📌 Conditions and Constraints  

You can use **lux sensors** to control or constrain lights. Optionally, you can define `IF` statements that must be met for the light to turn on during `automagical`, `morning`, or `motion` modes, or when automations are triggered. The app inherits the **AppDaemon API** as `self.ADapi`.  

> **Example Use Case**:  
> Use this on some lights to check if someone is **not home**, without setting the room to `away` mode.  

To define custom conditions, create a `listen_sensors` list for the sensors you use in your statements. The app will update the light when any condition changes.  

**Example**:  
```yaml
  listen_sensors:
    - person.wife
  # Some light data...
  conditions:
    - "self.ADapi.get_tracker_state('person.wife') == 'home'"
  keep_on_conditions:
    - "self.ADapi.get_tracker_state('person.wife') == 'home'"
  lux_constraint: 12000
  room_lux_constraint: 100
```

> [!NOTE]  
> - The light can only turn on automatically when the `conditions` are met. By default **all** conditions must be `true`.  
> - `keep_on_conditions` keeps the light **on** when they are met, even if `lux_constraint` or `room_lux_constraint` would turn it off. By default **any** condition is enough. A light without `keep_on_conditions` simply follows the automation.  
> - `room_lux_constraint` compares against the room's own lux sensor, which also sees the room's light. If the light itself lifts the room lux above the constraint, the light turns itself off at the next check, the lux drops and the light can turn on again. Set the constraint well above what the room's own light adds, or use `keep_on_conditions` for that light.  
> - Start either list with `any` or `all` to choose how the conditions are combined:  
>   ```yaml
>   keep_on_conditions:
>     - all
>     - "self.ADapi.get_state('input_boolean.guests') == 'on'"
>     - "self.ADapi.now_is_between('18:00:00', '23:00:00')"
>   ```  
> - Conditions are checked by a safe evaluator, not by Python `eval`. You can use `and`, `or`, `not`, comparisons including `in`, `is`, arithmetic (not `**`), `float()`, `int()`, `str()`, `len()` and similar, and read-only calls on `self` and `self.ADapi` such as `get_state`, `get_tracker_state`, `now_is_between`, `sun_up`. Calling services or anything starting with `_` is blocked. A condition that fails counts as `false` and is logged once as a warning.  
> - What `self` is depends on where the expression is written:  
>   - In a light's `conditions` and `keep_on_conditions`, `self` is the **light**. Use `self.ADapi.get_state(...)`, `self.ADapi.now_is_between(...)` and so on; `self.get_state(...)` does not exist on a light and counts as `false`.  
>   - In the `constraints` of motion sensors, presence trackers and bed sensors, `self` is the **room** (an AppDaemon app), so both `self.get_state(...)` and `self.ADapi.get_state(...)` work.  

---

### 🔄 Manual Changes to Lights  

If you've configured all your lights to your liking, the automagical automation should suffice for day-to-day use. However, there are times when you may need to make **manual adjustments**, such as for special events or when the automation doesn't match your needs.  

> [!NOTE]  
> Without `take_manual_control` a change by hand stays until Lightwand sends the light its next command: motion or the end of motion, a lux or condition change, a timed entry, a new mode. Bedrooms are the exception for a light turned off by hand, see Bedrooms below.  

#### Manual control (`take_manual_control`)
With `take_manual_control` (room or light option, on by default for `roomtype: kitchen` and `livingroom`) Lightwand leaves a light alone after you change it by hand.

**You change brightness, colour or effect while the light is on:** the look is locked.
- Motion still turns the light off when it would be off without motion.
- The next motion turns it on with the look you set, not the configured `light_data`.
- Lux, conditions, timed entries, `dimrate` and the same mode sent again do nothing.
- Change it again by hand and the new look is kept.

Example: motion gives brightness 120 and you dim to 40. Motion ends: off. New motion: 40. New mode: 120 again.

**You turn the light on or off by hand:** everything is locked. A light you turned off stays off, also at the next motion. A light you turned on stays on.

**The lock ends when**
- the room gets a new mode name, or `reset`;
- the light is back at the automation's look (see below);
- you turn the light back by hand to what the automation wants. A look you set before that stays locked.

It does not end when the same mode is sent again (also a mode the light does not define), when a media player turns on or off, or with the `presence` mode. A restart clears all locks.

**Never locked**
- turning on or off by hand a light on a `state: adjust` entry: it gets its level every time you turn it on (a brightness or colour you change while it is on is locked as above);
- anything while the active state is `manual`;
- a light that goes unavailable;
- `ToggleLights`.

A change counts when it is still there after `settle_time` (default 15 seconds). Brightness counts when it is more than 10 from what Lightwand sent, after the light had followed that command.

Lightwand cannot tell a hand from another app. A wake-up light, a scene, or Adaptive Lighting running on its own locks the light too. Put a timed `state: manual` entry over that window.

Log lines (INFO):
- `Manual Override detected for <light> with new brightness <n>`
- `Manual Override detected for <light>: turned on by hand` / `turned off by hand`
- `Manual Override detected for <light>: look changed by hand [<keys>]`
- `Manual Override ended for <light>: <reason>`, where the reason is `new mode <mode>`, `reset`, `turned on by hand`, `turned off by hand` or `back at the automation's look`

#### Back at the automation's look
A look lock ends by itself when the light is back where Lightwand would have it: the brightness within 10 of what the automation would send now, and any colour or effect you had changed back as well. It does not matter how it got there: dimmed back by hand, or turned on by hand at that brightness. Lightwand logs `Manual Override ended for <light>: back at the automation's look`, sends nothing for it, and carries on from the next event.
- It is checked when a brightness change settles and when you turn the light on by hand. A colour changed back on its own ends the lock at the next brightness change.
- A brightness further away is still yours and is kept.
- No unlock when the automation would send no brightness, or would have the light off.
- A light you turned off or on by hand against the automation stays locked as before.

#### Colour and effect
A colour or effect counts as set by hand when the light has shown it for `settle_time`, it differs from the look before, and Lightwand did not send it. Reported values are compared with a tolerance, because lamps round them. An effect that Zigbee2MQTT only repeats in its payload is not a change. The next motion sends the brightness plus the colour or effect you set. A gradient on a Hue strip comes back in the order you set it.

#### Bedrooms
In a room with `roomtype: bedroom` a light that Lightwand has on and that you turn off by hand stays off: no motion, timed entry, lux or condition turns it on again. It ends with a new mode, `reset`, or when you turn it on by hand. This works without `take_manual_control`. Without the option, brightness and turning a light on by hand lock nothing in a bedroom.

> [!WARNING]  
> If you define **multiple lights** in a list, the app will **only listen to the first light** in the list. For example:  
> ```yaml
>   - lights:
>     - light.spot1
>     - light.spot2
> ```  
> The app will **only detect changes to `light.spot1`**. If you turn on `light.spot2` only, the `reset` mode will **not work**.  

> [!TIP]  
> To **reset** to the default automation, call the `reset` mode or `reset + _appName`.  

---

### 🔄 Persistent Storage  
Each lightwand app will write the current light mode on termination to a json file and read it on initialization. The same file keeps the light data stored by `remember` and when `set_once` / `remember` last sent their full `light_data`. Under `circadian` it keeps the start of the day of each light on the circadian curve. That start is only used after a restart on the same day. After a restart a curve light waits for the next event; send `reset` to set it at once. Default location for json files is `<AppDaemon config dir>/persistent/lightwand/`. You can overrule this by defining `json_path`. At start-up the stored mode wins over the presence trackers.  
The file also keeps which motion sensors and presence trackers were active, or in their `delay`, when the app stopped. After the restart their whole `delay` runs again and then the room's own mode applies, unless the sensor detects motion again. After a power cut this is not known: the lights then wait for the next event.  
The file is deliberately only written on termination (restart, reload or stop), and once after a start during motion or presence, and not on every mode change, so a Raspberry Pi with an SD card is not worn out. After a power cut or a killed container the room starts with the mode from the last clean stop. A missing, empty or broken file, or a stored mode that no longer exists, is ignored with a log message and the room starts in `automagical`.

### 🧱 Namespaces  
Define MQTT/HASS namespaces if not using defaults:  
```yaml
MQTT_namespace: mqtt
HASS_namespace: default
```

### 🔄 Delays & Network Health  
Add delays to avoid network congestion when the whole house changes mode at once:  
```yaml
  mode_turn_off_delay: 2
  mode_turn_on_delay: 2
```
- `mode_turn_off_delay` (seconds, default 0) is used for `away`, `off` and `night`. `mode_turn_on_delay` (default 0) for `automagical` and `morning`. Other modes, night variants like `nightKid`, and `fire` have no delay.
- A new mode cancels a delay that is still running.
- Motion end, presence, the end of a media mode and a change of a `listen_sensors` entity do not wait for a running delay: they apply the current mode at once.

##### Add delay to every change
You can also add a random delay `random_turn_on_delay` defined with an number, and the lights in the room, will be turned on/off randomly between zero and the given number in seconds. This applies to every change, including motion.
> [!IMPORTANT]
> Try to avoid setting this in rooms that sets the light turn on by motion. This delay is also added to turn on/off lights when motion is detected.
```yaml
  random_turn_on_delay: 2
```
---

## 📌 Notes & Tips  
- Use **MQTT Explorer** to find device topics.  
- **Group Zigbee devices** in your controller to reduce network load. A Zigbee2MQTT group, or a Z-Wave group or association, is better than several lights in one `lights` list: one command for all of them, one report back, and Zigbee2MQTT tells Lightwand what the whole group can do.  
- **Adaptive Lighting** can be used with `adaptive_switch` and `adaptive_sleep_mode`. The room turns every `adaptive_sleep_mode` switch in it on in a night mode and off in any other mode, also at start. Set it on the room, or on a light that has its own switch. In a night mode a light stays on only while Adaptive Lighting controls it (`state: adaptive`); all other lights are turned off, as in any night mode. The `custom` mode takes the light from Adaptive Lighting, so a night mode after it turns the light off. When motion ends in a night mode, the light goes back to how it was before the motion: to Adaptive Lighting, or off. After a restart in a night mode, a light with `state: adaptive` that is on is left on.  

---

## 📚 Get started
Easisest to start off with is to copy this example and update with your sensors and lights and build from that. There is a lot of list/dictionaries that needs to be correctly indented. And remember: All sections and configurations are optional, so you use only what is applicable.

## App configuration
```yaml
livingroom:
  module: lightwand
  class: Room
  # Configure path to store Json for mode and lux data. This will give you some persistency when restarted. Adds 'livingroom' + '.json' to the json_path
  json_path: /path/to/your/storage/
  # Translated mode names: use the ModeTranslation app, see Translating or Changing Modes
  roomtype: livingroom
  selector_input: input_select.livingroom_mode_light

  # Namespaces for MQTT and HASS if other than default.
  MQTT_namespace: mqtt
  HASS_namespace: hass
  # Lux sensors for lux control and constraint
  OutLux_sensor: sensor.lux_sensor
  OutLux_sensor_2: sensor.lux_sensor2
  OutLuxMQTT: zigbee2mqtt/OutdoorLux
  OutLuxMQTT_2: zigbee2mqtt/OutdoorLux2
  RoomLux_sensor: sensor.room_lux_sensor
  RoomLuxMQTT: zwave/KITCHEN_sensor/sensor_multilevel/endpoint_0/Illuminance
  # Rain comes from the ad-Weather app. If rain is detected, it will raise lux constraint by * 1.5
  # Listen to sensors to update Lights when there is a change
  listen_sensors:
    - person.wife
  # Exclude the room from custom mode or allow motion detection during night
  options:
    - exclude_from_custom
    - night_motion
    - dim_while_motion
  # Motion sensors.
  # Input delay in seconds before light turns back from motion to 'mode' light
  # motion_constraints takes an if statement that must be true for motion to activate. Inherits Appdaemon API to self
    # Example:
    # "self.now_is_between('06:50:00', '23:00:00') and self.get_tracker_state('person.yourwife') == 'home' or self.get_state('switch.espresso') == 'on' "
  motion_sensors:
    - motion_sensor: binary_sensor.motion_sensor_home_security_motion_detection
      delay: 60
      motion_constraints: "self.now_is_between('06:30:00', '21:00:00')"
  MQTT_motion_sensors:
    - motion_sensor: zigbee2mqtt/hall_motion
      delay: 60
      motion_constraints: "self.now_is_between('06:30:00', '21:00:00')"
  # Presence tracker detection. Configuration is same as motion sensors
  # Sets mode as away for room if all trackers are not equal to 'home'.
  # Sets mode to presence if defined in light_modes or automagical if not defined when returning home
  presence:
    - tracker: person.yourwife
      delay: 60
      tracker_constraints: "self.now_is_between('06:30:00', '22:00:00') "
    - tracker: person.yourself
      delay: 60
      tracker_constraints: "self.now_is_between('06:30:00', '22:00:00') "
  # Media players. Sorted by priority if more than one mediaplayer is defined in room. Can be any media player, sensor or switch
  # Define name of mode here and define light attributes in 'light_modes'
  # paused_delay: seconds the mode is kept while paused / idle. delay: seconds it is kept after the player is off
  mediaplayers:
    - mediaplayer: media_player.apple_tv
      mode: movie
      paused_delay: 300
    - mediaplayer: media_player.tv
      mode: tv
      delay: 30
    - mediaplayer: binary_sensor.yourXboxGamerTag
      mode: pc
  # Bed sensors keep the room in night until the bed is exited
  bed_sensors:
    - sensor: binary_sensor.bed_occupied
      delay: 5
  # Add delay to turn on/off lights.
  mode_turn_off_delay: 2
  mode_turn_on_delay: 2
  # Configure lights and switches as Lights. Lights that dim with toggle is configured with 'ToggleLights' insted of 'Lights'
  MQTTLights:
    # Configure as many light with different settings you wish in a room and each lights configuration can have many lights/switches
    - lights:
      - zigbee2mqtt/hue
      automations:
      - time: '06:30:00'
        light_data:
          brightness: 255
          effect: sunrise
      - time: '09:15:00'
        orLater: 'sunrise + 00:20:00'
        light_data:
          brightness: 255
          effect: colorloop
      - time: 'sunrise + 01:30:00'
        light_data:
          brightness: 120
          transition: 3
          color:
            x: 0.5075
            y: 0.4102
      - time: '22:00:00'
        light_data:
          brightness: 80
          effect: fireplace
      - time: '22:01:00'
        dimrate: 2 # Will start to dim from previous brightness (80) - 1 per x minutes. In this case every 2 minutes.
        light_data:
          brightness: 10
          effect: fireplace
      - time: '23:00:00'
        state: turn_off
      # Configure motion lights
      motionlights:
      - time: '06:30:00'
        light_data:
          brightness: 160
      - time: '08:30:00'
        orLater: 'sunrise + 00:30:00'
        light_data:
          brightness: 120
      - time: 'sunset - 00:30:00'
        orLater: '19:00:00'
        light_data:
          brightness: 140
      - time: 'sunset + 00:30:00'
        light_data:
          brightness: 110
      - time: '23:00:00'
        state: turn_off # Turn off at given time even when motion.
        fixed: True
      light_modes:
        - mode: nightKid
          light_data:
            brightness: 10
        - mode: presence
          automations:
          - time: '00:00:00'
            light_data:
              brightness: 100
          - time: '04:00:00'
            light_data:
              brightness: 110
          - time: sunrise - 00:10:00
            light_data:
              brightness: 160
          - time: sunset + 00:30:00
            light_data:
              brightness: 60
        - mode: pc
          state: turn_off
        - mode: movie
          state: turn_off
        - mode: tv
          state: lux_controlled
          offset: -50
        - mode: evening
          automations:
          - time: '00:00:00'
            light_data:
              brightness: 25
              transition: 3
          - time: '06:30:00'
            light_data:
              brightness: 90
              transition: 3
          - time: 'sunset - 00:30:00'
            light_data:
              brightness: 80
              transition: 3
          - time: 'sunset + 00:30:00'
            orLater: '20:00:00'
            dimrate: 1
            light_data:
              brightness: 40
              transition: 3
          motionlights:
            light_data:
              brightness: 120
              transition: 3
  ToggleLights:
    - lights:
      - switch.toggle_bulb
      toggle: 2 # On toggles to get desired dim
      num_dim_steps: 3 # Number of dim steps in bulb
      toggle_speed: 0.8 # Set time in seconds between each toggle
      light_modes:
        - mode: night
          toggle: 3
        - mode: gaming
          state: turn_off
      # Lux constraints will only check when a new update to light is sent, like motion/presence, media player on/off or automagical mode
      lux_constraint: 12000
      room_lux_constraint: 100
      # Conditions as if statement to be meet for light to turn on at automagical/morning/motion mode or with automations defined
      # Inherits Appdaemon Api as ADapi.
      conditions:
        - "self.ADapi.get_tracker_state('person.kid') == 'home'"
        - "self.ADapi.now_is_between('06:50:00', '23:30:00')"
```

### Key definitions for defining app
key | optional | type | default | introduced in | description
-- | -- | -- | -- | -- | --
`module` | False | string | | v1.0.0 | The module name of the app.
`class` | False | string | | v1.0.0 | The name of the Class.
`HASS_namespace` | True | string | default | v1.1.0 | HASS namespace
`MQTT_namespace` | True | string | mqtt | v1.1.0 | MQTT namespace
`options` | True | list | | v1.1.5 | Can contain exclude_from_custom to exclude the room from house-wide custom and wash, night_motion to allow motion detection during night, dim_while_motion, take_manual_control, prevent_off_to_automagical, prevent_night_to_morning and verify_if_executed. With verify_if_executed Lightwand checks a few seconds after each command (17 s plus the transition time) that the light followed, and sends the same command again if it did not (up to 3 times per command, then a WARNING is logged and the room waits for the next command)
`roomtype` | True | string | normal | v2.1.0 | `outdoor`, `bedroom`, `hallway`, `livingroom` or `kitchen`. See Room Types
`json_path` | True | string | `<config>/persistent/lightwand/` | v1.0.0 | Use Json for persistency when restarted. Adds 'livingroom' + '.json' to the json_path
`selector_input` | True | string | | | `input_select` that shows and sets the mode of the room
`selector_input_exclude_modes` | True | list | | v2.0.0 | Modes left out of the selector
`dependencies` | True | string or list | | | AppDaemon key. `mode_translation` only when you have that app, see Translating or Changing Modes
`OutLux_sensor` | True | sensor | | v1.0.0 | Sensor for Lux detection
`OutLuxMQTT` | True | MQTT sensor | | v1.0.0 | Lux detection via MQTT
`OutLux_sensor_2` | True | sensor | | v1.0.3 | Secondary Sensor for Lux detection
`OutLuxMQTT_2` | True | MQTT sensor | | v1.0.3 | Secondary Lux detection via MQTT
`RoomLuxMQTT` | True | string | | v1.0.0 | MQTT lux sensor for lux control and constraint
`RoomLux_sensor` | True | string | | v1.0.0 | HA Lux sensor for lux control and constraint
`mediaplayers` | True | list | | v1.0.0 | Media players sorted by priority if more than one mediaplayer is defined. Each entry: `mediaplayer` (entity), `mode` (the light mode to use), `delay` and `paused_delay`. See Key definitions for media players
`motion_sensors` | True | dict | | v1.0.0 | HA Motion sensors
`MQTT_motion_sensors` | True | dict | | v1.0.0 | MQTT motion sensors
`presence` | True | dict | | v1.0.0 | HA Presence detection
`Lights` | True | list | | v1.0.0 | HA lights
`MQTTLights` | True | list | | v1.1.0 | MQTT lights
`ToggleLights` | True | list | | v1.0.0 | Use ToggleLights instead of Lights for bulbs/lights that dim with toggle
`IKEALights` | True | list | | v2.4.0 | HA lights that get brightness and colour as separate commands (IKEA Trådfri)
`IKEAMQTTLights` | True | list | | v2.4.0 | MQTT lights that get brightness and colour as separate commands (IKEA Trådfri)
`listen_sensors` | True | list | | v1.1.0 | List of sensors to listen to state change for updating light
`mode_turn_off_delay` | True | int | 0 | v1.3.1 | Seconds of delay for `away`, `off` and `night`
`mode_turn_on_delay` | True | int | 0 | v1.3.1 | Seconds of delay for `automagical` and `morning`
`random_turn_on_delay` | True | int | 0 | v1.3.2 | Random delay from 0 to this many seconds on every change, also motion
`night_lock_start` | True | time | 10:00:00 | v2.4.0 | Bedroom only. Start of the period where `automagical`/`reset` cannot take the room out of night
`night_lock_end` | True | time | 05:00:00 | v2.4.0 | Bedroom only. End of that period
`adaptive_switch` | True | string | | v1.3.3 | HA switch to turn on/off Adaptive Lighting
`adaptive_sleep_mode` | True | string | | v1.3.4 | HA switch for Adaptive Lightings sleep mode. On while the room is in a night mode, off in any other mode
`circadian` | True | dict | | v2.6.0 | Circadian curve settings of the room. Lights without `automations` and `motionlights` follow it. See Circadian lighting
### Key definitions to add to motion and presence sensors
key | optional | type | default | introduced in | description
-- | -- | -- | -- | -- | --
`motion_sensor` | True | sensor | | v1.0.0 | Motion sensor. `sensor` also works. In `presence` the key is `tracker` (or `sensor`)
`delay` | True | int | 0 | v1.0.0 | Input delay in seconds before light turns back from motion to current mode. Bed sensors use the same key and default. Presence trackers use the same key with default 600: how long the `presence` mode is held after the tracker comes home
`motion_constraints` | True | string | | v1.0.0 | if statement that must be true for motion to activate. Inherits Appdaemon API to self. `constraints` also works. In `presence` the key is `tracker_constraints` (or `constraints`)
`bed_sensors` | True | list | | v1.1.6 | Room key. Each entry is a sensor id or a dict with `sensor`, `delay` and `constraints`. The room waits until the bed is exited to leave night
### Key definitions for media players
key | optional | type | default | introduced in | description
-- | -- | -- | -- | -- | --
`mediaplayer` | False | entity | | v1.0.0 | Media player, switch or sensor. Paused: `paused`, `idle`. Off: `off`, `standby`, `unavailable`, `unknown` or a missing entity. Every other state is on
`mode` | False | string | | v1.0.0 | Light mode used while the player is on
`delay` | True | int | 0 | v1.0.0 | Seconds the media mode is kept after the player goes to an off state (counted from that moment). Stops lights going up and down when a TV reports `on` again just after it was turned off. Since v2.6.0 it holds on every path (motion, lux, presence)
`paused_delay` | True | int | 0 | v2.6.0 | Seconds the media mode is kept after the player goes from on to `paused` or `idle`. From paused to off the `delay` takes over from that moment
### Key definitions to add to Lights
key | optional | type | default | introduced in | description
-- | -- | -- | -- | -- | --
`lights` | False | list | | v1.0.0 | list of lights. Only the first one is watched for changes by hand. For several Zigbee or Z-Wave lights a group is better (see Notes & Tips)
`automations` | True | list | | v1.0.0 | Configure default light behaviour for 'automagical' mode with automations
`motionlights` | True | list or dict | | v1.0.0 | Configure default light behaviour for motion detected. A list of timed entries, or one entry as a dict
`light_modes` | True | list | | v1.0.0 | Name of mode. Define light modes to change light accordingly
`options` | True | list or dict | room's | v1.1.5 | night_motion, dim_while_motion, take_manual_control, verify_if_executed for this light. As a dict (`take_manual_control: false`) it turns a room option off for this light
`adaptive_switch` / `adaptive_sleep_mode` | True | string | room's | v1.3.3 | Adaptive Lighting switches for this light. The room switches `adaptive_sleep_mode` with its night modes
`enable_light_control` | True | string | | | Entity that must have `light_control_state` at start for the light to be controlled
`light_control_state` | True | string | on | | The state `enable_light_control` must have
`lux_constraint` | True | int | | v1.0.0 | Outdoor lux constraint
`room_lux_constraint` | True | int | | v1.0.0 | Room lux constraint. The room's own light is seen by the room lux sensor, see the note under the conditions example
`conditions` | True | list | | v1.0.0 | Conditions as if statement. Inherits Appdaemon Api as ADapi. First item can be `any` or `all` (default `all`)
`keep_on_conditions` | True | list | | v2.4.0 | Keeps the light on when met, even if the lux constraint would turn it off. First item can be `any` or `all` (default `any`)
`settle_time` | True | int | 15 | v2.4.0 | Seconds the on/off state and brightness reported by the light must be stable before Lightwand trusts it. Some dimmers keep changing their value after a new command. Only affects confirmation and manual change detection, never whether a command is sent. `remember` also waits this long before it stores a change
`circadian` | True | dict or false | | v2.6.0 | Circadian curve settings of this light, over the room's. `false`: the light never follows the room's curve by itself
`toggle` | True | int | 3 | | ToggleLights only. Number of toggles for the default brightness
`num_dim_steps` | True | int | 3 | | ToggleLights only. Number of dim steps of the bulb
`toggle_speed` | True | float | 1 | v1.1.4 | Set time in seconds between each toggle. Supports sub second with 0.x
`prewait_toggle` | True | float | 0 | | ToggleLights only. Seconds to wait before the first toggle
---

## 📦 Contributing  
- **Report issues** on [GitHub](https://github.com/Pythm/ad-Lightwand)  
- **Suggest features** via pull requests on the dev branch

---

## 📝 License  
MIT License. See [LICENSE](LICENSE) file for details.  

---  
**Lightwand by [Pythm](https://github.com/Pythm)**  
*Automate your lights with precision and flexibility.*