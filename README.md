# Climate Commander 🌡️
**A climate control app for [Home Assistant](https://www.home-assistant.io/) built with [AppDaemon](https://appdaemon.readthedocs.io/en/latest/).**  
One app controls one climate entity: a heater (floor heating, panel heater) or an HVAC unit (heat pump, air conditioner). It sets the temperature from an indoor sensor or from a table of outdoor temperatures, switches HVAC between heat, cool and fan_only, closes and opens screening covers from lux, rain, wind and cloud cover, and follows vacation, open windows, time periods and the save / spend / reduce states from [ElectricalManagement](https://github.com/Pythm/ad-ElectricalManagement). Outdoor values come from the [ad-Weather](https://github.com/Pythm/ad-Weather) app.

> 🤖 **Set up with an AI assistant:** the [LLM guide](https://github.com/Pythm/Pythm_AppdaemonApps/blob/master/LLM_GUIDE.md) helps an AI assistant find your own entity ids in Home Assistant and write the configuration. Notes for the assistant about this app: [LLM.md](LLM.md).

> ☕ **Free to use, not free to make.** If this app is useful to you, a small [donation](https://github.com/sponsors/Pythm) helps cover the costs and keeps me maintaining and developing it.

![AI‑Generated Screenshot](_5b05cb75-1f9c-4fed-9aa6-0e4f9d73c8ac.jpg)

## Contents

- [Breaking Changes](#-breaking-changes)
- [Features](#-features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Quick start](#quick-start)
- [One app per device](#one-app-per-device)
- [How the setpoint is found](#how-the-setpoint-is-found)
- [Manual mode (changes by hand)](#manual-mode-changes-by-hand)
- [Adaptive controller (optional)](#adaptive-controller-optional)
- [HVAC modes, fan and preset](#hvac-modes-fan-and-preset)
- [Screens and covers](#screens-and-covers)
- [Weather integration](#weather-integration)
- [ElectricalManagement](#electricalmanagement)
- [Configuration reference](#configuration-reference)
- [Full example configurations](#full-example-configurations)
- [Validation](#validation)
- [Notifications](#notifications)
- [Troubleshooting](#troubleshooting)
- [Notes on deliberate behaviour](#notes-on-deliberate-behaviour)
- [License](#-license)
- [Contributing](#-contributing)

---
## 🚨 Breaking Changes

### 1.6.0
- **Data is stored without `json_path` too, so classic indoor mode now learns by default.** Without the key the app writes `<app name>.json` to `persistent/Climate/` in AppDaemon's config folder and creates that folder. **What changes if you never set `json_path`:** a classic indoor-mode device starts to learn setpoints, and uses a learned setpoint once it has 10 samples for the present outdoor temperature and lux (see [Indoor mode](#indoor-mode-keep-a-fixed-indoor-temperature)); a heat pump remembers its fan mode over a restart; `controller: adaptive` / `shadow` keeps what it learned. Table mode sends the same setpoints as before. A `json_path` you have set works as before.
- **Manual mode: a change by hand is kept (new, always on, no setting to turn it off).** When the setpoint or the HVAC mode (`heat`, `cool`, `fan_only`) is changed by hand, in the Home Assistant UI, in the maker's app or on the unit, ClimateCommander no longer changes it back. It keeps the change until 04:00 the next morning, or, when `daytime_savings` apply at 04:00, until they end (05:00 with a night period 23:30-05:00), and ends it earlier when a window opens, vacation starts, the house mode becomes `away` or the climate is turned off. Before, classic overwrote the change at its next run, and `controller: adaptive` started from it and steered the room back to the target within the hour. **Anything else that changes the setpoint also starts manual mode**: an automation, a script, a scene or the thermostat's own schedule. Remove those, or they stop ClimateCommander until the next morning. Optional: `manual_control` (an `input_boolean` you create) shows manual mode in Home Assistant and ends it. See [Manual mode](#manual-mode-changes-by-hand).
- **`vacation_keep_off` (or `options: [vacation_keep_off]`) works in every mode** (before: table-mode heaters only; an indoor-mode heater or a heat pump ignored it and held `vacation_temp`). A config that has it on an indoor-mode device or a heat pump turns that climate off on the next vacation (a heat pump: no heat and no cooling) and on again at the end. There is no frost protection while it is off. With the key in table mode the screens now work on vacation (before, they were skipped for the whole vacation). See [Vacation with the climate off](#vacation-with-the-climate-off).
- **Classic HVAC, `fan_only` to heat at target - 0.3** (0.54 F; was: at the target), the same line as `controller: adaptive`. A room that cools after an overshoot now drifts 0.3 below the target before heating starts again.
- **Classic HVAC, setpoint after `fan_only` without a valid learned setpoint** (fewer than 10 samples, or none for the present outdoor temperature and lux): the last setpoint held in heat, after an app restart the climate's present setpoint, without the minus 1 (before: the learned setpoint minus 1 also when it was not valid). With a valid learned setpoint nothing changed. See [HVAC modes, fan and preset](#hvac-modes-fan-and-preset).
- Classic learning waits for the first outdoor temperature; before, a setpoint could be stored under the startup default 10. A WARNING is logged when no outdoor temperature has arrived 30 minutes after startup.
- After moving to one app per device, a device's learned data is removed from the old list app's JSON file once it is in the new app's file, and an old file left empty is deleted. See [One app per device](#one-app-per-device).
- A WARNING at startup when an indoor sensor reports in another unit (C / F) than the app uses.
- **"Window open" notification later**: it now needs the window open for 15 minutes and the room to have fallen 0.5 (0.9 F) since the opening, besides the room below target - 0.3 (before: 2 minutes and below the line only, so a room already below the line got the message at once). See [Notifications](#notifications).
- **Notifications wait until you are home (with `notify_mobiles` 0.4.0 or newer).** The window messages are kept for up to 24 hours for a receiver who is away (before: who was away never got them). "Room sensor silent" waits too, and comes in the daytime. With an older `notify_mobiles`, or without `notify_app`, nothing waits. The window messages are now also removed from the phone when they no longer apply. **Your own notification app** now also gets `data`, `deliver`, `wait_until_home` and `max_wait_hours`: its `send_notification` must accept them (`**kwargs`). See [Notifications](#notifications).
- **"Room sensor silent" notification (new):** one message when `indoor_sensor_temp` has not reported for 6 hours, cleared from the phone when it reports again, and an INFO line when the app changes to the backup sensor and back. See [Notifications](#notifications).
- A rain or lux value from the Weather app that is not a number keeps the previous value (before: an error in every weather event).
- **Only a real close starts the hour after a window close.** A window sensor that comes back from `unavailable`, and a sensor that is closed (or unavailable) when the app starts, no longer count as a window that was just closed. Before, every Home Assistant restart started that hour (AppDaemon starts the app again when Home Assistant reconnects): classic did not raise the setpoint while the room fell, and adaptive held its integral and learning. A window that is open at startup is handled as before. Side effect: a window closed shortly before an app restart gets no hour after it.
- **Classic indoor-mode heater after an open window:** the first run after all windows are closed sends the setpoint the heater held before the window. Before, it started from the open-window setpoint and could take hours to climb back. See [Indoor mode](#indoor-mode-keep-a-fixed-indoor-temperature).
- **`controller: adaptive`, HVAC back to heat from `fan_only` or `cool`:** once the average setpoint of normal heating hours is known (after 3 hours of normal heating), the start setpoint is not below that average minus 0.5 (0.9 F). Before, it was the calculated setpoint minus 0.5, which after an overshoot can be near the lowest setpoint, so the unit stood idle in heat. See [Never cold in fan_only](#never-cold-in-fan_only).
- **`controller: adaptive` / `shadow`: the sun term rises only when the window temperature sensor itself shows a higher reading.** A room that drops under a window sensor that has not risen no longer creates or raises it. Before, a room sensor that fell in one report (for example a sensor in the air flow of a heat pump) under a window sensor that had not reported for hours could read as sun: the integral froze (`frozen: sun`) and the setpoint went down with the room below the target. The diagnostic attribute `sun_gate` shows `window` when a rise was refused for this reason.
- **Screens with a `target_table` (`controller: adaptive`):** the room is compared with the table target, not with `target_indoor_temp`.
- **A screen that waits for lux closes as soon as the lux in use is high enough**, also when it comes from your own lux sensor. Before, it waited for a `WEATHER_CHANGE` event that carried lux, or for the next run.
- **The deprecated `anemometer` sensor opens screens at once** when it reports wind above `anemometer_speed`.
- **A cover that was unavailable when the app started** is controlled from its first reported `current_position`. Before, it could not be closed until dusk.
- **The window sensor (sun) lowers the setpoint only with the room close to, at or above its target, and not while the room falls** (every controller with a room sensor: adaptive, classic indoor mode, table mode). The sun on the window helps a cold room up, so it no longer turns the climate down while the room is below the target: none of it with the room 0.3 (0.54 F) below the target, all of it at the target, in between in proportion; while the room falls (its trend over at least 30 minutes below 0) not more than at the run before; with an unknown trend nothing more below the target. Without a room sensor nothing changed. With `controller: adaptive` the sun term may still hold an increase back below the target (sun anticipation, the return to heat from `fan_only` between target - 0.3 and the target); at target - 0.3 heat is still forced. The diagnostic attributes `solar_used` and `sun_room` show how much of the sun term lowered the setpoint. See [The sun and the room](#the-sun-and-the-room).
- `controller: adaptive` / `shadow`: a window that warmed while the sun term was held (sun down, room falling) counts at the next new window reading or 12-minute sample, also when a room report run came first (before, that run could swallow it).
- **Classic table mode without a room value** (no `indoor_sensor_temp`, or it and its backup unavailable): the "room above target" correction is left out; the climate's own `current_temperature` no longer lowers the setpoint. On a thermostat whose own sensor is the floor, the setpoint no longer flips between the table value and a lower one as the floor moves around the target (dozens of needless setpoint changes a day), and positive table offsets now apply in full in cold weather (before, about half of them could be cancelled by the floor temperature), so you may want to review your offsets. With a room sensor nothing changed. See [Table mode](#table-mode-follow-the-outdoor-temperature).
- **Classic table mode, a room sensor that stopped reporting** (no usable backup): its last value is used until it is 4 hours old (or `room_sensor_stale_minutes`, if that is longer), then the run has no room value (before: for ever). Indoor mode is unchanged.
- **Classic indoor-mode heater whose climate is `off`**: left alone, as in table mode. Before, a setpoint was sent at every run, it climbed while the room cooled (up to the target + 8), and that value could be learned. A cold start still ends when the heater is turned off. Learned setpoints from such a time stay in the JSON file: remove the too-high entries in `"data"` by hand if you see them (see [Heat pump cycling](#heat-pump-cycling)).
- **Classic indoor mode, power states**: the run that a change of the power state starts only puts the offset on or takes it off. The room adjustment of the step rules comes in the other runs. Before, every change of state added the whole room difference again, so a state that switched every few minutes pushed the setpoint to its limit. Exception: on a heat pump a change into or out of `spend` is a full run (spend is a target shift there, and rare).
- **Heat pumps (HVAC, indoor and table mode), `spend` acts as `daytime_increasing`**, classic and adaptive: the room is held 0.3 (0.54 F) warmer (in table mode the table setpoint is 0.3 higher) and the `fan_only` line rises with it, instead of the setpoint + `spend_temp_offset`. Cooling: 0.3 cooler. Spend together with an increase is one shift; `daytime_savings` win over spend as over an increase. When spend ends (or expires), the hold after an increase follows: no heat -> `fan_only` for `increase_hold_hours`, the setpoint comes down by the normal rules (table mode: to the table value). Before, classic sent the unit to `fan_only` at target + 0.6 during spend, in the cheap hours. `spend_temp_offset` is now for heaters only. See [ElectricalManagement](#electricalmanagement).
- **Classic, the period shifts are converted for Fahrenheit**: `daytime_increasing` and heat-pump `spend` 0.3 C = 0.54 F, `daytime_savings` 0.5 C = 0.9 F (before: 0.3 and 0.5 F), as `controller: adaptive` did already. Nothing changes in C.
- **Classic HVAC, heat -> `fan_only` "while the room still rises"**: the rise must also hold without the newest report, as with `controller: adaptive`. One report that jumps (a sensor in the air flow) no longer switches the unit. The rise now needs 4 reports in the last hour (a sensor that reports at least every 20 minutes).
- **Classic HVAC, `fan_only` -> heat follows the period**: at target + 0.3 - 0.3 during `daytime_increasing` or spend, at target - 0.5 - 0.3 during `daytime_savings` (F: 0.54 / 0.9 / 0.54) (before: target - 0.3 always, so an increase let the room fall 0.6 below what it asked for).
- **Classic HVAC, a mode command is not sent again within 60 seconds.** A unit that shows its new mode late got the same command every 5 seconds (20 seconds on vacation) until it did.
- **`controller: adaptive`, heat: back up in one change after the quick steps down.** When the setpoint was stepped down because the room was above the target, it now goes back up in one change once the filtered room is at the target again: halfway between the low setpoint and the setpoint before the first step minus 0.5 (0.9 F) (minus any drop of the target since), rounded down to 0.5, and only when that is above the calculated setpoint. Before, it stayed low until the room was 0.3 below the target and then climbed 0.5 per change. Seen live: a night-savings start stepped a heat pump down to 19.5, the compressor stood still for 3 hours and the morning started 1.0 below the target. See [The band](#the-band-and-the-quick-step-down).
- **`controller: adaptive`, sun anticipation only for a sun worth a setpoint step**: an expected extra sun term below 0.25 (0.45 F) no longer holds an increase back. Before, a few hundredths of a degree on a cloudy morning held the integral (`frozen`: `sun ahead`) with the room below the band for up to 2 hours.
- **A cover that has not reported a position yet** (unavailable at startup) gets the open command when the screen should open, but its position stays unknown, so its first reported position is still taken. Before, it was marked open after that command, and if it had not moved it could not be closed or opened again until a restart. Such a cover gets the open again at each weather change that asks for one.
- **Table mode (classic heater, HVAC, adaptive heater): a new setpoint only when the calculated value is more than 0.35 (0.63 F) away from the climate's setpoint.** A noisy room sensor near the target no longer flips the setpoint at a rounding boundary. A change of vacation, power state, `daytime_savings`, table entry, heater target, rain or wind, and the first run after an open window or `reduce`, still send at once. See [Table mode](#table-mode-follow-the-outdoor-temperature).

### 1.5.0
**Every controller:** the "Window open" notification now comes when a window is open and the room is more than 0.3 below the target, see [Notifications](#notifications). Before, it needed both the room and the outdoor temperature below `getting_cold` (default 18), which a heated room hardly ever reached, so it was in practice never sent.

**Otherwise only `controller: adaptive` changes (and what `shadow` proposes).** Classic controls as before. Live behaviour of adaptive devices:
- Increases in heat are slower: at most +0.5 per change, the next one 12 minutes later. One change of +1.0 is allowed when a `daytime_savings` / `daytime_increasing` period starts or ends.
- Decreases, open windows, vacation, power states, mode switches and the cold start still move at once.
- The integral no longer grows while the room rises (judged over at least 30 minutes of sensor reports). It no longer winds up while the heat is still on its way to a slow wall sensor.
- HVAC: "the room still rises" (heat to `fan_only`) is judged over the reports of the last 30 minutes, with and without the newest one. One report that jumps no longer switches the unit.
- New learning: the setpoint that holds the room and a recovery push, by outdoor temperature and weather; the sun by its position. Until it has learned, the controller works as before plus the rules above. See [Learned hold, recovery and sun](#learned-hold-recovery-and-sun).
- The room is steered into a band, target - 0.3 to the target (0.54 F), instead of onto the target: the integral does not grow inside the band, and above the target the setpoint comes down one step per room report at once. Rooms settle a little lower than before (about 0.1 in simulations), see [The band](#the-band-and-the-quick-step-down).
- HVAC: with the windows closed and no vacation, a unit in `fan_only` (or `cool`) goes back to heat as soon as the room is 0.3 below the target, after 10 minutes in the mode. The sun term, the 30-minute mode minimum, the hold after a power state and wind no longer keep it there. A watchdog forces heat after 30 minutes below that line and logs a WARNING. See [Never cold in fan_only](#never-cold-in-fan_only).
- The sun term only rises with the sun above the horizon, and not while the room falls fast. Before, a window sensor that stayed cold over a cooling room counted as sun and could keep a unit in `fan_only` all evening.
- HVAC: when `daytime_savings` start with the unit in heat, it does not switch to `fan_only` for `increase_hold_hours` (default 2), also with no increase before. The setpoint comes down; the room falls slowly instead of dropping below the target in `fan_only`. See [After an increase](#after-an-increase-increase_hold_hours).
- The first mornings, before a hold setpoint is learned: the end of `daytime_savings` starts at the average setpoint of normal heating hours + 0.5 in one change, see [First mornings](#first-mornings-the-average-setpoint).
- A mode command the unit did not take is sent again at the next run (before: 30 minutes later).
- The weather condition and forecast come from ad-Weather 0.3.0. Older versions work without them.
- New optional keys: `recovery_hours`, `room_smoothing_minutes`, `sun_anticipation`, `sun_entity`.
- The JSON entry keeps version 1: everything learned before is kept, the new parts are added.

### 1.4.0
**Your configuration keeps working without changes, but some defaults behave differently.** The ones you notice most, and how to get the old behaviour back:
- Indoor mode runs every 30 minutes instead of 12: `interval_minutes: 12`.
- `daytime_increasing` holds the room 0.3 warmer instead of 0.5 (not configurable).
- The hold after a `daytime_increasing` period lasts 2 hours instead of 1 (counted from when the increase stops applying, also when `daytime_savings` start and replace it, only after a period that applied, and none for an HVAC in `fan_only` at that moment): `increase_hold_hours: 1`.
- An HVAC in heat lowers its setpoint before it switches to `fan_only`: `options: [has_fireplace]` switches at once at target + 0.6, as before.

Everything that is new or different:

- **One app per climate entity** is the recommended setup: top-level `climate:` and `type: heater` or `type: hvac`, see [One app per device](#one-app-per-device). The old style with `HVAC:` / `Heaters:` lists in one app still works but logs a deprecation WARNING.
- **Heaters with an outdoor-temperature table** (`temperatures`, `target_heater_temp`, `save_temp`, ...). This is the heater logic from [ElectricalManagement](https://github.com/Pythm/ad-ElectricalManagement). See [How the setpoint is found](#how-the-setpoint-is-found).
  - Table mode: with no save or vacation temperature configured, the climate's own `min_temp` is used (before: a fixed 10). The window and indoor corrections together lower the setpoint by at most 3 degrees.
- **Bug fixes in the same release** (they apply to every setup):
  - The JSON file is written through a temporary file and replaced, so a crash during the write can no longer destroy the learned data.
  - HVAC in table mode now follows `reduce` from ElectricalManagement (the lowest of the save and vacation temperature), as table heaters do. Before, `reduce` was ignored.
  - Table mode: an offline `window_sensor_temp` no longer lowers the setpoint (it counts as exactly at the threshold). Before, it was compared against the heater target instead of the indoor target.
  - A stale indoor sensor with an unavailable backup sensor now uses the stale value (as documented). Before, no value was used and the run was skipped.
  - The setpoint set when an HVAC returns from `fan_only` to heat is rounded to 0.5 like every other command (before, a value such as 21.3 was sent and sent again).
  - A missing or unavailable climate entity is logged once (WARNING for missing, INFO for unavailable), not silently.
  - An HVAC in table mode without `vacation_temp` no longer fails on vacation (falls back to 10).
  - With `controller: adaptive` the [room trigger](#room-trigger) closes screens again after a vacation. Before, it stayed off from the end of the first vacation until a restart.
  - At startup the lux from the Weather app's last values is used at once. Before, it was 0 until the next `WEATHER_CHANGE` event: screens saw lux 0, and the adaptive controller used the clock (day / night) instead of lux.
- **Save / spend / reduce from ElectricalManagement** (optional, ElectricalManagement 1.0.5 or later), see [ElectricalManagement](#electricalmanagement).
- **The app now has three more files**, `cc_devices.py`, `cc_config.py` and `cc_control.py`, next to `climateCommander.py` and `weather_data.py`. Copy the whole app folder when you update (`git pull` does).
- **New, optional: `controller: shadow` / `controller: adaptive`**, a different way to find the setpoint, per device. The default `classic` is the controller described in this README. See [Adaptive controller](#adaptive-controller-optional).
- **The configuration is validated with pydantic** (`cc_config.py`). A value of the wrong type (for example `window_offset: abc`, or a table entry without `out`) now logs an ERROR naming the key: an invalid device is skipped, an invalid app-level key stops that app. Before, such a value was silently used or crashed later (`vacation_temp: abc` used to fall back to 10). A single entity where a list is expected (for example `windowsensors: binary_sensor.x`) is accepted as a one-item list. See [Validation](#validation).
- **Screens react to the room sensor** between runs, see [Room trigger](#room-trigger). Nothing to configure. In short: screens close within seconds of the room getting warm (and bright) instead of up to one interval later, and on borderline days with a sensor in the airflow they may close more often than before.
- **Table mode heaters now close screens** (they never did): the same rule as an indoor mode heater, with `indoor_sensor_temp` and `target_indoor_temp`.
- **Indoor mode heaters, open window:** the setpoint is the lowest of `vacation_temp` and `save_temp` (when `save_temp` is set). Before it was always `vacation_temp`, so a heater with a `vacation_temp` above its `save_temp` heated more for an open window than for a save period. Nothing changes without `save_temp`. Table mode did this already; HVAC goes to `fan_only`.
- **Heaters stop waiting for lux** when the room is not warm. Before, after one attempt that failed on lux, any later bright `WEATHER_CHANGE` could close a heater's screens with no check of the room, until a restart. With `controller: adaptive` a heater on vacation uses the vacation rule (room above the target).
- **New key `cloud_cover`** (default `90`): screens close only while the cloud cover from the Weather app is below this percentage. Before, the limit was fixed at 90, so the default keeps the old behaviour. See [Screens and covers](#screens-and-covers).
- Behaviour changes in the indoor-target mode (HVAC, and heaters without a table):
  - The learned setpoints are no longer updated on vacation, with open windows, during `daytime_savings` / `daytime_increasing` or while ElectricalManagement sends `save`, `spend` or `reduce`. Before, vacation temperatures were learned and pulled the setpoint down after a vacation.
  - A room that stays 0.3 degrees or more away from the target is now corrected when the setpoint has not changed for 30 minutes. Before, nothing happened while the temperature did not move.
  - `backup_indoor_sensor_temp` is used only when the indoor sensor is unavailable or has not **reported** for an hour (`last_reported`). Before, a steady temperature for an hour (no change) counted as a dead sensor.
  - The "reaches the target within 6 runs" hold is replaced by a trend over the sensor's reports of the last hour: the setpoint is kept while the room moves towards the target and reaches it within `trend_hold_hours` (default 2). Before, the change since the last run (12 minutes, often 0 or one 0.1 step) was used.
  - A learned setpoint is approached by at most 0.5 per run (or the normal adjustment, if larger). Before, the setpoint jumped to it (for example from 21.0 to 25.0 in one run).
  - HVAC: nothing is learned within 2 hours of a mode change or while the unit reports an `hvac_action` other than `heating` / `idle`, so heat / `fan_only` cycling no longer teaches too high setpoints.
  - HVAC: the setpoint in heat is never set below `target_indoor_temp - max_setpoint_drop` (default 3 C / 5.4 F). Back from `fan_only`, the setpoint starts from the last one held in heat, at most the learned setpoint minus 1 (before: always the learned setpoint minus 1). See [Heat pump cycling](#heat-pump-cycling).
  - When a vacation ends with the room at least `cold_start_deficit` (default 2 C / 3.6 F) below the target, the heating starts with a higher setpoint and comes down once the room is within 1 degree of the target, see [Cold start after vacation](#cold-start-after-vacation). Before, the setpoint went from the vacation temperature to the setpoint plus the whole difference and then on up and down by the normal rules.
- **Upgrading, indoor mode (classic):** a vacation end heats with a higher start setpoint (cold start). Nothing to configure; `cold_start_deficit` changes when the cold start is used.
- **Upgrading, indoor mode (classic and adaptive):** the limit of 0.5 per run (classic) and 0.5 per change (adaptive) is gone again. The setpoint goes to the computed value at once, so the start or end of `daytime_savings` / `daytime_increasing` or a new target moves it in one run. Example: target 22.6, room 21.75, setpoint 21.5, adaptive controller calculates 24.0: 24.0 is sent, not 22.0. The adaptive controller still sends at most one change per 12 minutes. The only limit left is towards a learned setpoint (classic): at most 0.5 per run, see [the step rules](#indoor-mode-keep-a-fixed-indoor-temperature). Nothing to configure. (Adaptive, from 1.5.0: an increase is limited again, to +0.5 per change, see 1.5.0.)
- **Upgrading, HVAC in heat (indoor mode):** without `has_fireplace` an HVAC now lowers its setpoint before it switches to `fan_only` (it switches at once only when the setpoint is at its lowest or the room still rises; a sensor that reports less often than about every 25 minutes does not show the rise, see [Sensors that report rarely](#sensors-that-report-rarely)). A room with a fireplace, or another heat source that makes the room overshoot fast, sets `options: [has_fireplace]` to keep the old behaviour (`fan_only` at once at target + 0.6).
- **Upgrading, `controller: adaptive` in indoor mode:** the device now runs when the room sensor reports, not only every 30 minutes, see [When a device runs](#when-a-device-runs). Nothing to configure. The interval is now the longest time without a run. Expect more runs and about the same number of setpoint changes.
- **Upgrading, `controller: adaptive` / `shadow`:** what the controller learns (the window level without sun, the offset of the climate's own sensor, the offset of the backup sensor) goes by time, also with the default interval of 30 minutes: it learns as fast as it did at 12 minutes (before, about 2.5 times slower at 30 minutes, and only one learning sample per interval even when the sensor reports started runs in between). Nothing changes with `interval_minutes: 12`. Below 12 minutes the backup offset now follows as fast as at 12 (before, faster). The sample counts in the JSON file may have decimals. Nothing to configure, see [What it learns](#what-it-does).
- **Upgrading, every controller:** a device also runs 5 seconds after every start and stop of a `daytime_savings` / `daytime_increasing` period, and when a person in a period's `presence` list comes home or leaves. Classic keeps its fixed interval and does not run on sensor reports.
- **`daytime_increasing` is +0.3 (was +0.5)**, hard-coded, in classic and adaptive (and -0.3 when cooling). The 0.5 held the room too warm after the period. `daytime_savings` stays 0.5. When a `daytime_savings` period is active at the same time as a `daytime_increasing` one, the savings replace the increase (the target goes from +0.3 straight to -0.5; before, the two were added). Nothing to configure; a room with an increase now ends about 0.2 C lower than before.
- **Hold after an increase fixed and configurable**: the hold after a `daytime_increasing` period in which HVAC does not go from heat to `fan_only` was one hour and was lost at midnight (a period ending before midnight, asked after it, counted as ended the evening before). It now works across midnight, and `increase_hold_hours` (default 2 hours, 0 to 12) sets its length: more for a well insulated house, fewer for a leaky one. A period that ends shortly before a `daytime_savings` period starts is the case it is for. With `controller: adaptive` the hold ends early on a large sun term or a room 1 C above the `fan_only` line, see [After an increase](#after-an-increase-increase_hold_hours). The hold now counts from the moment the increase stops applying: its `stop`, or earlier when its `mode` or `presence` ends it (a period with `stop: '23:00:00'` and the house going to `night` at 21:40 holds from 21:40 to 23:40), or when a `daytime_savings` period starts and replaces it (an increase 22:00-01:00 with savings from 00:00 holds from 00:00 to 02:00; the savings setpoint is sent at 00:00, only the switch to `fan_only` waits for the hold). It follows only a period that applied, and an HVAC in `fan_only` at that moment gets no hold. Before, every `stop` started a hold, also on a day the period never applied, and a period ending with its mode had none. Upgrading: the default hold is now 2 hours instead of 1; set `increase_hold_hours: 1` for the old length.
- **New, optional: `mode` in `daytime_savings` / `daytime_increasing` entries and the key `mode_app`**, start the savings from the house mode (`night`, `away`) of Lightwand / ModeManagement, see [House modes in periods](#house-modes-in-periods-mode). Without a `mode` key nothing changes and nothing is listened to. New file `cc_modes.py` in the app folder.
- **New, optional keys** `interval_minutes` (time between runs, default 30 / 15 minutes; it was 12 minutes for indoor mode before this version, `interval_minutes: 12` gives that back), `min_run_gap_minutes` (default 5), `room_sensor_stale_minutes`, `backup_sensor_stale_minutes`, `window_sensor_stale_minutes`, `window_trigger_delta`, `trend_hold_hours` (default 2), `max_setpoint_drop` (HVAC, default 3 C / 5.4 F), `cold_start_deficit` (default 2 C / 3.6 F), `increase_hold_hours` (default 2), `mode_app` and the option `has_fireplace`, see [Device keys](#device-keys).
- Window notifications are sent once per event: "Window open" (getting cold) once after windows are opened, "Window closed" (getting hot, `getting_hot_offset` above target) once after they are closed. Before, "Window open" was sent once per app start and "Window closed" never. HVAC now uses the same rule as heaters: "Window open" also needs the outdoor temperature to be below `getting_cold`.
- Outdoor values are kept per app, not shared between all ClimateCommander apps (they used to overwrite each other). At startup the last values sent by the Weather app are used.
- The periodic runs of the devices (every 30 minutes, 15 minutes in table mode, or `interval_minutes`) are spread over the interval, so many devices do not call Home Assistant in the same second.
- `outside_temperature`, `rain_sensor` and `anemometer` (deprecated) are read in `HASS_namespace`.

#### Upgrading from 1.3 to one app per device (optional)
Before:
```yaml
climate_control:
  module: climateCommander
  class: Climate
  json_path: /conf/persistent/Climate/
  vacation: input_boolean.vacation
  HVAC:
    - climate: climate.living_room
      indoor_sensor_temp: sensor.living_room_temperature
      target_indoor_temp: 22.8
```
After:
```yaml
climate_living_room:
  module: climateCommander
  class: Climate
  climate: climate.living_room
  type: hvac
  json_path: /conf/persistent/Climate/
  vacation: input_boolean.vacation
  indoor_sensor_temp: sensor.living_room_temperature
  target_indoor_temp: 22.8
```
- App-level keys (`vacation`, `vacation_temp`, `notify_app`, `notify_receiver`, `json_path`, `cloud_cover`, ...) go into each app. YAML anchors (`<<: *climate_defaults`) can share them inside one file.
- Learned setpoints: on its first start a one-device app copies the data for its entity from the other JSON files in `json_path` (the old app's file), then writes its own `<app name>.json`. Remove the device from the old app when you move it.
- Many apps: AppDaemon gives every app its own thread. With more than 20-30 apps, set `total_threads` (for example 10) in `appdaemon.yaml`; the apps then share the threads.

#### Trying the adaptive controller (optional)
**Nothing to do for the default case**: without `controller`, every device keeps the classic controller and behaves exactly as before. To try the new one:
1. Add `controller: shadow` to one device (and optionally `diagnostic_sensor`). Classic stays in control; nothing else changes. Leave it for 1 to 2 weeks and read the [DEBUG line or the diagnostic sensor](#start-with-shadow).
2. Then change it to `controller: adaptive`.
3. To go back, set `controller: classic` (or remove the key). The learned setpoints of classic (`"data"` in the JSON file) are not touched by `shadow` or `adaptive`, and classic ignores the new `"adaptive"` entry, so you can switch back and forth.

### 1.3.0
- **The [ad-Weather](https://github.com/Pythm/ad-Weather) app is required** for outdoor temperature, rain, wind and lux. An ERROR is logged at startup if it is not found; `weather_app` sets its name. **Nothing to do** if you already use it. Install ad-Weather 0.2.0 or later: it sends values it does not have as `None`, which this version handles.
- `outside_temperature`, `rain_sensor` and `anemometer` are **deprecated** (a WARNING is logged). They still work and take precedence while they report.
- Own outdoor lux sensors (`OutLux_sensor`, `OutLuxMQTT`, and the `_2` versions) are used while they report; after 20 minutes of silence the lux from ad-Weather is used. The logic is in the new file `weather_data.py` (a copy of the file in Lightwand), so copy the whole app folder when you update.

### 1.2.4
- **Spelling correction**: `notify_reciever` is now `notify_receiver`.

### 1.2.3
- **MQTT default namespace**: changed to `mqtt`, the default in the AppDaemon documentation.

### 1.2.0
- **Notifications**: recipients are now sent as a list (one call). *Custom notification apps may need updates.*
- **Weather sensors**: automatic weather sensor detection was removed. Use the [ad-Weather](https://github.com/Pythm/ad-Weather) app or a custom event-based solution.

### 1.1.0
- **Unified control naming**: climate entities are configured as either **HVAC** or **Heater**.
- `indoor_temp` was renamed to `indoor_sensor_temp`.
- The "vacation mode" (away state) was renamed to **`vacation`**, to tell it apart from daily *away* states.

---
## 🔍 Features

- **Two ways to find the setpoint**: keep a fixed indoor temperature from an indoor sensor (the setpoint that held the target is learned per outdoor temperature and lux), or follow a table of outdoor temperatures (floor heating, panel heaters).
- **HVAC mode switching** between `heat`, `cool` and `fan_only`, the fan mode `Silence` in set periods, and the `boost` preset in wind.
- **Screens / covers** close when the room is warm and it is bright, and open on low lux, rain or wind.
- **Vacation**: a lower temperature, or the climate turned off (`vacation_keep_off`, every mode).
- **Open windows**: lower temperature (heaters) or `fan_only` (HVAC), and a notification when it gets cold or hot.
- **Time periods**: `daytime_savings` (lower), `daytime_increasing` (higher) and `silence` (HVAC fan), optionally only depending on who is home.
- **Manual mode**: a setpoint or HVAC mode changed by hand is kept until the next morning.
- **Rain and wind** raise the heating a little.
- **Electricity price control** with [ElectricalManagement](https://github.com/Pythm/ad-ElectricalManagement): save when electricity is expensive, spend before it gets expensive or on solar overproduction, reduce when the house is over its kWh goal.

---
## Requirements

- Home Assistant and AppDaemon 4.5 or later, with Python 3.10 or later.
- The Python package `pydantic` version 2 (AppDaemon 4.5 depends on it, so it is normally installed already).
- The [ad-Weather](https://github.com/Pythm/ad-Weather) app, version 0.2.0 or later. ClimateCommander looks for an app named `weather`; set `weather_app` if yours has another name. An ERROR is logged at startup if it is not found.
- All seven files of the app in the same folder: `climateCommander.py`, `cc_devices.py`, `cc_config.py`, `cc_control.py`, `cc_modes.py`, `cc_solar.py` and `weather_data.py`.
- A temperature sensor in the room (`indoor_sensor_temp`). It is required in indoor mode, and it is used to find the unit (C or F) unless you set `unit_of_measurement`.
- Optional: [ElectricalManagement](https://github.com/Pythm/ad-ElectricalManagement) 1.0.5 or later for save / spend / reduce.

---
## Installation

Clone the repository into your AppDaemon apps folder:

```bash
git clone https://github.com/Pythm/ad-ClimateCommander.git /path/to/appdaemon/apps/ad-ClimateCommander
```

Update with `git pull` in the clone. If you copy files by hand instead, copy all seven (`climateCommander.py`, `cc_devices.py`, `cc_config.py`, `cc_control.py`, `cc_modes.py`, `cc_solar.py`, `weather_data.py`). An old `climateCommander.py` next to new helper files, or the other way round, does not work.

---
## Quick start

Add one app per climate entity to your AppDaemon `apps.yaml`. Keys you leave out use their defaults, see [Configuration reference](#configuration-reference).

**HVAC (heat pump) that keeps the room at 22.7 degrees:**

```yaml
climate_living_room:
  module: climateCommander
  class: Climate
  climate: climate.living_room
  type: hvac
  indoor_sensor_temp: sensor.living_room_temperature
  target_indoor_temp: 22.7
  json_path: /conf/persistent/Climate/
```

**Floor heater that follows a table of outdoor temperatures:**

```yaml
heater_bathroom:
  module: climateCommander
  class: Climate
  climate: climate.bathroom_floor
  type: heater
  indoor_sensor_temp: sensor.bathroom_temperature
  target_indoor_temp: 24
  target_heater_temp: 28
  temperatures:
    - out: -10
      offset: 3
    - out: 0
      offset: 1
    - out: 10
      offset: 0
    - out: 15
      offset: -3
```

- `json_path` is optional. Without it the app writes `<app name>.json` to `persistent/Climate/` in AppDaemon's config folder (the folder with `appdaemon.yaml`, for example `/conf` in Docker) and creates the folder. Your own `json_path` is a folder and must end with `/`; create it first.
- A table heater without `indoor_sensor_temp` needs `unit_of_measurement: C` (or `F`). Without a sensor and without that key the app cannot find the unit and stops with a WARNING.

---
## One app per device

Each climate entity gets its own app: top-level `climate:` (or `heater:`) and `type:`.

| `type` | Use for | What the app controls |
|---|---|---|
| `heater` (default) | floor heating, panel heaters, anything that only heats | the setpoint (and on/off on vacation with `vacation_keep_off`) |
| `hvac` | heat pumps, air conditioners | the setpoint, the modes `heat`, `cool` and `fan_only`, the fan mode `Silence` and the `boost` preset (and on/off on vacation with `vacation_keep_off`) |

An unknown `type` logs a WARNING and the app uses `heater`.

Why one app per device: a change to one device's YAML reloads only that device, an error stops only that device, each app has its own small JSON file, and ElectricalManagement controls each device by app name. Every app listens to the `WEATHER_CHANGE` event itself.

**Old style (deprecated)**: `HVAC:` and `Heaters:` lists of devices in one app still work and log a deprecation WARNING. In that style:
- the device keys go into each list entry, and the list decides the type (`HVAC:` entries are `hvac`, `Heaters:` entries are `heater`);
- these keys can also be given once at the app level and are then inherited by every device that does not set them itself: `vacation_temp`, `max_vacation_temp`, `screening_temp`, `getting_cold`, `getting_hot_offset`, `rain_level`, `anemometer_speed`, `spend_temp_offset`, `notify_receiver`, `cloud_cover`;
- a device can set its own `vacation` entity; without it the app-level `vacation` is used.

**Moving from the old style**: on its first start a one-device app copies the device's learned data from the old app's JSON file in the same `json_path` folder. At every start the device is then removed from the old file once the new app's file holds all of it (every learned outdoor temperature and lux step of the old entry), and only when the old app is no longer in your apps configuration. An old file left empty is deleted. Devices in the old file that have no app of their own yet are left alone.

---
## How the setpoint is found

There are two target modes. The mode is chosen from the keys you use; set `target_mode: indoor` or `target_mode: table` to choose it yourself.

| Mode | Chosen when | Used for | Runs every |
|---|---|---|---|
| `indoor` | no `temperatures`, `target_heater_temp` or `target_heater_input` | HVAC, heaters without a table | 30 minutes |
| `table` | `temperatures`, `target_heater_temp` or `target_heater_input` is set | floor heating, panel heaters | 15 minutes |

`interval_minutes` (1 to 120) sets another time between the runs for one device, in both modes.

The first run is between 10 seconds and one interval after the app starts (spread per entity). Between the periodic runs a device also runs:
- 1 second after a window sensor has been `on` for 2 minutes,
- 60 seconds after all window sensors are `off`,
- 5 seconds after the `vacation` entity, `target_indoor_input` or `target_heater_input` changes,
- at once when ElectricalManagement changes the power state (classic indoor mode: that run only puts the offset on or takes it off, except into or out of `spend` on a heat pump),
- 5 seconds after every start and stop of a `daytime_savings` or `daytime_increasing` period, by the local clock, also on the days daylight saving time changes,
- when a person in the `presence` list of such a period comes home or leaves (classic: only while that period applies by the clock), at most once per `min_run_gap_minutes`.

With `controller: adaptive` in indoor mode a device also runs on sensor reports, see [When a device runs](#when-a-device-runs).

While the `automate` entity is `off` a device does nothing.

All the fixed steps below (0.3, 0.5, 1, 3, 4, 8 and so on) are in the unit of your sensors. Most are not converted for Fahrenheit; the ones that are (the 0.3 line back to heat, the period shifts of `daytime_increasing` / heat-pump `spend` and `daytime_savings`, the "Window open" steps, the cold start values and the defaults in the tables) give their F value next to them.

### When a device runs

`controller: adaptive` in indoor mode does not wait for the interval:

- Every report from the room sensor (`indoor_sensor_temp`) starts a run.
- A change of at least `window_trigger_delta` (default 1 C / 1.8 F) at the window temperature sensor (`window_sensor_temp`) since the last run starts a run, so sun is seen at once. `0` or `false` turns this off. This is the temperature sensor for the sun, not the open/close `windowsensors`, which have their own rules above.
- At most one of these runs per `min_run_gap_minutes` (default 5). A report inside that time is not lost: one run follows at the end of it and reads the newest values. A sensor that reports every minute gives at most 288 runs a day, and a change is acted on after at most 5 minutes.
- The interval (`interval_minutes`, default 30) is now a safety net: the longest time without a run. It covers a silent sensor, the weather and a power state that expires.
- The setpoint still changes at most once per 12 minutes. A change that has to wait gets its own run when the 12 minutes have passed.
- Reports from the backup sensor and the climate's own sensor never start a run. No report starts a run while a window is open or on vacation: the interval is enough there.
- What the controller learns, the diagnostic sensor and the JSON file go by time, not by the number of runs. A chatty sensor does not teach it faster or write more to Home Assistant than one write per 10 minutes plus the setpoint and mode changes. It learns as fast at the default interval of 30 minutes as at 12, also when the sensor reports rarely, see [What it learns](#what-it-does).

Example: a sensor with a 55 minute heartbeat gives a run at each report and one 30 minutes after it, about 50 to 60 runs a day. A sensor that reports every 10 minutes gives about 150.

These keep the fixed interval and do not run on sensor reports:

- **Classic and shadow.** Every classic run adds the whole difference to the setpoint, so more runs on a chatty sensor would mean more gain. Shadow runs classic, so it follows the same schedule, and what it proposes can come later than what `adaptive` would send.
- **Table mode, every controller.** The setpoint comes from the outdoor table, and its changes have no minimum time between them.

### Sensors that report rarely

After a time without a report a sensor counts as unavailable, and the normal fallback takes over: the backup sensor, then (adaptive) the estimate from the climate's own sensor.

| Key | Default | Applies to |
|---|---|---|
| `room_sensor_stale_minutes` | 60 | `indoor_sensor_temp` |
| `backup_sensor_stale_minutes` | 60 with `adaptive` and `shadow`, no limit with `classic` | `backup_indoor_sensor_temp` |
| `window_sensor_stale_minutes` | 720 with `adaptive` and `shadow`, no limit with `classic` | `window_sensor_temp` |

Home Assistant sends no event when a sensor reports an unchanged value, so a heartbeat with the same value looks like silence to the app. A sensor with a 55 minute heartbeat can show 110 minutes without a report. With the default of 60 minutes that sensor is treated as offline now and then: the backup or the estimate is used for a while, with the WARNING `no fresh room sensor`.

Set the key to about 1.5 times the longest normal gap of that sensor: for the 110 minutes above, `room_sensor_stale_minutes: 165`. `tools/ha_report_cadence.py` in this repository finds the gaps in the sensor's history and suggests the value (`python3 tools/ha_report_cadence.py sensor.x`, read-only). The price of a higher value: a sensor that really stopped is believed for longer, and the controller keeps acting on its last value until then.

The time of a report is the latest of the entity's `last_reported`, `last_updated` and `last_changed`.

**The room trend on such a sensor.** A trend needs 3 reports inside its window. For an HVAC that window is about 52 minutes (60 in classic), so `rate` stays 0.0 on a sensor that reports less often than about every 25 minutes. A real sensor with a 55 minute heartbeat read 0.0 in about 99% of the runs. Two rules depend on it:

- **"The room still rises 0.2 C (0.36 F) per hour"** (heat to `fan_only`, HVAC without `has_fireplace`). Classic uses its 60 minute trend, and since 1.6.0 the lower of the trend with and without the newest report (so it needs 4 reports, a sensor that reports at least every 20 minutes). On such a sensor the rise is not seen: the setpoint is lowered instead, and `fan_only` comes only at the lowest setpoint. Adaptive (from 1.5.0) uses `rise_fan` instead of `rate`: the reports of the last 30 minutes, or 3 report gaps when they are longer (at most 1 hour), at least 4 reports, the lower of the slope with and without the newest report. A sensor that reports less often than every 20 minutes does not show the rise either.
- **The predictive trend** (the proportional term acts on the room plus `rate` times a short lead time). Only heaters use it. Their window is about 115 minutes, so for a heater `rate` stays 0.0 on a sensor that reports less often than about every 55 minutes.

For such a room with an extra heat source (fireplace, stove, strong sun through glass), use `options: [has_fireplace]` on an HVAC: it then switches to `fan_only` at target + 0.6 without needing the trend. The option does nothing on a heater.

To judge the trend yourself, read `rate_wide` on the [diagnostic sensor](#start-with-shadow) (`shadow` and `adaptive`). It only shows the trend; the proportional term keeps `rate`, because a wider window for it made normal rooms worse in simulation. The integral freeze uses `rise`: the same window, but with reports spanning at least 30 minutes. Its window is 3 times the median of the last 9 gaps between reports of the room sensor, at least the normal window and at most 4 hours. With fewer than 3 reports spanning 15 minutes in that window it is empty (None), while `rate` shows 0.0, so empty means unknown and 0 means a flat room. On a sensor that reports often it equals `rate`. It uses the gaps the app has seen: a report with an unchanged value starts no run, so a frequent sensor whose value rarely changes can get a wider window too.

### Indoor mode: keep a fixed indoor temperature

The target is `target_indoor_temp`, or the value of `target_indoor_input` (an `input_number`) when that is set. The app moves the climate's setpoint so that the indoor sensor reaches the target. Setpoints are rounded to 0.5.

**Indoor temperature.** The `indoor_sensor_temp` is used. When it is unavailable or has not reported for an hour (`room_sensor_stale_minutes`, see [Sensors that report rarely](#sensors-that-report-rarely)), `backup_indoor_sensor_temp` is used. Without a backup the last value is used even if it is old (table mode: only until it is 4 hours old, see [Table mode](#table-mode-follow-the-outdoor-temperature)). Without any value, nothing is done in that run.

**Adjustments to the indoor value before the calculation** (the setpoint is calculated as if the room had this temperature):
- `daytime_increasing` active: the room counts as 0.3 (0.54 F) colder, so the room is held 0.3 warmer.
- `daytime_savings` active (also while `daytime_increasing` is, the increase then does not count): the room counts as 0.5 (0.9 F) warmer, so the room is held 0.5 cooler. While daytime savings is active, rain and wind are not used.
- Otherwise, wind at or above `anemometer_speed` in the last 30 minutes, or (without wind) rain at or above `rain_level`: the room counts as 0.3 colder.

**Window sensor temperature.** With `window_sensor_temp` (for example a sensor in a sunny window): when it is above `target_indoor_temp + window_offset`, the setpoint is lowered by the difference, but only with the room close to, at or above the target and not falling, see [The sun and the room](#the-sun-and-the-room).

#### The sun and the room

The window sensor reads the sun on the window. Sun on a room that is below its target helps it up, so the climate is not turned down for it then. How much of the window correction (classic) or sun term (adaptive) may lower the setpoint:
- none with the room 0.3 (0.54 F) or more below the target, all of it at the target and above, in proportion in between (with the room at target - 0.15, half);
- while the room falls (the trend of its reports over at least 30 minutes is below 0), not more than at the run before; it may get smaller;
- when the trend is unknown (too few reports), the room below the target counts as falling, at or above the target as not falling;
- without a room sensor (table mode with only the climate's own temperature, the adaptive estimate): all of it, as before.

The target is `target_indoor_temp` (classic) or the controller's effective target (adaptive, with the period and weather shifts). With `controller: adaptive` the sun term may still hold an increase back while the room is below the target (it is expected to warm the room): the sun anticipation, the integral, and an HVAC staying in `fan_only` between target - 0.3 and the target. At target - 0.3 heat is forced as before.

**The room trend.** The app keeps the reports of the indoor sensor in use (value and report time, from `last_reported`) for 3 hours: every report that changes the value, and at every run the latest report, also while an HVAC is in `fan_only`. The trend is the least-squares slope of the reports of the last 60 minutes, in degrees per hour. With fewer than 3 reports, or reports spanning less than 20 minutes, the trend is unknown; see [Sensors that report rarely](#sensors-that-report-rarely).

**The step rules.** The adjustment is the target minus the room temperature, plus the window part above.
- A small negative adjustment (between 0 and -0.3) becomes -0.5 when the setpoint has not changed for 30 minutes.
- A small positive adjustment (between 0 and 0.4) is ignored for 30 minutes after the last setpoint change.
- Trend hold: when the room moves towards the target and, at its trend, reaches it within `trend_hold_hours` (default 2), the setpoint is kept. Below the target this means the setpoint is not raised, above the target that it is not lowered.
  - Example: target 23.0, room 22.5, reports from 22.1 fifty minutes ago up to 22.5 now. That is 0.48 per hour, so the target is reached in 0.5 / 0.48 = 1.04 hours: the setpoint is kept. At 0.1 per hour it would take 5 hours, so the setpoint is raised by the rules below. The same applies 0.5 above the target with the room falling 0.6 per hour (0.83 hours): the setpoint is not lowered.
  - When the room moves towards the target more slowly than that (with an unknown trend: when it moved towards the target since the last run), or the trend moves away from the target, the learned setpoint does not count as valid in that run.
- Room temperature falling since the last run:
  - if the setpoint is 4 or more below the target, the room is below the target and the setpoint has not changed for 4 hours, the new setpoint is the setpoint plus the adjustment minus 1;
  - otherwise the adjustment is added, but only if the windows were closed more than 1 hour ago or the room is more than 1 below the target. The result is not set below a valid learned setpoint; when that learned setpoint is above the current setpoint, the setpoint moves up towards it by at most 0.5 per run (or by the adjustment, if that is larger). Example: setpoint 21.0, learned 25.3, room 0.2 below the target: 21.5, then 22.0 at the next run, and so on.
- Room temperature rising since the last run: the adjustment is added. The result is not set above a valid learned setpoint; when that learned setpoint is below the current setpoint, the setpoint moves down towards it by at most 0.5 per run.
- Room temperature unchanged: when the room is 0.3 or more away from the target and the setpoint has not changed for 30 minutes, the adjustment is added.
- Limits: the setpoint stays within 4 of a valid learned setpoint. Without a valid learned setpoint it stays within 8 of the target. HVAC in heat: never below `target_indoor_temp - max_setpoint_drop` (default 3 C / 5.4 F) or the climate's `min_temp`, see [Heat pump cycling](#heat-pump-cycling).
- **Sent at once**: the result of the rules above is sent in that run, rounded to 0.5 (heat and cool). Example: setpoint 21.0, the rules give 22.8: 23.0 is sent. The only limit per run is the one towards a valid learned setpoint described above.

**Learning.** When the setpoint has not changed for 2 hours (and at most once every 2 hours), the setpoint is stored as a running average for the current outdoor temperature (2-degree steps) and outdoor lux (5000-lux steps). A learned setpoint counts as valid when it exists for the current outdoor temperature and lux step and has at least 10 samples. After 100 samples the count is set back to 10, so recent samples weigh more. Learning happens only in normal operation and after the first outdoor temperature has arrived: not with open windows, not on vacation, not during `daytime_savings` or `daytime_increasing`, not while ElectricalManagement sends `save`, `spend` or `reduce`, and not while an HVAC unit cools. An HVAC also learns nothing within 2 hours of a mode change (heat, `fan_only`, cool, off; by the app or by hand), and nothing while the climate reports an `hvac_action` other than `heating` or `idle`. The learned setpoints are in the app's JSON file (`json_path`). Until something is learned the current setpoint is the reference.

**Open windows** (any `windowsensors` entity `on` for 2 minutes): the heater setpoint becomes `vacation_temp`, or `save_temp` when that is set and lower (the lowest of the two, as in table mode). HVAC switches to `fan_only` instead, see [HVAC modes](#hvac-modes-fan-and-preset). Only a real close (a sensor going from `on` to `off`, or the end of an open-window event) starts the hour after a close in the rules above; a sensor coming back from `unavailable`, or closed when the app starts, does not.

**After an open window (heater, classic controller).** When the first window opens, the heater's setpoint is remembered without the power-state offset. The first run after all windows are closed (60 seconds after the close) sends it again, plus the offset of the power state at that moment, with no minus 1. Example: setpoint 24.0, open-window setpoint 16, window closed with the room at 21.6: 24.0 is sent. Later runs follow the normal rules, including the hour without a raise while the room falls. If the window ended a cold start after a vacation, the cold start's way down is sent instead. Nothing is remembered when the window was already open at app start, opened during a vacation, or when a vacation starts while it is open. HVAC, table mode and `controller: shadow` / `adaptive` are unchanged.

**Vacation** (`vacation` entity `on`): the setpoint becomes `vacation_temp` (default 16 C / 61 F). With `vacation_keep_off` the climate is turned off instead, see [Vacation with the climate off](#vacation-with-the-climate-off). When it ends, see [Cold start after vacation](#cold-start-after-vacation).

**Power states from ElectricalManagement**: see [ElectricalManagement](#electricalmanagement). Open windows and vacation win over the power states.

**A heater whose climate is `off`** is left alone (since 1.6.0, as in table mode): nothing is sent and nothing is learned, and a cold start after a vacation ends. When it is turned on again, the next run continues from the setpoint it holds.

#### Cold start after vacation

Indoor mode, heaters and HVAC in heat. Only when the `vacation` entity goes from `on` to `off` (not after an open window, not on a cold morning). The first run after that (5 seconds later) compares the room (the same indoor value as in every run, with the daytime, wind and rain adjustments) with the target:
- **The room is at least `cold_start_deficit` below the target** (default 2 C / 3.6 F): the setpoint becomes the target plus that difference, at most 6 C (10.8 F) above the target and at most the climate's `max_temp`, sent at once. Examples, target 23: room 17 gives 23 + 6 = 29 (or `max_temp`, if lower); room 20.5 gives 23 + 2.5 = 25.5. An HVAC that was in `fan_only` switches to heat first.
- **It is held** while the room is more than 1 C (1.8 F) below the target. Nothing is learned meanwhile, and no other step rule moves it. A power state from ElectricalManagement works on top of it as usual (the start setpoint is the base).
- **The way down**: once the room is within 1 C of the target (example: 22.0 or warmer with target 23), or 8 hours after the vacation ended, the setpoint goes in one move to the setpoint held before the vacation or the learned setpoint, whichever is lower (the one that exists if only one does; without both the target + 1 C), never below the lowest heat setpoint of an HVAC and never above `max_temp`. Example: target 23, room 17, learned setpoint 24.5: 29 until the room is at 22.0, then 24.5, then the normal rules.
- **The room is less than `cold_start_deficit` below the target**: no cold start. The setpoint becomes the one held before the vacation, at most the learned setpoint minus 1 (without learned data the target minus 1), for an HVAC not below its lowest heat setpoint (as after `fan_only`). Example: target 23, room 21.5, learned 25.5, held before the vacation 23.5: 23.5.
- The cold start ends early when a window opens, a new vacation starts, an HVAC leaves heat (`fan_only`, cool, off; a heater that is turned off), or the app restarts (it is kept in memory only); the normal rules continue from the setpoint at that moment. Exception: a classic heater whose cold start was ended by a window goes to the cold start's way down in the first run after the window is closed.
- With `vacation_keep_off` the climate is turned on first (a heater in `heat`, a heat pump in `fan_only`). The first run after it reports that it is on (5 seconds later) makes the cold start; a heat pump switches from `fan_only` to heat in that run when the room is 0.3 (0.54 F) or more below the target. See [Vacation with the climate off](#vacation-with-the-climate-off).
- With `controller: shadow` the classic controller does this (it stays in control); with `controller: adaptive` the controller does the same with its own values, see [What differs from classic](#what-differs-from-classic).

### Table mode: follow the outdoor temperature

The table needs the outdoor temperature. After a start the device waits for the first outdoor temperature from the Weather app (or the deprecated `outside_temperature` sensor). A heater that is `off`, `unavailable` or `unknown` is left alone.

**Base setpoint.** The table entry for the outdoor temperature is the last entry whose `out` is at or below the outdoor temperature (an entry applies from its `out` value and up). Below the first entry, the first entry is used. The table is sorted by `out` for you.
- Entry with `offset`: base = `target_heater_temp` (or the value of `target_heater_input`) plus `offset`.
- Entry with `normal` (and no `offset`): base = `normal`.
- No table at all: base = `target_heater_temp`.

Without `target_heater_temp` and `target_heater_input`, the indoor target is used as the heater target: `target_indoor_temp`, or `target_indoor_input` as the heater input (as in ElectricalManagement).

**Corrections, in this order:**
1. Rain at or above `rain_level`, or wind at or above `anemometer_speed` right now: +1.
2. `window_sensor_temp` above `target_indoor_temp + window_offset`: lower by the difference, with a room sensor only as far as [The sun and the room](#the-sun-and-the-room) allows.
3. Indoor temperature above `target_indoor_temp`: lower by the difference as well. Window and indoor together lower the setpoint by at most 3 degrees, also when only the window sensor is above its limit (a sunny window can no longer drop the heater to its floor). The indoor temperature is `indoor_sensor_temp` (with the backup rules above; without a usable backup an old value counts until it is 4 hours old since its last report, or `room_sensor_stale_minutes` if that is longer). Without a room value (no indoor sensor, the sensor and its backup unavailable, or the value older than that) this part is left out: the climate's own `current_temperature` is not used, it is often the floor on a floor thermostat.
4. Vacation: the setpoint becomes the vacation temperature (see below).
5. ElectricalManagement `save`, or `daytime_savings` active: the save temperature (see below).
6. ElectricalManagement `spend`: + `spend_temp_offset` (default 1). This is added also on vacation and during daytime savings. A heat pump (HVAC) adds 0.3 (0.54 F) instead, as `daytime_increasing` does in indoor mode, and nothing during daytime savings; see [ElectricalManagement](#electricalmanagement).
7. Never below the vacation temperature, and never below the climate's `min_temp` attribute (5 if the climate has none).

**When it is sent.** A new setpoint goes out only when the calculated value (before rounding to 0.5) is more than 0.35 (0.63 F) away from the climate's setpoint. A room sensor that moves around the target can then not flip the setpoint at a rounding boundary: target 23, room 23.2 / 23.3 gives 22.8 / 22.7, and 23.0 stays. A run in which vacation, the power state, `daytime_savings`, the table entry, the heater target or rain / wind changed, and the first run after an open window or `reduce`, sends at once as before. The same holds for an HVAC in table mode and for `controller: adaptive`.

**Save temperature**, the first rule that applies:
1. `save_temp_offset` is set: the setpoint plus `save_temp_offset`.
2. `save_temp` is set: `save_temp` plus the entry's `offset`, or the setpoint if that is lower.
3. The entry has `save`: the entry's `save`, or the setpoint if that is lower.
4. Otherwise: the climate's `min_temp` (5 if it has none).

**Vacation temperature**, the first rule that applies (calculated from the base setpoint):
1. `vacation_temp` is set: `vacation_temp` plus the entry's `offset`, or the base setpoint if that is lower.
2. The entry has `vacation`: the entry's `vacation`, or the base setpoint if that is lower.
3. Otherwise: the climate's `min_temp` (5 if it has none).

**Open windows and ElectricalManagement `reduce`**: the setpoint becomes the lowest of the save temperature and the vacation temperature (both calculated from the base setpoint), because that stops the heater drawing power fastest. It is sent only while the climate is in `heat` or `cool` and its setpoint is above the save temperature. If the climate has no setpoint, its `min_temp` is sent.

**Vacation with `vacation_keep_off: true`** (or `options: [vacation_keep_off]`): the heater is turned off instead, and the screens keep working on vacation, see [Vacation with the climate off](#vacation-with-the-climate-off). When the `vacation` entity turns `off` and a table heater is `off`, the app turns it on in `heat` mode. This happens in table mode also without `vacation_keep_off`, and also for a heater that was turned off by hand before the vacation (as ElectricalManagement does). A heat pump in table mode that the app kept off is turned on in `fan_only` instead.

Not used in table mode: learning, the step rules and `daytime_increasing`.

HVAC can use table mode too. Then the heat setpoint comes from the table, while cooling always uses the indoor rules.

A table can use offsets or absolute temperatures per entry:
```yaml
  temperatures:
    - out: -4
      normal: 20
      save: 13
      vacation: 14
    - out: 6
      normal: 18
      save: 13
      vacation: 14
```

### Vacation with the climate off

`vacation_keep_off: true` (or `options: [vacation_keep_off]`) turns the climate off while the `vacation` entity is `on`. It works in every mode: heaters and heat pumps, indoor and table mode, classic and `controller: adaptive` (with `controller: shadow` the classic controller does it).

```yaml
heater_bedroom:
  module: climateCommander
  class: Climate
  climate: climate.bedroom
  indoor_sensor_temp: sensor.bedroom_temperature
  target_indoor_temp: 21
  options: [vacation_keep_off]
```

**On vacation:**
- The first run after the vacation starts (5 seconds later) turns the climate off. If it is on again at a later run, it is turned off again, at most 4 times per vacation. A climate that is turned on again after that is left on, and not controlled until the vacation ends.
- Nothing else is sent: no `vacation_temp`, and a heat pump neither heats nor cools (`max_vacation_temp` does not apply). Open windows and ElectricalManagement change nothing, and nothing is learned.
- **No frost protection.** Use the key only for rooms without water pipes, where nothing can freeze.
- The screens keep working with the vacation rule: they close when the room is above the target and the outdoor temperature is above `screening_temp`, and the screen's own checks (lux, cloud cover, rain, wind) say it is sunny. See [Screens and covers](#screens-and-covers).

**When the vacation ends** (the `vacation` entity goes from `on` to `off`):
- A climate the app turned off during the vacation is turned on again: a heater in `heat`, a heat pump in `fan_only` (no heat and no cooling yet).
- The next run comes 5 seconds after the climate reports that it is on. A heater starts as after any vacation (indoor mode: the [cold start](#cold-start-after-vacation); table mode: the table setpoint). A heat pump gets the rules for `fan_only` (see [HVAC modes](#hvac-modes-fan-and-preset)):
  - the room 0.3 (0.54 F) or more below the target: heat, in indoor mode with the cold start when the room is `cold_start_deficit` or more below. Example: target 23, room 17: heat and setpoint 29. With `controller: adaptive` this comes in the first run, without the usual 10 minutes in `fan_only`.
  - the room more than 2 above the target, the outdoor temperature above the target - 4, by day without rain (or the room more than 3 above): cool. With `controller: adaptive` after the usual 30 minutes in `fan_only`.
  - otherwise it stays in `fan_only` until one of those lines is reached. Example: target 23, room 22.9: `fan_only`; heat once the room is at 22.7. With `controller: adaptive` its normal `fan_only` rules apply from then on (also heat at the target after 30 minutes), see [Never cold in fan_only](#never-cold-in-fan_only).
- Until the climate reports that it is on, the runs wait. If it still reports `off` 10 minutes after it was turned on, one WARNING is logged and it is left off.
- A climate that was already `off` when the vacation started (turned off by hand) stays off. Exception: a table heater that is `off` is turned on, as before, see [Table mode](#table-mode-follow-the-outdoor-temperature).
- A restart of Home Assistant, AppDaemon or the app during the vacation can make the app turn on, at the end of the vacation, a climate that was turned off by hand before it. A climate the app turned off itself is still turned on after such a restart. A restart after the vacation ended, before the climate reported that it is on, leaves it off: turn it on by hand.

### Periods: daytime savings, daytime increasing, silence

Each period is a list entry with `start`, `stop` and optionally `presence` (a list of `person` entities). Write the times in quotes (`'10:00:00'`); without quotes YAML can read them as a number, which fails validation.

| Key | Active when | Effect |
|---|---|---|
| `daytime_savings` | between `start` and `stop`, and nobody in `presence` is `home`. An entry with only `presence` (no times) is active whenever nobody in it is `home`. | Indoor mode: room held 0.5 (0.9 F) cooler when heating, 0.5 warmer when cooling. Table mode: the save temperature. Savings that start while a `daytime_increasing` period applies replace it and start its hold: the savings setpoint is sent at once, but an HVAC only switches from heat to `fan_only` when the hold ends, see [After an increase](#after-an-increase-increase_hold_hours). |
| `daytime_increasing` | between `start` and `stop`, and (with `presence`) someone in `presence` is `home` | Indoor mode: room held 0.3 (0.54 F) warmer when heating; 0.3 cooler when cooling. Ignored in table mode (an HVAC's `fan_only` line still moves with it). During `increase_hold_hours` after a period that applied stops applying (at its `stop`, or earlier when its `mode` or `presence` ends it or `daytime_savings` replace it; default 2 hours, also past midnight; none for an HVAC in `fan_only` at that moment), HVAC does not switch from heat to `fan_only`, see [After an increase](#after-an-increase-increase_hold_hours). |
| `silence` (HVAC) | between `start` and `stop`, not on vacation, and (with `presence`) someone in `presence` is `home`. Only the first period that matches the time is checked. | Fan mode `Silence`, see [HVAC modes](#hvac-modes-fan-and-preset). |

**Overlapping `daytime_increasing` periods** are checked in list order, and each period whose times (and `mode`) apply sets the result, so the last of them in the list decides: a later period with `presence` and nobody in it at home turns the increase off again, also when an earlier period switched it on. This is intended. Put the period that should win last in the list, or do not let the periods overlap.

A device runs 5 seconds after every `start` and `stop` of `daytime_savings` and `daytime_increasing`, so a period acts at its time and not at the next run. It also runs when a person in their `presence` lists comes home or leaves. `silence` only sets the fan mode and has its own timers at its times; it starts no run, and its `presence` is read at the next run.

#### After an increase (`increase_hold_hours`)

After a `daytime_increasing` period the room is warmer than the target, and the target then drops (the increase ends, and a `daytime_savings` period may start right after it). The unit would see a room above the `fan_only` line and switch to `fan_only`, and the room would fall below the target before it heats again. So for `increase_hold_hours` (default 2) after the increase ends an HVAC does not switch from heat to `fan_only`; the savings start at their own time, only the `fan_only` switch waits. The hold counts from the moment the increase stops applying: the `stop` time when the period runs to it, also when the check is made after midnight (a period ending 23:30 holds until 01:30 with the default; before this version the hold was lost at midnight). A better insulated house cools more slowly and may need more hours, a leaky one can set fewer.

The hold follows only a period that applied, because only then is the room warmer than the target. A period applies while its times hold, its `mode` matches the house mode and (with `presence`) someone in the list is home. When it stops applying before its `stop` (the house mode changes, or the last person in `presence` leaves), the hold counts from that moment: a period active in mode `day` with `stop: '23:00:00'` and the house going to `night` at 21:40 holds from 21:40 to 23:40, and not after 23:00. The moment is the `MODE_CHANGE` event or the person leaving (or the first run after it, when the change is only seen there). A period with a `mode` and no `stop` holds from the mode change that ends it. When the period applies again (the person comes back), the earlier hold ends, and a new one starts when it stops again. A period whose `mode` never matched, or with nobody in `presence` home, has no hold that day.

When a `daytime_savings` period starts while the increase applies, the savings replace the increase, and that counts as the increase stopping: the hold counts from the savings start, their `start` time or the `MODE_CHANGE` event or person leaving that starts them (an increase 22:00-01:00 with savings from 00:00 holds from 00:00 to 02:00, not from 01:00). **The hold wins over the savings: their setpoint is sent at their start, but an HVAC stays in heat until the hold ends** (with `has_fireplace`, `fan_only` comes 2 hours after the savings start instead of at once; adaptive still ends the hold early, see below, classic does not). Heaters are not affected. Savings that start while no increase applies, or that are already on when its times begin, start no hold. When the savings end while the increase's times still run, the increase applies again and the hold ends; a new one starts when it stops again (at its `stop`).

An HVAC that is in `fan_only` when the increase stops applying gets no hold: it is not heating, and a hold would only keep it from `fan_only` later for no reason. Heaters, and an HVAC in heat or cool at that moment, get the hold.

**After `spend` (heat pump, indoor and table mode, since 1.6.0).** Spend works as an increase there, so it gets the same hold when it stops applying: a new power state, the state expiring (the hold counts from the expiry), or `daytime_savings` starting (from their start). The same rules for `fan_only` at that moment and the early end with adaptive apply. It is kept in memory only: a restart inside it loses it.

While the hold lasts, the setpoint comes down by the normal rules (classic: the step rules with the room above the target; adaptive: the integral and the quick step down), only the switch to `fan_only` waits.

After a restart in the middle of a period, the first run checks the same conditions. After a restart inside the hold the app has not seen the period: for a `stop` before the restart, the `mode` and `presence` at the restart decide (hold from that `stop`); a hold that a mode change, a person leaving or a savings start began before the restart is lost (restarted while savings have replaced the increase: no hold, also not after its `stop`; restarted after its `stop`: hold from the `stop`).

With `controller: adaptive` the hold ends early, so the fireplace and the sun still work:
- the sun term of the window sensor is 1 C (1.8 F) or more (the same limit that keeps `fan_only` from going back to heat), or
- the room is more than 1 C (1.8 F) above the normal `fan_only` line (target + 0.6), for example with a fireplace lit.

**After a savings start (adaptive only).** The same hold, with the same `increase_hold_hours` and the same early ends, also follows every start of `daytime_savings` while an HVAC is in heat, with no increase before it. The target drops by 0.5 at that moment, and the unit would otherwise see a room above the `fan_only` line and switch, and the room would fall below the target before it heats again. During the hold the unit stays in heat and the setpoint comes down by the normal rules (one step per room report while the room is above the target, see [The band](#the-band-and-the-quick-step-down)). The key keeps its name and covers both cases. An HVAC in `fan_only` at the savings start gets no hold. The hold is stored in the JSON file and kept over a restart. Savings for an open window or a vacation are not periods and start no hold. The classic controller holds only after an increase, as before.

Open windows (`windowsensors`) switch to `fan_only` at once, whatever the hold says. The classic controller has the hold but not the early end. The device runs again when the hold ends (adaptive), so `fan_only` is not left waiting for the next sensor report. The diagnostic sensor shows `increase_hold: true` while a switch to `fan_only` is waiting.

#### House modes in periods (`mode`)

An entry in `daytime_savings` or `daytime_increasing` can name a house mode (a word or a list) that it applies in. The mode is the one from the `MODE_CHANGE` event that [Lightwand](https://github.com/Pythm/ad-Lightwand) and [ModeManagement](https://github.com/Pythm/ad-ModeManagement) use, so a house that already has them can start the savings with `night` or `away`:

```yaml
  mode_app: manageModes        # optional: ModeManagement's app name, read at startup
  daytime_savings:
    - mode: night
      stop: '05:00:00'         # heat up again before the morning
    - mode: away
      stop: '15:30:00'         # and before anyone comes home
```

- The entry applies while the house mode is one of the names. `night` also matches every mode that starts with the night word (`night`, `nightKid`, ...). The names are Lightwand's mode keys (`automagical`, `morning`, `night`, `away`, `off`, ...) and are translated if Lightwand's language file is installed (`night` in the YAML matches `natt` in a Norwegian house); any other text is compared as written, for example `family`.
- Times are optional. With `start` and `stop` it applies in that window while the mode is on. With only `stop` the window starts 12 hours before it; with only `start` it ends 12 hours after it. With no times it lasts as long as the mode. **`stop` is how you give the room time to heat up again**: the savings end at `stop` even if the mode is still `night` or `away`, and the target goes back to normal.
- When the mode changes the device runs 5 seconds later, so the savings start or end at once (someone coming home ends `away` savings, the morning mode ends `night` savings).
- `presence` still works in the same entry: the mode and the person rule must both apply.
- The house mode is learned from `MODE_CHANGE` events. `mode_app` (optional, the name of the ModeManagement app) also gives it after a restart; without it the mode is unknown until the next mode change, and an unknown mode matches nothing. A `mode_app` name that does not exist logs one WARNING.
- Nothing is needed from Lightwand or ModeManagement unless an entry has a `mode`: without it no listener is created and nothing changes. Do not put `mode_translation` or the ModeManagement app under `dependencies:` unless they exist (a name that does not exist stops apps from starting); `mode_app` is read when needed and needs no dependency.
- A `daytime_increasing` period that ends with its mode (no `stop`) holds from the mode change, see [After an increase](#after-an-increase-increase_hold_hours).

---
## Manual mode (changes by hand)

Change the setpoint or the HVAC mode by hand and ClimateCommander keeps your change: it sends nothing more to the climate until the next morning. This is always on.

**What counts as a change by hand**
- A new setpoint, or an HVAC switched between `heat`, `cool` and `fan_only`, that stays for 30 seconds.
- ClimateCommander cannot tell your hand from other senders. The maker's app, a button on the unit, an automation, a script, a scene or the thermostat's own schedule count too.
- A change within 2 minutes after ClimateCommander itself changed the climate is taken as the climate's answer to that command and does not count. (`controller: adaptive` still continues from such a setpoint, as before.)
- Not counted: turning the climate `off` or on again, and any change while a window is open, on vacation, while the house mode is `away` or while `automate` is `off`.

**While manual mode is on**
- Your setpoint and mode stay. ClimateCommander sends no setpoint and no HVAC mode, and learns nothing (classic learned setpoints, the adaptive hold and average setpoint).
- When a `daytime_savings` period with a `mode` (for example `night` or `away`) starts, the setpoint goes down once: by the savings step (0.5 C / 0.9 F) in indoor mode, to the table's savings setpoint in table mode. It is never raised. A change made while such a period applies is kept as it is.
- ElectricalManagement `reduce` (the house over its kWh goal) lowers the setpoint as usual (indoor mode: `save_temp_offset`, table mode: the lowest of the save and vacation temperature), and it goes back to your setpoint when `reduce` ends. `save` and `spend` are ignored.
- In heat the setpoint never goes below `vacation_temp`: a lower setpoint by hand is raised to it (frost protection).
- Screens and the `Silence` fan mode work as usual.
- Change it again by hand and the new value is kept, with a new end time.

**Manual mode ends**
- At 04:00. When `daytime_savings` apply at 04:00 (by their times, `mode` and `presence`, as always), it ends when they stop applying, so the normal heating after the night savings starts as usual. Example: a night period 23:30-05:00 with `mode: night` ends it at 05:00, or earlier when the house mode leaves `night`. A period that does not apply at 04:00 (an `away` period while the house is in `night`) plays no part.
- When a window opens (the open-window rule takes over; after the windows are closed the device runs normally), vacation starts, the house mode becomes `away`, the climate is turned off, or `manual_control` is turned off. People leaving (the `presence` of a period) do not end it. The house mode comes from `MODE_CHANGE` events (Lightwand / ModeManagement) or `mode_app`; without them only the other ends apply.
- When AppDaemon or the app restarts: back to normal control.

After it ends, the device runs as after a restart: classic from the setpoint it finds, `controller: adaptive` from that setpoint at its normal pace (in heat at most +0.5 per 12 minutes).

**A climate turned off by hand** is left alone, also with no frost protection, until it is turned on again. Turned on again it is under normal control (not manual mode). Only turn climates off in rooms where frost does no harm (no water pipes), for example an empty cabin room.

**`manual_control` (optional)**: an `input_boolean` you create in Home Assistant (Settings, Devices & services, Helpers, Toggle). An entity that AppDaemon creates itself cannot be switched in the Home Assistant UI, so create it there. ClimateCommander turns it on when manual mode starts and off when it ends. Turn it off to end manual mode at once; turn it on to keep the present setpoint and mode as manual mode (refused, and turned off again, with a window open, on vacation, in `away` or with the climate off). It is turned off at startup. Put it on the dashboard next to the climate:

```yaml
climate_living_room:
  module: climateCommander
  class: Climate
  climate: climate.living_room
  manual_control: input_boolean.living_room_manual
```

Log lines (INFO): `<climate>: manual mode: setpoint <value> by hand, held until <day> 04:00 (or the end of the savings then).` (or `mode <mode>`, or `manual_control turned on`), `<climate>: manual mode: night savings, setpoint <a> lowered to <b>.`, and `<climate>: manual mode ended (<reason>).` with the reason `end of the night`, `window open`, `vacation`, `house mode away`, `turned off` or `manual_control turned off`.

---
## Adaptive controller (optional)

Everything above describes the **classic** controller, the default. With `controller: adaptive` a device finds its setpoint in a different way; with `controller: shadow` it only calculates what the adaptive controller would do and changes nothing. The key is per device:

| `controller` | What happens |
|---|---|
| `classic` (default) | As described in [How the setpoint is found](#how-the-setpoint-is-found). Nothing new. |
| `shadow` | Classic stays in control and sends exactly what it sent before. The adaptive controller runs next to it on its own proposals, writes one DEBUG line per run and the optional `diagnostic_sensor`. Use it first. |
| `adaptive` | The adaptive controller sets the temperature (and for HVAC the mode heat / cool / fan_only and the `boost` preset). |

It works in indoor mode for heaters and HVAC, and in table mode for heaters. An HVAC in table mode keeps the classic controller (one INFO line).

### What it does

Every run (see [When a device runs](#when-a-device-runs)) the setpoint is calculated again from these parts:
- **The target**: `target_indoor_temp` or `target_indoor_input`, or `target_table` (below). On top, the same shifts as classic, now applied to the target: -0.5 during `daytime_savings` (it replaces an increase); otherwise +0.3 during `daytime_increasing` and +0.3 with wind or rain.
- **A feed-forward from the climate's own sensor**: a heat pump regulates its own sensor (`current_temperature`), which often reads 2 to 5 degrees above the room. The controller learns that offset (see below) and, for HVAC, adds half of it, so the setpoint moves with it before the room drifts. Heaters do not use it. `outdoor_gain` adds a fixed extra per degree that the slow outdoor temperature is below the target.
- **A slow integral term**, which finds the setpoint that holds the room. It only runs while the room is near the target. In heat it does not move while the room is in the band (target - 0.3 to target + 0.05; F: 0.54 and 0.09), so it grows only below the band and runs down above the target, see [The band](#the-band-and-the-quick-step-down); in cool outside a small band (room more than 0.1 above or 0.25 below the target, as the classic asymmetry). It is frozen while a window is open or was closed less than an hour ago (that hour does not count while the filtered room is more than 1 C (1.8 F) below the target), on vacation, in a power state, without a room sensor and (HVAC) while the sun term is large.
  It also does not grow while the room rises 0.1 C (0.18 F) per hour or more, while a recovery push acts, and while an increase waits for a learned sun. It may still come down then. "Rises" is the slope of the room reports over at least 30 minutes (`rise`); unknown counts as not rising.
- **A proportional term** on the filtered room temperature (heaters: plus `rate` times a short lead time, see [Sensors that report rarely](#sensors-that-report-rarely)). In heat it acts against the middle of the band (target - 0.15), in cool against the target.
- **Minus a sun term**: how far the window sensor reads above its learned level without sun. It rises at once and fades over about two hours (walls and floor keep the heat), times `solar_gain`, at most `solar_max`. It rises only with the sun above the horizon (from the sun position; without one, with lux 500 or more; without either, as before), and not while the room falls 0.2 C (0.36 F) per hour or more (`rise`): a cold window over a room that cools reads as "sun" otherwise. It also rises only at a run where the window sensor reads higher than before; with an unchanged or lower reading it keeps its value or falls (a window that warmed while the term was held at 0 counts as soon as it may rise again; a sensor that reports only on a change of about 1 degree is enough). The learned window level does not learn from such a falling room either. The diagnostic attribute `sun_gate` tells when it may not rise. How much of it lowers the setpoint depends on the room: none 0.3 below the target, all of it at the target, and not more while the room falls (see [The sun and the room](#the-sun-and-the-room)); `solar_used` is that part.
- **Once learned**: the learned hold in place of the feed-forward, and a recovery push after a deficit, see [Learned hold, recovery and sun](#learned-hold-recovery-and-sun).

The result stays within the target ± 8 (an HVAC in heat at most `max_setpoint_drop` below the target, default 3 C / 5.4 F), the climate's `min_temp` and `max_temp` attributes, and never below the vacation temperature. It is rounded to 0.5 and sent **at most once per 12 minutes**, when it is about 0.5 or more away from the current setpoint.
- A decrease goes the whole way at once.
- In heat an increase goes at most +0.5 per change (1 F in F); the rest follows 12 minutes later in its own run.
- The first increase within 13 minutes after a `daytime_savings` / `daytime_increasing` period starts or ends may be +1.0 (2 F).
- Window, vacation, the start or end of a power state, mode switches and the cold start are sent at once. So is the first change after a window or vacation ended.
- In heat with the room above the target: one step down per new room report, without the 12 minutes, see [The band](#the-band-and-the-quick-step-down).

#### The band and the quick step down

In heat the controller steers the room into the band from the target - 0.3 (0.54 F) to the target, not onto the target itself.
- Inside the band the integral does not grow. It runs down once the room is more than 0.05 (0.09 F) above the target.
- The proportional term acts against the middle of the band, target - 0.15.
- With the filtered room (`in_f`) more than 0.05 above the target, the setpoint goes down by one step (0.5, 1 F) at once, also within 12 minutes of the last change: at most one step per run and per new room report, never below the lowest setpoint, not in a power state and not in the run where one starts or ends. A setpoint calculated lower still goes there in one change. The diagnostic attribute `quick_down` is `true` in such a run.
- The way back (since 1.6.0): the setpoint before the first quick step of a row is remembered (in memory only). At the first run with the filtered room at or below the target again, the setpoint goes in one change halfway between the setpoint in force and (that setpoint minus 0.5 (0.9 F), minus any drop of the target since, such as a night period that started meanwhile, within the controller's limits), rounded down to 0.5, and only when that is higher than both the setpoint in force and the calculated one. Halfway, because the whole way overshot in simulations: a room that heats slowly passes the target again and the setpoint steps down again. Example: 22.5 before the first step (taken at a night-savings start, so no later target drop), stepped down to 19.5: back to 20.5 (halfway between 19.5 and 22.0 = 20.75, rounded down). The integral is set so the next run does not step down again. The diagnostic attribute `way_back` shows the value in that run. An open window, vacation, a power state, manual mode or a mode change forgets the remembered setpoint.
- A recovery push and the sun anticipation stop once the room is in the band.
- The `fan_only` line (target + 0.6) and the target shifts (savings, increase, wind, rain) are unchanged.

In simulations the room settles about 0.1 lower than before, with a similar number of setpoint changes. A sensor that reports every 10 minutes with noise does not make a step per report, because the filtered value is used; a room right at the target can still see a step down and back up about every 1 to 2 hours.

A setpoint changed within 2 minutes after the controller's own command (the climate's answer to it) is followed: the controller continues from it. A later change by hand starts [manual mode](#manual-mode-changes-by-hand); after it ends the controller continues from the setpoint it finds.

**Start and restart.** At the first run after a start or a reload the controller takes over the climate's current setpoint, so nothing jumps. If the room is then far from the target (more than about 1.4 degrees for HVAC, 3.9 for heaters) it does not wait: the integral starts at 0 and the calculated value is sent (an increase in +0.5 steps, as above). A change by hand starts [manual mode](#manual-mode-changes-by-hand), as in classic. When the HVAC mode changes, the `Silence` fan mode (if a `silence` period is active) is set in a separate command a few seconds later, because a mode and a fan mode sent together can lose one of them.

On top, unchanged from classic: open windows (heater: `vacation_temp`, HVAC: `fan_only`), vacation, and the power states from ElectricalManagement (the setpoint at the start of the state plus the same offsets; on an HVAC `spend` is the +0.3 target shift of `daytime_increasing` instead, with the hold after it, as in classic). New: the **comfort guard** drops the power-state offset until the state changes when the room is `comfort_guard` below the target in `save` / `reduce`, or that much above it in `spend` (heaters).

**What it learns** (stored per climate under `"adaptive"` in the JSON file, see [JSON](#json-and-switching-back)):
- **The window level without sun**: window sensor minus room sensor, by outdoor temperature, with extra terms for wind and rain. It is learned only on quiet nights: room sensor fresh, windows closed for an hour, no vacation or power state, lux below 500 and no sun for an hour. It may be negative (a cold window) or positive (a sensor above a heater or in the air flow of a heat pump). Until enough is learned, `window_offset` (default -3 C / -5.4 F) or `window_offset_table` is used.
- **The offset of the climate's own sensor**: `current_temperature` minus the room, by the slow outdoor temperature, only in `heat` with a settled room.
- **The offset of the backup sensor**: `indoor_sensor_temp` minus `backup_indoor_sensor_temp` while both report, a running average that follows a change by 63 % in about 2 hours. It is added to the backup while the indoor sensor is missing.
- **Learning goes by time.** The window level and the climate-sensor offset take at most one sample per 12 minutes. With an interval longer than 12 minutes a sample counts for the time since the previous one (at most one interval), so the default of 30 minutes learns as fast as 12: about an hour of quiet night before a learned window level is used, about 6 hours (heaters: 2) before it weighs as much as `window_offset`. Extra runs on sensor reports do not make it faster.

**Without a room sensor** (unavailable, or not reported within `room_sensor_stale_minutes`, default an hour, and no usable backup): the room is estimated as the climate's own sensor minus the learned offset (or `internal_offset_table`). The integral is frozen, nothing is learned and an HVAC does not change mode on an estimate. Without any offset the controller runs open loop on the feed-forward. One WARNING when this starts, one INFO when the room sensor is back. Classic does nothing in indoor mode in that case.

**Table-mode heaters** keep the table: base from `temperatures`, +1 for rain or wind, then the sun term and "room above target" together lower it by at most 3, and save / spend / vacation / `min_temp` as classic. Differences: the room is the room sensor or the estimate above (classic: the room sensor only); **without either, the "room above target" part is left out**, as in classic since 1.6.0 (classic no longer uses the thermostat's `current_temperature`, often the floor, as the room). A small trim (at most ±2) moves the table value towards `target_indoor_temp` while a real room sensor reports. None of the learning below applies to table mode.

### Learned hold, recovery and sun

Indoor mode, in heat (HVAC and heaters). Nothing here is set by hand: it is learned per climate and stored in the JSON file. **Until a part is learned it does nothing**, and the controller works as described above.

**Why.** A room sensor on a wall can see the heat hours after the middle of the room. Before, the integral kept growing in that time: after the savings ended at 05:00 the setpoint climbed to 26.5, the middle of the room got too warm, and the wall sensor reached the target only after 4 to 5 hours.

**The hold setpoint.** The setpoint that holds the room, as setpoint minus room plus the sun term, by outdoor temperature (2 C / 4 F steps).
- Learned only after the room stayed in the band (between 0.3 below and 0.05 above the target) for 1.5 hours, steady, with the setpoint and the HVAC mode unchanged as long. Nothing is learned while [manual mode](#manual-mode-changes-by-hand) holds a change by hand.
- Not with a window open or closed less than an hour ago, on vacation, in a power state, during a cold start, with a large sun term or with the setpoint at its lowest.
- Only without sun on the house: the sun below the horizon, or a cloudy, rain or snow weather class, and (with lux) an hour after the last bright lux. A sunny hour holds the room with a lower setpoint that the sun term does not always show; it would teach a hold that is too low for the next cold morning. Without a sun position the quiet-night rule of the window level is used.
- Used once a step has 5 samples. It replaces the feed-forward step by step (weight n / (n + 30), heaters n / (n + 10)). At each new sample the integral takes over the change, so the setpoint does not jump.
- Not used further than one step beyond the outdoor temperatures it has learned.

**The recovery push.** When the room is below the band of a target that just rose (more than 0.3 below; savings end, increase start, a new target), or 0.5 below for 30 minutes, a recovery starts.
- The push is learned gain × deficit, added to the setpoint. It fades as the room comes and is 0 once the room is in the band. It stops growing while the room rises faster than needed to reach the target in time.
- It also lifts the hold part to the learned hold when the integral is below it, once a gain is learned (the integral can hold a value from the savings night). At the end that part goes into the integral, so nothing jumps.
- The integral does not grow during the push. The step rule still applies, but the push is not limited to the hold + 0.5: a cold morning can go well above it, +0.5 per 12 minutes.
- The recovery ends when the room is in the band (0.3 below the target), or after 6 hours. It is not learned when it was cut short (window, vacation, power state, hand change, new target, mode change, restart) or when the sun carried more than a third of it.
- The gain is learned per outdoor temperature from the time the room needed: longer than `recovery_hours` (default 2) raises it, shorter than 0.6 × `recovery_hours` lowers it. At most 1.0 (or a quarter) per recovery, between 0 and 3. It starts at 0: no push.
- The diagnostic attribute `learning` is `true` while that outdoor step has fewer than 5 recoveries ("the first week").

**Weather.** Both are learned with an extra term per weather class: clear (`sunny`, `clear-night`), cloudy (`cloudy`, `partlycloudy`, `fog`), rain (`rainy`, `pouring`, `lightning`, `lightning-rainy`) and snow (`snowy`, `snowy-rainy`). A class seen rarely changes little (shrunk toward 0). Other states or no condition: no term. The condition comes from ad-Weather 0.3.0 (see [Weather integration](#weather-integration)).

**Forecast.** With a forecast that covers the next hour (heaters: the next 3 hours), half of the forecast change of the outdoor temperature is added to the outdoor value the hold and the push are looked up at. A front ahead counts early. Without a forecast: as before.

**The sun.** The sun term is learned by the sun's elevation (2 degree steps), before and after noon, with the weather class term. Only with a fresh window sensor, windows closed for an hour and the sun above the horizon. The position comes from the `latitude` / `longitude` in AppDaemon's configuration; without them from `sun_entity` (its `elevation` and `azimuth`); without both there is no sun learning and no anticipation (one INFO line).

**Sun anticipation** (`sun_anticipation`, default `true`). When the setpoint would rise, the controller looks one hour ahead (at most `recovery_hours`; heaters 3 hours): the sun position then, the forecast condition then (else the condition now), and what it has learned for them.
- If that sun term is larger than the one now, the increase waits or shrinks by the difference. It never goes below the setpoint in force; decreases are not touched.
- The integral does not grow meanwhile (`frozen`: `sun ahead`).
- One lead later the expectation is checked. If the sun term is below half of it and the room does not rise, the anticipation is off for 3 hours and the normal rules act.
- Unlearned steps count with weight 0: a new install anticipates nothing.
- Not with the room in the band: there an increase is not held back.
- Not for an expected extra sun term below 0.25 (0.45 F, half a setpoint step), since 1.6.0.

#### First mornings: the average setpoint

Until a hold setpoint is learned for the outdoor temperature, the end of `daytime_savings` used to start from where the integral happened to be after the night. Now the controller keeps the **average setpoint of normal heating hours** (`sp_avg`): time weighted, in heat, windows closed for an hour, outside `daytime_savings` and `daytime_increasing`, no power state, cold start or vacation. It is known after 3 hours of such time and then follows changes with a time constant of 24 hours. It is stored in the JSON file.
- At the end of `daytime_savings`, while no hold is learned at that outdoor temperature and the room is below the band, the setpoint goes to that average + 0.5 (1 F) in one change: not limited to +1.0, within the usual limits, and never below the setpoint in force. The integral is set to match, so nothing jumps back.
- Without an average yet (the first hours after install), or once a hold is learned there, it works as before.
- The diagnostic attribute `boot` shows the start value in the run that used it; `sp_avg` the average.

### Never cold in fan_only

HVAC, `controller: adaptive`. With the windows closed and no vacation the room never stays more than 0.3 (0.54 F) below the target without heat:
- A unit in `fan_only` or `cool` switches to heat at the first run with the filtered room (`in_f`) at or below the target - 0.3, once it has been 10 minutes in that mode. The setpoint is the calculated one minus 0.5 (0.9 F), or the cold start when that applies. Once the average setpoint of normal heating hours is known (see [First mornings](#first-mornings-the-average-setpoint)), the start is not below that average minus 0.5, inside the controller's setpoint limits, and the integral is set to match so the setpoint is not stepped down again at the next run. Example: target 22, lowest setpoint 19, calculated setpoint 19.9 after an overshoot, average 24.3: 24.0 is sent (before: 19.5). The same start is used when the unit returns to heat with the room at or below the target, and by the watchdog. If the room goes above the target again, the setpoint steps down at once as usual.
- Nothing else keeps it in `fan_only` then: not the sun term, not the 30-minute minimum between automatic mode changes, not the hour after a power state, not wind, not a hold. It also works on the estimated room (climate sensor minus the learned offset) when the room sensor is gone.
- After a vacation with `vacation_keep_off` (the unit turned on in `fan_only`), the first run switches to heat at that line without the 10 minutes, with the cold start when it applies. See [Vacation with the climate off](#vacation-with-the-climate-off).
- **Watchdog**: if the unit is still in `fan_only` / `cool` 30 minutes after the room went below that line (for example because it did not take the command), heat is sent again at every run and one WARNING is logged per incident. No notification is sent.
- A mode command that the unit did not take (it still reports the old mode at the next run) is sent again at that run, without the 30-minute minimum. The diagnostic attribute `mode_lost` is `true` then; `floor_heat` is `band floor` or `watchdog` in the run that switched to heat.
- Exceptions: an open window (`fan_only` is wanted), vacation, and no room value at all (no sensor and no estimate: nothing to judge; the controller then runs open loop and says so in a WARNING).

**Keys** (all optional, adaptive and shadow only):

| Key | Default | Meaning |
|---|---|---|
| `recovery_hours` | 2 | How fast the room should be back at the target after a deficit starts, 0.5 to 6. Also the longest anticipation lead. |
| `room_smoothing_minutes` | 12 HVAC, 15 heater | Time constant of the filtered room reading (`in_f`), 1 to 180. Larger reacts slower. For a sensor in the unit's airflow that jumps. |
| `sun_anticipation` | `true` | `false`: no anticipation (the sun term is still learned). |
| `sun_entity` | none | An entity with `elevation` and `azimuth` attributes, only needed when AppDaemon has no latitude / longitude. |

### Start with shadow

1. Set `controller: shadow`, optionally `diagnostic_sensor: sensor.<room>_controller`, and leave it for **1 to 2 weeks**. What it learns is kept over restarts in the app's JSON file (`json_path`).
2. Read what it would do. Either set `log_level: DEBUG` for the app in `apps.yaml`; each run then logs one line such as  
   `climate.living_room: shadow heat src primary R 21.9 in_f 21.93 rate 0.1 rate_wide 0.1 out_slow 3.4 out_day 4.1 excess -0.3 base_w -2.5 solar 0.0 bias_int 2.1 target_eff 22.0 ff 1.05 i -0.32 p 0.07 sp_ctrl 22.3 send None hold 22.5 frozen None classic 22.0 heat`  
   or open the history of the diagnostic sensor in Home Assistant. Its state is the setpoint the controller would hold; `classic_setpoint` is what classic did.
3. Check that `src` is `primary` most of the time, that `base_w` (the learned window level) looks plausible for the room, and that `sp_ctrl` and `classic_setpoint` are not far apart for long.
4. Then set `controller: adaptive`.

**Heaters:** adaptive works for heaters too, but the heater constants were only tuned in a simulation with guessed floor-heating physics. Always run a heater in `shadow` first.

| Diagnostic attribute | Meaning |
|---|---|
| state | Setpoint the controller holds (`shadow`: would hold) |
| `src`, `R` | Room value used: `primary`, `backup` (with a learned offset), `estimate` (climate sensor minus offset) or none |
| `in_f`, `rate` | Filtered room temperature and its trend per hour. `rate` stays 0.0 on a sensor that reports less often than about every 25 minutes (heater: 55) |
| `rate_wide` | Read-only: the room trend per hour over a window that follows the sensor's report gaps, for you to judge the trend. None (and left out of the DEBUG line) with too few reports. See [Sensors that report rarely](#sensors-that-report-rarely) |
| `rise` | The same trend, over reports spanning at least 30 minutes. The integral does not grow while it is 0.1 C (0.18 F) per hour or more. None: unknown, not rising |
| `rise_fan` | HVAC: the trend of the last 30 minutes for "the room still rises" (heat to `fan_only`), the lower of with and without the newest report. None: too few reports, no switch on it |
| `smoothing` | Time constant of `in_f` in minutes (`room_smoothing_minutes`) |
| `hold`, `hold_n` | Learned hold (setpoint minus room) at the current outdoor value, and its sample count. None: not learned there |
| `push`, `push_g`, `learning` | Recovery push in degrees now, the learned gain, and `true` while that outdoor step has fewer than 5 recoveries |
| `sun_elev`, `sun_az`, `sun_src` | Sun position now and where it comes from (`location`, `entity` or none) |
| `cond` | Weather class now: `clear`, `cloudy`, `rain`, `snow` or none |
| `solar_exp`, `antic` | Learned sun term expected one lead ahead, and how much of an increase waits for it now |
| `sun_gate` | Why the sun term may not rise now: `down` (sun below the horizon, or dark), `falling` (the room falls fast) or `window` (it would rise, but the window sensor has not shown a higher reading). None: it may |
| `way_back` | The setpoint sent in a run that went back up after quick steps down, see [The band](#the-band-and-the-quick-step-down) |
| `sp_avg`, `boot` | Average setpoint of normal heating hours, and the start value sent from it at a savings end (only in that run), see [First mornings](#first-mornings-the-average-setpoint) |
| `quick_down` | `true` in a run that stepped down because the room is above the target |
| `floor_heat`, `mode_lost` | HVAC: `band floor` / `watchdog` in a run that switched to heat because the room was 0.3 below the target, and `true` when the last mode command was not taken, see [Never cold in fan_only](#never-cold-in-fan_only) |
| `step_cap` | `true` when this run's increase was cut to the +0.5 step (the rest follows 12 minutes later) |
| `out_slow`, `out_day` | Outdoor temperature filtered over 8 to 9 hours (the walls) and over 24 hours |
| `excess`, `base_w`, `solar` | Window sensor above its learned level (`base_w`), and the sun term |
| `solar_used`, `sun_room` | The part of the sun term that lowered the setpoint, and the room share (0 at target - 0.3, 1 at the target); missing without a room sensor. See [The sun and the room](#the-sun-and-the-room) |
| `bias_int` | Learned offset of the climate's own sensor |
| `target_eff`, `ff`, `i`, `p`, `sp_ctrl` | Effective target, feed-forward, integral, proportional term, unrounded setpoint |
| `trim`, `room_term` | Table mode: trim and the "room above target" part |
| `send`, `frozen` | What was sent this run (`shadow`: would be sent), and why the integral is frozen |
| `classic_setpoint`, `classic_mode` | `shadow` only: what classic set |

The diagnostic sensor is written with `set_state` by the runs: at once when the setpoint or the mode changes, otherwise at most every 10 minutes. Home Assistant does not keep such an entity over its own restart; it comes back at the next run (within one run, 30 minutes by default). Its history is recorded like any other entity.

### Keys

All optional. Only `shadow` and `adaptive` read them; with `classic` they are ignored with one INFO line.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `controller` | string | `classic` | `classic`, `shadow` or `adaptive`. |
| `diagnostic_sensor` | entity | none | For example `sensor.living_room_controller`. Written by the runs, at most every 10 minutes while the setpoint and mode hold, see above. |
| `window_offset` | number | -3 | Classic: unchanged (the window sensor lowers the setpoint above `target + window_offset`). Adaptive: only the starting value of the learned window level, relative to the room. When not set, adaptive uses -3 C / -5.4 F. |
| `window_offset_table` | list | none | Starting values of the window level by outdoor temperature (see below). Needs `window_sensor_temp`. |
| `internal_offset_table` | list | none | Starting values of the climate's sensor minus the room by outdoor temperature. Gives an estimate without a room sensor from day one; the only source for a heater with no room sensor at all. |
| `target_table` | list | none | Indoor target by the 24-hour mean outdoor temperature (see below). |
| `outdoor_gain` | number 0 to 0.6 | not set | Fixed extra feed-forward per degree the slow outdoor temperature is below the target. Not set: only the learned offset is used. |
| `solar_gain` | number 0 to 5 | 1.0 | Multiplies the sun term. |
| `solar_max` | number above 0 | 3 C / 5.4 F | Largest sun term. |
| `comfort_guard` | number above 0 | 1.5 C / 2.7 F | Power-state offset dropped (until the state changes) when the room is this far below the target in `save` / `reduce`, or above it in `spend`. |
| `window_trigger_delta` | number 0 to 20, or `false` | 1 C / 1.8 F | `adaptive` in indoor mode: a run when `window_sensor_temp` has moved this far since the last run. `0` or `false`: off. See [When a device runs](#when-a-device-runs). |
| `recovery_hours` | number 0.5 to 6 | 2 | The learned recovery push aims at the target within this. See [Learned hold, recovery and sun](#learned-hold-recovery-and-sun). |
| `room_smoothing_minutes` | number 1 to 180 | 12 HVAC, 15 heater | Time constant of the filtered room reading. Larger reacts slower. |
| `sun_anticipation` | bool | `true` | A learned sun ahead holds an increase back. Acts only on learned data. |
| `sun_entity` | entity | none | Sun position (`elevation`, `azimuth` attributes) when AppDaemon's configuration has no latitude / longitude. |

Fixed, not keys: one change per 12 minutes, an increase in heat at most +0.5 per change (+1.0 at a period start or end), JSON written at most every 30 minutes, the diagnostic sensor at most every 10 minutes while the setpoint and mode hold. The stale limits are keys, see [Sensors that report rarely](#sensors-that-report-rarely): the room sensor after 1 hour, the window sensor after 12 hours (window sensors often report only on a 1-degree change).

**Offset tables** (`window_offset_table`, `internal_offset_table`). Each entry applies from its `out` and up, like `temperatures`. They seed the learning: with data the learned values take over step by step. Leave them out unless you know the values (for example from the diagnostic sensor after weeks of shadow).

| Entry key | Type | Required | Meaning |
|---|---|---|---|
| `out` | number | yes | Outdoor temperature from which the entry applies. |
| `offset` | number | yes | Window sensor (or the climate's sensor) minus the room sensor. Between -30 and 30. |
| `wind` | number | no | Extra while windy (wind at or above `anemometer_speed` in the last 30 minutes). |
| `rain` | number | no | Extra while it rains (at or above `rain_level`). |

**Target table** (`target_table`): each entry has `out` and either `target` (absolute indoor target) or `offset` (added to `target_indoor_temp` or `target_indoor_input`). The outdoor value is the 24-hour mean, so the target follows the season, not day and night, and it moves to another entry at most once a day. With a `target` entry, `target_indoor_input` has no effect while that entry applies. With `controller: adaptive`, the screens use the same target: a room is "warm" when it is more than 0.2 above the table target (on vacation, for a heater: above it). With `classic` and `shadow`, and without a `target_table`, screens compare with `target_indoor_temp`.

Unknown keys in a table entry, the same `out` twice, or `target` and `offset` together are errors: the device is skipped with an ERROR naming the key.

```yaml
climate_living_room:
  module: climateCommander
  class: Climate
  climate: climate.living_room
  type: hvac
  json_path: /conf/persistent/Climate/
  indoor_sensor_temp: sensor.living_room_temperature
  window_sensor_temp: sensor.living_room_window_temperature
  target_indoor_temp: 22
  controller: shadow
  diagnostic_sensor: sensor.living_room_controller
  target_table:                 # optional
    - out: -30
      offset: 0.5
    - out: 12
      target: 21.5
```

### What differs from classic

- No learned setpoints per outdoor temperature and lux: the `"data"` entries in the JSON are neither read nor written.
- No trend hold (`trend_hold_hours` is classic only), no steady-room correction, no extra -1 after 4 hours turned down, no fixed ±4 around a learned value.
- The trend uses the real room reading and the real time between reports. The daytime and wind / rain shifts move the target, not the reading.
- The window sensor counts relative to its learned level, not to `target + window_offset`, and it is not added up run after run.
- Increases in heat at most +0.5 per change (+1.0 at a period start or end); the integral does not grow while the room rises; a learned hold, recovery push and sun anticipation (see [Learned hold, recovery and sun](#learned-hold-recovery-and-sun)).
- In heat the band target - 0.3 to the target with a quick step down above it ([The band](#the-band-and-the-quick-step-down)), the start value from the average setpoint ([First mornings](#first-mornings-the-average-setpoint)), heat at target - 0.3 at the latest for an HVAC ([Never cold in fan_only](#never-cold-in-fan_only)), and the hold after a savings start ([After an increase](#after-an-increase-increase_hold_hours)). Classic: `fan_only` back to heat at target - 0.3 too (since 1.6.0), no hold after a savings start.
- HVAC modes: heat to `fan_only` when the room is 0.6 above the effective target (`spend` moves it as an increase) and the setpoint is at its lowest (`max_setpoint_drop` below the target) or the room still rises 0.2 C (0.36 F) per hour. That rise is judged over the reports of the last 30 minutes (up to 1 hour for a sensor with longer gaps), at least 4 of them, and must also hold without the newest one (`rise_fan`); with too few reports it does not count. With `options: [has_fireplace]` at 0.6 above alone. `fan_only` to heat at or below the effective target, not while the sun term is large, starting half a degree below the calculated setpoint, but once the average setpoint of normal heating hours is known not below that average minus 0.5 (0.9 F) (see [Never cold in fan_only](#never-cold-in-fan_only)). The 0.6 hysteresis now holds during daytime periods too. At least 30 minutes in a mode before an automatic switch (window and vacation switch at once). No heat to `fan_only` within 45 minutes of wind, in the `increase_hold_hours` after `daytime_increasing` or `spend` (ends early with a large sun term or a room 1 C above the line, see [After an increase](#after-an-increase-increase_hold_hours); classic has no early end) or in the hour after `save` / `reduce` ended. Cooling uses the classic thresholds.
- The comfort guard during power states. With the defaults (`cold_start_deficit` 2, `comfort_guard` 1.5) a cold start after a vacation (below) is far enough below the target for the guard, so `save` / `reduce` do not lower it.
- **Cold start after vacation** (indoor mode): when the vacation ends with the filtered room at least `cold_start_deficit` below the effective target, the setpoint is the effective target plus the difference (at most 6 C / 10.8 F above, at most `max_temp`), sent at once and held with the integral frozen; once the room is within 1 C (1.8 F) of the effective target, or after 8 hours, one move to the controller's own calculated setpoint, with the integral set so that it stays there. Ends early on a window, a new vacation, `fan_only` / cool, or a setpoint changed by hand; not kept over a restart. In `shadow` the controller only proposes it (virtual setpoint, diagnostic sensor); classic does its own cold start on the climate.
- The room estimate from the climate's own sensor when the room sensor is gone.
- Indoor mode: the vacation temperature is also the lowest setpoint in normal operation, and the climate's `min_temp` / `max_temp` attributes are limits. In F, make sure the climate reports them in F.
- Without any lux source (lux stays 0), day and night from sunrise and sunset decide when the window level may be learned, until a lux value above 0 arrives.
- After a restart the state comes back from the JSON (written at most every 30 minutes, at once when a power state starts or ends, and when AppDaemon stops or reloads the app), and a running power state is not applied twice.

### JSON and switching back

- The state is stored under `"adaptive"` next to the classic `"data"` for each climate in `<json_path>/<app name>.json`. Classic never reads it.
- Switching between `classic`, `shadow` and `adaptive` is safe in both directions. What `shadow` learned is used by `adaptive`. Switch while ElectricalManagement sends `normal`: during `save` / `spend` the new controller takes the setpoint that already holds the offset as its base, so the offset counts twice until that state ends.
- A state saved in another unit (C / F) or by another version is ignored with one INFO line, and learning starts again.
- The learned hold, recovery push and sun term are extra keys in the same entry (`hold`, `push`, `sun_gain`). A file from before 1.5.0 loads with them empty; a key that cannot be read starts empty with one INFO line. A recovery in progress is not kept over a restart.
- Also stored: the average setpoint of normal heating hours (`sp_avg`, with `sp_avg_sum` / `sp_avg_s` while it is still being formed) and the end of a hold after a savings start (`drop_hold_until`). Missing or unreadable values start empty.
- To reset only the adaptive learning: stop the app, delete the `"adaptive"` entry of that climate, start the app.

---
## HVAC modes, fan and preset

An HVAC device runs as described in [When a device runs](#when-a-device-runs) and acts on the climate's current mode. It never turns an HVAC unit on from `off`, except when vacation ends: in table mode (as for heaters), and a unit the app turned off itself with `vacation_keep_off`, which is turned on in `fan_only`. In a mode other than `heat`, `cool`, `fan_only` or `off` it logs a WARNING and does nothing. Without an indoor temperature it logs an INFO message and does nothing.

"Room" below is the indoor temperature after the daytime, rain and wind adjustments described above, except in `fan_only`, where the sensor value is used as it is and the line back to heat moves with the period instead. ElectricalManagement's `spend` counts as `daytime_increasing` here (the room counts as 0.3 / 0.54 F colder; one shift with an increase, none during `daytime_savings`; in table mode it also raises the table setpoint 0.3), see [ElectricalManagement](#electricalmanagement).

A mode command is not sent again within 60 seconds of the same command, so a unit that shows its new mode late does not get it again at every re-run.

**Vacation with `vacation_keep_off`**: the unit is off for the whole vacation, with no heat and no cooling, so the vacation rules below do not apply. At the end it is turned on in `fan_only`, and the run after that picks heat (with the cold start), cool or `fan_only` by the rules for `fan_only` below. See [Vacation with the climate off](#vacation-with-the-climate-off).

**In `heat`:**
- Windows open: switch to `fan_only`.
- Vacation: setpoint `vacation_temp`. When the room is above `target_indoor_temp - 3` and above `vacation_temp + 3`: switch to `fan_only`.
- Otherwise the setpoint comes from the indoor rules (or the table), and:
  - wind at or above `anemometer_speed` in the last 25 minutes and the room more than 0.7 below the target: preset `boost`, if the climate offers it and the fan mode is not `Silence`. When that is no longer the case, a `boost` preset is set back to `none`;
  - room more than 0.6 above the target, no wind in the last 45 minutes, and not in the `increase_hold_hours` (default 2) after a `daytime_increasing` period or after `spend` (adaptive: also after a `daytime_savings` start; [After an increase](#after-an-increase-increase_hold_hours)):
    - with `options: [has_fireplace]`, in table mode, or while ElectricalManagement sends `save` or `reduce`: switch to `fan_only`;
    - otherwise switch to `fan_only` only when the setpoint is already at its lowest (`target_indoor_temp - max_setpoint_drop`, at least the climate's `min_temp`) or the room still rises 0.2 C (0.36 F) per hour or more, with and without its newest report (one report that jumps is not a rise; not seen on a sensor that reports less often than about every 20 minutes, see [Sensors that report rarely](#sensors-that-report-rarely)). Else the setpoint is lowered by the adjustment, at once and not below the lowest, and the unit stays in heat;
  - after such a lowering: once the room is at or below the target and does not reach it within `trend_hold_hours` by itself, the setpoint goes back in one move to the value from before the lowering, at most the learned setpoint and the target + 4.

**In `cool`:**
- Windows open: switch to `fan_only`.
- Switch to `fan_only` when the room is less than 1 above the target, or, between 30 minutes before sunset and sunrise while it rains, when the room is less than 2 above the target.
- Vacation: switch to `fan_only` when the room is below `max_vacation_temp - 2`.
- Otherwise the setpoint follows the indoor rules (also in table mode). Cooling setpoints are not learned. The ElectricalManagement offsets change sign (save: +0.3 by default; spend: the room counts as 0.3 / 0.54 F warmer, as during `daytime_increasing`, so it cools more).
- Rain and wind work in the same direction as in heating: the room counts as 0.3 colder, so it cools less.

**In `fan_only`** (not on vacation, windows closed):
- Switch to `cool` when the room is more than 2 above the target, the outdoor temperature is above `target_indoor_temp - 4`, and either it is between sunrise and 30 minutes before sunset without rain, or the room is more than 3 above the target.
- Switch to `heat` when the room is 0.3 (0.54 F) or more below the target, the target moved by the period as on the heat side: target + 0.3 - 0.3 during `daytime_increasing` or `spend`, target - 0.5 - 0.3 during `daytime_savings` (F: 0.54, 0.9, 0.54). 10 seconds later the setpoint is set to the last setpoint the app held in heat, but at most the learned setpoint minus 1 when the learned setpoint is valid (at least 10 samples for the present outdoor temperature and lux). After an app start or reload, before anything was held, the valid learned setpoint minus 1 is used. Without a valid learned setpoint: the last setpoint held in heat, after an app start or reload the climate's present setpoint, without the minus 1; when a cold start after a vacation was ended early (a window opened) and nothing has been held since, the way down of the cold start instead of its boost. In indoor mode never below the lowest heat setpoint (`target_indoor_temp - max_setpoint_drop`). Right after a vacation ended, the heat run 10 seconds later sets the setpoint as described in [Cold start after vacation](#cold-start-after-vacation) instead.
- `controller: adaptive` has its own rules for this, with a hard floor: heat at the latest when the room is 0.3 below the target, see [Never cold in fan_only](#never-cold-in-fan_only).

**In `fan_only` on vacation** (windows closed):
- Switch to `heat` when the room is at or below `target_indoor_temp - 5` or at or below `vacation_temp + 2`.
- Switch to `cool` when the room is above `max_vacation_temp` (default 30 C / 86 F).

**Fan mode `Silence`**: used only if the climate lists `Silence` in its `fan_modes`. In a `silence` period the fan mode is set to `Silence`; the previous fan mode is stored (in the app's JSON file) and set back when the period ends. If no previous fan mode is known, `Auto` is used. The fan mode is checked in every run, whatever the HVAC mode. A daily timer runs at every `start` and `stop` time of the `silence` periods, so the fan mode changes on time and not at the next run (the same check still runs every run and 5 seconds after a mode change, because a mode and a fan mode sent together can lose one of them). Times in `silence` must be quoted strings such as `'21:00:00'`.

### Heat pump cycling

A heat pump whose room sensor sits in the unit's air flow can cycle between `heat` and `fan_only` all night. Seen in a real bedroom (target 23, outdoor 3 to 5 C): the sensor rose about 1 degree in 25 minutes while the unit heated and fell 1 degree in 30 minutes in `fan_only`, so it swung between 22.5 and 23.9 with a mode switch about every 25 minutes. The evening before, at 6 to 9 C outside, setpoint 21.5 held the same room at 23.2 without a single switch. Three things kept the cycle going: each return from `fan_only` sent the learned setpoint minus 1 (24.5), the next run jumped to the learned 25.5, and the learned setpoints for 0 to 5 C outdoor had been pushed up to 24.5 to 25.5 by earlier cycles. The unit idles once its setpoint is at or below its own sensor reading (22 to 28 here, while the room is 23), so a much lower setpoint only makes the way back slow.

What the classic controller does about it (indoor mode, HVAC in heat):
- **Trend hold** over the reports of the last hour (see [the step rules](#indoor-mode-keep-a-fixed-indoor-temperature)), kept up in `fan_only` too, so the first run after `fan_only` already knows that the room was falling.
- **A learned setpoint is a ceiling, not a jump target**: the setpoint moves towards it by at most 0.5 per run. Back from `fan_only`, the setpoint starts from the last one held in heat, at most the valid learned setpoint minus 1.
- **No learning within 2 hours of a mode change**, so cycling does not push the learned setpoints up further.
- **Lower before `fan_only`** (without `has_fireplace`): at target + 0.6 the unit switches to `fan_only` only when the setpoint is already at its lowest or the room is still rising (not seen on a sensor that reports less often than about every 20 minutes, see [Sensors that report rarely](#sensors-that-report-rarely)); otherwise the setpoint is lowered by the normal adjustment, at once, and the unit stays in heat. The lowest setpoint is `target_indoor_temp - max_setpoint_drop` (default 3 C / 5.4 F).
- **Way back after a lowering**: once the room is at or below the target again and does not reach it within `trend_hold_hours` by itself, a setpoint lowered this way goes back to the value from before the lowering, even when the adjustment alone would give less. Example: target 23, `max_setpoint_drop` 3 (lowest 20), learned setpoint 25.5. The room is at 23.7 with setpoint 24.5 and no longer rising: instead of `fan_only` the setpoint is lowered by the adjustment (24.5 - 0.7 = 23.8, sent as 24.0), and again at the next runs. Say it has reached 22.5 when the room is down at 22.9 and still falling: the next run sets it back to min(24.5 from before the lowering, learned 25.5, 23 + 4) = 24.5. This is the classic controller. The adaptive controller has no such rule while the unit stays in heat, it sends its calculated setpoint; when it comes back to heat from `fan_only` or `cool` it starts no lower than the average setpoint of normal heating hours minus 0.5 once that is known (see [Never cold in fan_only](#never-cold-in-fan_only)).

**`options: [has_fireplace]`**: in a room with a fireplace (or another heat source that makes the room overshoot fast) waiting in heat is wrong. With this option the unit switches to `fan_only` at once at target + 0.6, as before 1.4.0. The other rules above still apply. It matters most with a room sensor that reports rarely, where the rise is not seen at all: see [Sensors that report rarely](#sensors-that-report-rarely).

**`interval_minutes`**: a room sensor in air flow reacts within minutes; the default of 30 minutes gives each setpoint change time to show before the next one. A shorter interval (12 was the default before this version) reacts faster but can chase the sensor. With `controller: adaptive` in indoor mode the runs follow the sensor at most once per `min_run_gap_minutes`, and the interval is only the longest time without a run.

If a unit still cycles after these changes, look at its learned setpoints for the current outdoor temperature in `<json_path>/<app name>.json` (`"data"`, by outdoor temperature in 2-degree steps, then lux). Values far above the setpoint that holds the room on a calm day were learned while it cycled. Stop the app, remove those entries (or the whole `"data"` of that climate) and start it again; they are learned anew.

---
## Screens and covers

Each device can control a list of covers under `screening`. The covers need a `current_position` attribute (100 = open). A cover that is unavailable when the app starts is picked up at its first reported position, as if the app had started then. Until then it gets the open command when the screen should open (rain, wind, low lux), at every weather change that asks for it, and is not marked open. A cover that never reports a `current_position` is not closed.

**Closing.** A device tries to close its screens in its own run when the room is warm, and also **between runs**: every time the room sensor in use reports a new value (see [Room trigger](#room-trigger)).

The rules of the run:

| Device and situation | Tries to close when |
|---|---|
| Indoor mode heater, or HVAC in `heat`, normal operation | room more than 0.2 above the target, no wind at or above `anemometer_speed` in the last 45 minutes, outdoor temperature above `screening_temp` |
| Indoor mode heater, vacation | room above the target and outdoor temperature above `screening_temp` |
| HVAC on vacation in `heat` | when it switches to `fan_only` (see above) and outdoor temperature above `screening_temp` |
| HVAC in `cool` | every run |
| HVAC in `fan_only` | classic: every run with outdoor temperature above `screening_temp`; `controller: adaptive`: as in `heat` (room more than 0.2 above the target, no wind at or above `anemometer_speed` in the last 45 minutes, outdoor temperature above `screening_temp`) |
| Table mode heater (needs `indoor_sensor_temp` and `target_indoor_temp`) | same as an indoor mode heater, normal operation and vacation |
| Any device kept off on vacation (`vacation_keep_off`, every mode) | room above the target and outdoor temperature above `screening_temp` |

A close attempt closes a cover only when all of these are true:
- no rain (rain is 0) and wind below `anemometer_speed`,
- none of the screen's own `windowsensors` is `on`,
- nobody in `not_when_home` is `home`,
- outdoor lux at or above `lux_close`,
- cloud cover below `cloud_cover` (default 90 %),
- the cover is fully open (position 100) and has not been moved by hand since the app last moved it.

If the attempt fails only because of lux or cloud cover, the screen waits. It tries again at every weather change: a `WEATHER_CHANGE` event (with or without a lux value), or a new value from your own lux sensor (`OutLux_sensor`, `OutLuxMQTT`). The attempt uses the lux and cloud cover the app has at that moment. A run where the room is no longer warm stops the waiting (heaters too). A cover that was moved by hand is still left alone.

### Room trigger

Closing used to wait for the next run, up to 30 minutes after the room got warm. Now the indoor sensor (`indoor_sensor_temp`, or `backup_indoor_sensor_temp` while the indoor sensor is unavailable or has not reported for an hour) triggers a close attempt as soon as it reports a value that satisfies the same rule as the run. Nothing to configure, it is always on.

- It uses the sensor's raw value. The daytime shifts of the run (`daytime_savings`, `daytime_increasing`) and wind and rain corrections are not applied, and there is no hold time.
- It only closes screens. It never changes the setpoint or the HVAC mode, never writes the learned data and never clears the waiting for lux (the run does that). With `controller: adaptive` in indoor mode the same report also starts a run, see [When a device runs](#when-a-device-runs).
- At most one attempt per device every 5 minutes, however often the sensor reports.
- Heaters (indoor and table mode): the heater rules in the table above. HVAC: only in `heat`, not on vacation; `cool`, `fan_only`, `off` and the vacation rule stay with the run. With `controller: adaptive` the controller's rule is used in every mode except `cool`, with the indoor sensor, or the backup sensor plus its learned bias; the estimate is never used.
- Nothing happens without an indoor or backup sensor, without `target_indoor_temp`, while a device window sensor is `on`, or right after a vacation ended (until the run that follows the end of the vacation, a few seconds later; that run starts the heating, see [Cold start after vacation](#cold-start-after-vacation)).
- A room sensor that sits in the airflow of the unit swings and may cross the limit more often than the run noticed. The close attempt still needs the lux, cloud cover, wind, rain and window conditions below.

**`cloud_cover`** is a number (percent). The cloud cover comes from the Weather app's `WEATHER_CHANGE` event. If the Weather app does not send it, the value is 0 and this check always passes. Set it per app (one-device apps), per list entry, or once at the app level in the deprecated list style, where every device inherits it. It applies to all screens of the device; it cannot be set per screen.

**Opening.** On every `WEATHER_CHANGE` event, on every change of the outdoor lux, when a deprecated `rain_sensor` reports rain, and when a deprecated `anemometer` reports wind at or above `anemometer_speed`, each screen opens when any of these is true:
- it rains (any rain above 0; `rain_level` is not used for screens),
- wind is above `anemometer_speed`,
- outdoor lux is below `lux_open`, or below `lux_open_media` while one of the `mediaplayers` has the state `on`.

A screen is not opened while one of its own `windowsensors` is `on`. A cover that was moved by hand after the app closed it is opened only when the outdoor lux is 400 or less.

---
## Weather integration

ClimateCommander needs the [ad-Weather](https://github.com/Pythm/ad-Weather) app. It collects your weather sensors in one app and sends the `WEATHER_CHANGE` event with `temp`, `rain`, `wind`, `lux` and `cloud_cover`. Values it does not have are sent as `None` and ignored. The app name is `weather` unless you set `weather_app`. At startup ClimateCommander uses the last values the Weather app has sent, so it does not wait for the next change.

Outdoor values are kept per ClimateCommander app. Until the first outdoor temperature arrives, indoor mode uses 10 and learns nothing, and table mode waits. When none has arrived 30 minutes after startup, a WARNING is logged.

**Condition and forecast** (ad-Weather 0.3.0 or later; `controller: shadow` / `adaptive` only). The event may also carry `condition` (the weather entity state, such as `sunny` or `cloudy`) and `forecast`: a list of entries with `time` (ISO time with an offset), `temp`, `condition`, `cloud_cover`, `rain` and `wind`, for the next `forecast_hours` hours set in ad-Weather. The adaptive controller learns per weather class and looks the forecast up for its lead, see [Learned hold, recovery and sun](#learned-hold-recovery-and-sun). Entries without a valid time are skipped. Without `forecast_hours` the current condition is used for the lead. Older ad-Weather versions send neither: nothing changes then.

**Deprecated own sensors**: `outside_temperature`, `rain_sensor` and `anemometer` (read in `HASS_namespace`) still work and log a WARNING at startup. While such a sensor has sent a new value in the last 20 minutes, the same value from the Weather app is ignored. Configure them in the Weather app instead.

**Own outdoor lux sensors** (`OutLux_sensor`, `OutLuxMQTT`, `OutLux_sensor_2`, `OutLuxMQTT_2`), for screen control:
- `OutLux_sensor` and `OutLux_sensor_2` are Home Assistant entities (read in `HASS_namespace`); `OutLuxMQTT` and `OutLuxMQTT_2` are MQTT topics (in `MQTT_namespace`). An MQTT payload can be a number, or JSON with `illuminance` (Zigbee) or `value` (Z-Wave).
- With two sensors the highest of the values received in the last 15 minutes is used.
- When none of them has sent a new value for 20 minutes, or none is configured, the lux from the Weather app is used.
- The logic is in `weather_data.py`, the same file as in Lightwand.

---
## ElectricalManagement

[ElectricalManagement](https://github.com/Pythm/ad-ElectricalManagement) 1.0.5 or later can control a ClimateCommander device. List the app under `climate_commander:` in ElectricalManagement, together with the energy keys. Nothing is needed in this app. Example, in the ElectricalManagement configuration:

```yaml
  climate_commander:
    - app: heater_bathroom
      power: 2000
      consumptionSensor: sensor.bathroom_floor_power
      kWhconsumptionSensor: sensor.bathroom_floor_energy
      pricedrop: 0.2
      max_continuous_hours: 4
```

`app` is the name of the ClimateCommander app, `power` the heater's rated power in watts. ElectricalManagement then sends one of these states:

| State | Table mode heater | Table mode HVAC (heat pump) | Indoor mode heater | Indoor mode HVAC (heat pump) |
|---|---|---|---|---|
| `normal` | table setpoint | table setpoint | follows the indoor sensor | follows the indoor sensor |
| `save` (high price) | the save temperature | the save temperature | setpoint + `save_temp_offset` (default -0.3) | setpoint + `save_temp_offset` (default -0.3; cooling: +0.3) |
| `spend` (low price, solar) | table setpoint + `spend_temp_offset` (default 1) | table setpoint + 0.3 (0.54 F), as `daytime_increasing` | setpoint + `spend_temp_offset` | as `daytime_increasing`: the room held 0.3 (0.54 F) warmer (cooling: cooler) |
| `reduce` (over the kWh goal) | lowest of the save and vacation temperature | same as the heater | same as `save` | same as `save` |

- A new state is applied at once. The run it starts only puts the offset on or takes it off (classic indoor mode): the room adjustment of the step rules comes in the other runs, so a state that switches often does not add the room difference again each time. On a heat pump a change into or out of `spend` is a full run instead: spend is a target shift there and lasts an hour or two.
- In indoor mode the setpoint is held at its value from before the state plus the offset, so the regulation does not work against the saving. If you change the setpoint by hand during a state, [manual mode](#manual-mode-changes-by-hand) starts: the offset is taken off, `save` and `spend` are ignored until it ends, `reduce` still lowers your setpoint. Nothing is learned during a state. When the state ends, regulation continues from the held setpoint.
- **Heat pumps (HVAC), `spend`** (since 1.6.0, classic and adaptive, indoor and table mode): no `spend_temp_offset`. Spend works as `daytime_increasing`: the room is held 0.3 C / 0.54 F warmer (table mode: the table setpoint 0.3 higher), cooling 0.3 cooler, and the line for heat -> `fan_only` rises with it, so the unit keeps heating in the cheap hours. Spend together with an increase is one shift, and `daytime_savings` win over both. The run at the start and at the end of spend is a full run, so the shift acts at once. When spend stops (a new state, the state expiring, or `daytime_savings` starting), the hold after an increase follows: no heat -> `fan_only` for `increase_hold_hours` from that moment (with adaptive it ends early as after an increase), and the setpoint comes down by the normal rules (table mode: the table value at once). A unit in `fan_only` at that moment gets no hold; the hold is kept in memory only (lost at an app restart). `controller: adaptive` does not run a heat pump in table mode (it stays classic).
- In indoor mode, vacation and open windows win over the states.
- A state is valid for the time ElectricalManagement gives with it (45 minutes by default). Without a new call in that time the device returns to `normal` by itself and logs an INFO message.
- The keys of an ElectricalManagement `climate:` entry work here too: `heater` (same as `climate`), `window_temp` (same as `window_sensor_temp`), `recipient` (same as `notify_receiver`) and `options: [vacation_keep_off]` (same as `vacation_keep_off: true`), and the table keys (`temperatures`, `target_heater_temp`, `save_temp`, ...). The energy keys (`consumptionSensor`, `pricedrop`, `max_continuous_hours`, ...) stay in ElectricalManagement.

For developers: ElectricalManagement uses `get_device(climate=None)` on the app, and on the device `set_power_state(state, valid_minutes, source)`, `power_state`, `in_daytime_saving()`, `heater`, `namespace`, `vacation_entity` and `daytime_savings`.

---
## Configuration reference

Types: *string*, *number* (integer or decimal), *bool* (`true` / `false`), *list*. "Entity" means an entity id string. Where a list is expected, a single value is accepted as a one-item list. Defaults marked C / F depend on the unit.

### App-level keys

In a one-device app all keys (app-level and device keys) go at the top level of the app.

| Key | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `module` | string | yes | | Always `climateCommander`. |
| `class` | string | yes | | Always `Climate`. |
| `HASS_namespace` | string | no | `default` | Home Assistant namespace. Also the default for each device's `namespace`. |
| `MQTT_namespace` | string | no | `mqtt` | MQTT namespace, used for `OutLuxMQTT` and `OutLuxMQTT_2`. |
| `weather_app` | string | no | `weather` | Name of the ad-Weather app. An ERROR is logged if it is not found. |
| `unit_of_measurement` | string | no | from sensors | `C` or `F`. Without it the unit is read from `outside_temperature`, then from the devices' `indoor_sensor_temp`. If no unit is found the app stops. An indoor sensor in the other unit logs a WARNING: mixed C / F sensors are not supported. |
| `json_path` | string | no | `<config>/persistent/Climate/` | Folder for `<app name>.json` (learned setpoints, HVAC fan mode, controller state). Must end with `/`. `<config>` is AppDaemon's config folder. The default folder is created, your own must exist. |
| `vacation` | entity | no | `input_boolean.vacation` if it exists | `input_boolean` that turns on vacation. |
| `notify_app` | string | no | none | Name of a notification app: `notify_mobiles`, or your own with a `send_notification(**kwargs)` method. Without it the Home Assistant `notify` service is used. See [Notifications](#notifications). |
| `notify_receiver` | list | no | none | Receivers of the notifications, for example `mobile_app_your_phone`. With `notify_mobiles`: the person labels in that app. One value or a list. Alias `recipient`. |
| `OutLux_sensor` | entity | no | none | Own outdoor lux sensor. |
| `OutLuxMQTT` | string | no | none | MQTT topic of an own outdoor lux sensor. |
| `OutLux_sensor_2` | entity | no | none | Second own outdoor lux sensor. |
| `OutLuxMQTT_2` | string | no | none | MQTT topic of a second own outdoor lux sensor. |
| `outside_temperature` | entity | no | none | Deprecated, configure it in ad-Weather. Outdoor temperature sensor. |
| `rain_sensor` | entity | no | none | Deprecated, configure it in ad-Weather. Rain sensor. |
| `anemometer` | entity | no | none | Deprecated, configure it in ad-Weather. Wind speed sensor. |
| `away_state` | entity | no | none | Deprecated, use `vacation`. Logs a WARNING. |
| `HVAC` | list | no | empty | Deprecated list style: device entries of type `hvac`. |
| `Heaters` | list | no | empty | Deprecated list style: device entries of type `heater`. |

### Device keys

In a one-device app these go at the top level. In the deprecated list style they go into each entry of `HVAC:` / `Heaters:`; keys marked "inherit" can also be set once at the app level.

| Key | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `climate` | entity | yes | | The `climate` entity to control. `heater` works as an alias. |
| `type` | string | no | `heater` | `heater` or `hvac`. Ignored in the list style (the list decides). |
| `namespace` | string | no | `HASS_namespace` | Namespace of all this device's entities. |
| `target_mode` | string | no | from the keys | `indoor` or `table`, see [How the setpoint is found](#how-the-setpoint-is-found). |
| `indoor_sensor_temp` | entity | indoor mode | none | Indoor temperature sensor. |
| `backup_indoor_sensor_temp` | entity | no | none | Used when the indoor sensor is unavailable or has not reported for an hour (`room_sensor_stale_minutes`). |
| `target_indoor_temp` | number | no | 22.7 C / 72.8 F | Indoor target. In table mode: the room temperature above which the setpoint is lowered. |
| `target_indoor_input` | entity | no | none | `input_number` for the indoor target. Overrides `target_indoor_temp`. |
| `temperatures` | list | no | empty | Table mode: the table entries, see [Table entry keys](#table-entry-keys). |
| `target_heater_temp` | number | no | `target_indoor_temp` | Table mode: heater setpoint at offset 0. |
| `target_heater_input` | entity | no | `target_indoor_input` if neither heater key is set | Table mode: `input_number` for the heater setpoint. |
| `save_temp_offset` | number | no | -0.3 in indoor mode, none in table mode | Indoor mode: added to the held setpoint in `save` and `reduce`. Table mode: rule 1 of the save temperature. |
| `save_temp` | number | no | none | Table mode: save temperature (the entry's `offset` is added). Indoor mode heater: an open window sets the lowest of `vacation_temp` and `save_temp`. |
| `spend_temp_offset` | number | no | 1 | Heaters only (indoor and table mode, also `controller: adaptive`): added in `spend` (subtracted when cooling). Not used by a heat pump (HVAC), where spend acts as `daytime_increasing`. Inherit. |
| `vacation` | entity | no | app-level `vacation` | Own vacation `input_boolean` for this device. |
| `vacation_temp` | number | no | indoor mode 16 C / 61 F; table mode none | Vacation setpoint. In table mode the entry's `offset` is added. Inherit. |
| `max_vacation_temp` | number | no | 30 C / 86 F | HVAC on vacation: cool above this (not with `vacation_keep_off`: the unit is off). Inherit. |
| `vacation_keep_off` | bool | no | `false` | Every mode: turn the climate off on vacation and on again at the end (heat pumps: no heat and no cooling; no frost protection), see [Vacation with the climate off](#vacation-with-the-climate-off). |
| `options` | list | no | empty | Flags. `vacation_keep_off` is the same as `vacation_keep_off: true` (ElectricalManagement style). `has_fireplace` (HVAC): heat to `fan_only` at once at target + 0.6, without lowering the setpoint first, see [Heat pump cycling](#heat-pump-cycling). Unknown names are ignored. |
| `interval_minutes` | number | no | 30 indoor, 15 table | Minutes between the periodic runs, 1 to 120. With `controller: adaptive` in indoor mode: the longest time without a run. |
| `min_run_gap_minutes` | number | no | 5 | Runs started by a sensor report or a person: at most one per this many minutes, 1 to 30. A report inside that time gets one run at its end. See [When a device runs](#when-a-device-runs). |
| `room_sensor_stale_minutes` | number | no | 60 | After this long without a report `indoor_sensor_temp` counts as unavailable, 5 to 1440. See [Sensors that report rarely](#sensors-that-report-rarely). |
| `backup_sensor_stale_minutes` | number | no | 60 with `adaptive` and `shadow`, no limit with `classic` | The same for `backup_indoor_sensor_temp`, 5 to 1440. |
| `window_sensor_stale_minutes` | number | no | 720 with `adaptive` and `shadow`, no limit with `classic` | The same for `window_sensor_temp`, 5 to 4320. |
| `increase_hold_hours` | number | no | 2 | No heat to `fan_only` for this many hours after a `daytime_increasing` period stops applying (at its `stop`, or when its `mode` or `presence` ends it or `daytime_savings` replace it; none for an HVAC in `fan_only` then), 0 to 12 (0: no hold). `controller: adaptive`: the same hold also after every `daytime_savings` start with the HVAC in heat. See [After an increase](#after-an-increase-increase_hold_hours). |
| `mode_app` | string | no | none | Name of the ModeManagement app. Only used by periods with a `mode`: its `current_mode` is read, so the house mode is known after a restart. See [House modes in periods](#house-modes-in-periods-mode). |
| `trend_hold_hours` | number | no | 2 | Indoor mode (classic): the setpoint is kept while the room reaches the target within this many hours at its trend, 0 to 12 (0: never kept). See [the step rules](#indoor-mode-keep-a-fixed-indoor-temperature). |
| `max_setpoint_drop` | number | no | 3 C / 5.4 F | HVAC in heat, indoor mode: lowest setpoint is `target_indoor_temp` minus this (at least the climate's `min_temp`). Above 0, at most 15. Also used by `controller: adaptive`. |
| `cold_start_deficit` | number | no | 2 C / 3.6 F | Indoor mode: when a vacation ends with the room at least this far below the target, the heating starts with the target plus the difference, see [Cold start after vacation](#cold-start-after-vacation). 0.5 to 10. Also used by `controller: adaptive`. |
| `window_sensor_temp` | entity | no | none | Temperature sensor in a window (sun). `window_temp` works as an alias. |
| `window_offset` | number | no | -3 | The window sensor lowers the setpoint when it is above `target_indoor_temp + window_offset` (with a room sensor only with the room near or above the target, see [The sun and the room](#the-sun-and-the-room)). With `controller: shadow` / `adaptive` only the starting value of the learned window level (default -3 C / -5.4 F when not set). |
| `windowsensors` | list | no | empty | Window / door `binary_sensor`s. `on` for 2 minutes counts as open. |
| `rain_level` | number | no | 3 | Rain at or above this raises the heating. Inherit. |
| `anemometer_speed` | number | no | 40 | Wind at or above this raises the heating and starts `boost`; screens open above it and do not close at or above it. Inherit. |
| `daytime_savings` | list | no | empty | Periods with a lower temperature, see [Periods](#periods-daytime-savings-daytime-increasing-silence). |
| `daytime_increasing` | list | no | empty | Indoor mode: periods with a higher temperature. |
| `silence` | list | no | empty | HVAC: periods with fan mode `Silence`. |
| `automate` | entity | no | none | `input_boolean`. While it is `off` the device does nothing. |
| `manual_control` | entity | no | none | `input_boolean` you create in Home Assistant. On while [manual mode](#manual-mode-changes-by-hand) keeps a change by hand; turn it off to end manual mode, on to start it. |
| `screening` | list | no | empty | Covers, see [Screening keys](#screening-keys). |
| `screening_temp` | number | no | 8 C / 47 F | Screens close only when the outdoor temperature is above this (not used in HVAC `cool`). Inherit. |
| `cloud_cover` | number | no | 90 | Screens close only while the cloud cover (percent, from the Weather app) is below this. Inherit. |
| `getting_cold` | number | no | 18 C / 65 F | "Window closed" (getting hot) notification only with the outdoor temperature above this. Not used by "Window open" since 1.5.0, see [Notifications](#notifications). Inherit. |
| `getting_hot_offset` | number | no | 10 | "Window closed" notification when the room is this much above the target. Inherit. |
| `notify_receiver` | list | no | app-level value | Receivers of this device's notifications. Alias `recipient`. Inherit. |
| `controller` | string | no | `classic` | `classic`, `shadow` or `adaptive`, see [Adaptive controller](#adaptive-controller-optional). |
| `diagnostic_sensor` | entity | no | none | Shadow / adaptive: sensor the app writes with the controller's terms, at most every 10 minutes while the setpoint and mode hold. |
| `window_offset_table` | list | no | none | Shadow / adaptive: starting values of the learned window level, see [Keys](#keys). |
| `internal_offset_table` | list | no | none | Shadow / adaptive: starting values of the climate's sensor minus the room. |
| `target_table` | list | no | none | Shadow / adaptive: indoor target by the 24-hour mean outdoor temperature. |
| `outdoor_gain` | number | no | not set | Shadow / adaptive: fixed outdoor feed-forward, 0 to 0.6. |
| `solar_gain` | number | no | 1.0 | Shadow / adaptive: factor on the sun term, 0 to 5. |
| `solar_max` | number | no | 3 C / 5.4 F | Shadow / adaptive: largest sun term. |
| `comfort_guard` | number | no | 1.5 C / 2.7 F | Shadow / adaptive: power-state offset dropped when the room is this far off target. |
| `recovery_hours` | number | no | 2 | Shadow / adaptive: the learned recovery push aims at the target within this many hours, 0.5 to 6. See [Learned hold, recovery and sun](#learned-hold-recovery-and-sun). |
| `room_smoothing_minutes` | number | no | 12 HVAC, 15 heater | Shadow / adaptive: time constant of the filtered room reading, 1 to 180. Larger reacts slower. |
| `sun_anticipation` | bool | no | `true` | Shadow / adaptive: a learned sun ahead holds an increase back. |
| `sun_entity` | entity | no | none | Shadow / adaptive: sun `elevation` / `azimuth` when AppDaemon has no latitude / longitude. |

### Screening keys

Each entry in `screening`:

| Key | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `screen` | entity | yes | | The `cover` entity. An entry without it is skipped with a WARNING. |
| `lux_close` | integer | no | 40000 | Close at or above this outdoor lux. |
| `lux_open` | integer | no | 15000 | Open below this outdoor lux. |
| `lux_open_media` | integer | no | 4000 | Open below this outdoor lux while a `mediaplayers` entity is `on`. |
| `windowsensors` | list | no | empty | Windows behind this screen. While one is `on`, the screen is neither closed nor opened. |
| `not_when_home` | list | no | empty | `person` entities. The screen does not close while one of them is `home`. |
| `mediaplayers` | list | no | empty | `media_player` or `switch` entities. Only the state `on` counts (not `playing`). |

The device keys `screening_temp`, `cloud_cover` and `anemometer_speed` also apply to the screens.

### Table entry keys

Each entry in `temperatures`:

| Key | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `out` | number | yes | | Outdoor temperature from which this entry applies (up to the next entry). |
| `offset` | number | no | none | Added to `target_heater_temp`. Also added to `save_temp` and `vacation_temp`. |
| `normal` | number | no | none | Absolute setpoint, used when the entry has no `offset`. |
| `save` | number | no | none | Absolute save temperature, used when neither `save_temp_offset` nor `save_temp` is set. |
| `vacation` | number | no | none | Absolute vacation temperature, used when `vacation_temp` is not set. |

Other keys in an entry are accepted and ignored. Only `out` is checked by the validation.

### Period keys

Each entry in `daytime_savings`, `daytime_increasing` and `silence`:

| Key | Type | Required | Default | Meaning |
|---|---|---|---|---|
| `start` | string | yes (except `daytime_savings` with only `presence`, and entries with a `mode`) | | Start time, quoted, for example `'10:00:00'`. |
| `stop` | string | yes (same) | | Stop time, quoted. |
| `presence` | list | no | none | `person` entities, see [Periods](#periods-daytime-savings-daytime-increasing-silence). |
| `mode` | string or list | no | none | `daytime_savings` / `daytime_increasing` only: the house mode(s) the entry applies in. With a `mode`, `start` and `stop` are optional. See [House modes in periods](#house-modes-in-periods-mode). |

---
## Full example configurations

**HVAC with screens, periods and notifications:**

```yaml
climate_living_room:
  module: climateCommander
  class: Climate
  climate: climate.living_room
  type: hvac
  json_path: /conf/persistent/Climate/
  vacation: input_boolean.vacation
  automate: input_boolean.automate_climate
  indoor_sensor_temp: sensor.living_room_temperature
  backup_indoor_sensor_temp: sensor.living_room_heat_pump_temperature
  target_indoor_temp: 22.7
  window_sensor_temp: sensor.living_room_window_temperature
  window_offset: -3
  vacation_temp: 16
  max_vacation_temp: 30
  screening_temp: 8
  cloud_cover: 80
  getting_cold: 18
  rain_level: 3
  anemometer_speed: 40
  notify_receiver:
    - mobile_app_your_phone
  windowsensors:
    - binary_sensor.living_room_window
  daytime_savings:
    - start: '10:00:00'
      stop: '14:00:00'
      presence:
        - person.resident_1
        - person.resident_2
  silence:
    - start: '21:00:00'
      stop: '07:00:00'
      presence:
        - person.resident_1
  screening:
    - screen: cover.living_room_screen
      lux_close: 40000
      lux_open: 15000
      lux_open_media: 4000
      not_when_home:
        - person.resident_2
      mediaplayers:
        - switch.projector
        - media_player.living_room_tv
      windowsensors:
        - binary_sensor.living_room_door
```

**Floor heater in table mode with save, vacation and an input for the heater target:**

```yaml
heater_bathroom:
  module: climateCommander
  class: Climate
  climate: climate.bathroom_floor
  type: heater
  vacation: input_boolean.vacation
  indoor_sensor_temp: sensor.bathroom_temperature
  target_indoor_temp: 24.2
  target_heater_input: input_number.bathroom_floor_target
  target_heater_temp: 28
  save_temp_offset: -0.5
  vacation_temp: 13
  vacation_keep_off: false
  windowsensors:
    - binary_sensor.bathroom_window
  daytime_savings:
    - start: '09:00:00'
      stop: '15:00:00'
  temperatures:
    - out: -6
      offset: 3
    - out: 3
      offset: 1
    - out: 7
      offset: 0
    - out: 15
      offset: -3
```

**Deprecated list style with app-level keys inherited by every device:**

```yaml
climate_control:
  module: climateCommander
  class: Climate
  json_path: /conf/persistent/Climate/
  vacation: input_boolean.vacation
  vacation_temp: 16
  cloud_cover: 85
  notify_receiver:
    - mobile_app_your_phone
  HVAC:
    - climate: climate.living_room
      indoor_sensor_temp: sensor.living_room_temperature
      target_indoor_temp: 22.5
      screening:
        - screen: cover.living_room_screen
  Heaters:
    - climate: climate.office_panel_heater
      indoor_sensor_temp: sensor.office_temperature
      target_indoor_temp: 21
      cloud_cover: 70
```

---
## Validation

The configuration is checked with pydantic models (`AppConfig` and `DeviceConfig` in `cc_config.py`) when the app starts.

- A value of the wrong type logs an ERROR naming the key, for example:  
  `climate.bathroom_floor: invalid configuration, device skipped: window_offset: Input should be a valid number, unable to parse string as a number`  
  A table entry without `out` gives `temperatures.0.out: Field required`.
- An invalid **device** key skips that device. In a one-device app the app then runs without a device.
- An invalid **app-level** key (`HASS_namespace`, `MQTT_namespace`, `weather_app`, `json_path`, `vacation`, the lux and deprecated sensor keys, `HVAC`, `Heaters`, ...) stops the app: `Invalid configuration for <app>, app not started: ...`.
- In the list style, an inherited app-level key (`vacation_temp`, `cloud_cover`, ...) is checked per device, so a wrong value skips every device that inherits it.
- A single value where a list is expected is accepted as a one-item list (`windowsensors`, `temperatures`, `daytime_savings`, `daytime_increasing`, `silence`, `screening`, `options`, `presence`, and the screen keys `windowsensors`, `not_when_home`, `mediaplayers`). This includes `notify_receiver`.
- Unknown keys are ignored without a message. Check the spelling of a key that seems to have no effect.
- Table entries: only `out` is checked; `offset`, `normal`, `save` and `vacation` are used as written.
- `automate` must be an entity id; `true` / `false` are accepted but ignored.
- A `target_mode` other than `indoor` or `table` is ignored, and the mode is chosen from the keys.
- `interval_minutes` must be 1 to 120, `min_run_gap_minutes` 1 to 30, `room_sensor_stale_minutes` and `backup_sensor_stale_minutes` 5 to 1440, `window_sensor_stale_minutes` 5 to 4320, `window_trigger_delta` 0 to 20 or `true` / `false`, `trend_hold_hours` 0 to 12, `increase_hold_hours` 0 to 12, `max_setpoint_drop` above 0 and at most 15, `cold_start_deficit` 0.5 to 10 (in the unit of the device: in F at most 10 F). Flags go in `options` (`options: [has_fireplace]`); `has_fireplace: true` as its own key is an unknown key and is ignored.
- The [adaptive controller keys](#keys) are checked strictly: `controller` must be `classic`, `shadow` or `adaptive`; `outdoor_gain` 0 to 0.6, `solar_gain` 0 to 5, `solar_max` and `comfort_guard` above 0; `diagnostic_sensor` must look like an entity id; table entries may only have their documented keys, offsets between -30 and 30, no `out` twice, and `target_table` entries exactly one of `target` / `offset`.

---
## Notifications

- Notifications go to `notify_receiver` (or `recipient`).
- Without `notify_app` the Home Assistant service `notify/<receiver>` is called for each receiver, with a title and a message. Without receivers nothing is sent.
- With `notify_app` your app's `send_notification(message=..., message_title=..., message_recipient=..., also_if_not_home=False, data={'tag': ...}, wait_until_home=True, max_wait_hours=...)` is called, for "Room sensor silent" also with `deliver='daytime'`. If the app is not found, a WARNING is logged and no notifications are sent. A message that no longer applies is cleared with `message='clear_notification'`, the same tag and `also_if_not_home=True`. Your own app must accept all these keys (`**kwargs`) and pass `data` and the clear on to the Companion app (`notify_mobiles` does); it may ignore `deliver`, `wait_until_home` and `max_wait_hours`.
- **With the `notify_mobiles` app from [Pythm_AppdaemonApps](https://github.com/Pythm/Pythm_AppdaemonApps)** set `notify_app: notify_mobiles` (the name of your `notify_mobiles` app in `apps.yaml`). Then `notify_receiver` is a list of the **person labels** you defined under `recipients` in `notify_mobiles` (for example `[Me]`), not phone service names such as `mobile_app_...`. A label that does not exist there receives nothing. Without `notify_receiver`, nobody is notified. A recipient that has a `tracker` only receives while the tracker is `home`. A recipient without `tracker` counts as home and gets every message without waiting for them to come home.

  ```yaml
  heater_bathroom:
    module: climateCommander
    class: Climate
    dependencies:
      - weather
      - notify_mobiles
    climate: climate.bathroom_floor
    type: heater
    indoor_sensor_temp: sensor.bathroom_temperature
    target_indoor_temp: 22
    windowsensors:
      - binary_sensor.bathroom_window
    notify_app: notify_mobiles
    notify_receiver:
      - Me                       # a person label in notify_mobiles
  ```

  Only list apps under `dependencies` that exist in your configuration. Otherwise this app does not start, and there may be no error in the log.
- **Waiting until you are home needs `notify_mobiles` 0.4.0 or newer.** A message for a recipient who is away is then kept and sent when they come home: "Window open" and "Window closed" for up to 24 hours, "Room sensor silent" with no limit, and only in the daytime (from `daytime_start` in `notify_mobiles`, see [Set up: hold messages at night](https://github.com/Pythm/Pythm_AppdaemonApps#set-up-hold-messages-at-night)). A message that no longer applies before that is removed and never sent. An older `notify_mobiles` ignores this: who is away gets nothing. Without `notify_app` everything is sent at once, home or not.
- **"Window open"**: sent once per opening, the first time all of these hold: a window has been open for 15 minutes, the room is more than 0.3 (0.54 F) below the target, and the room has fallen at least 0.5 (0.9 F) since the window opened. So the message comes at the lower of target - 0.3 and the room at opening - 0.5. Example, target 23: opened at 22.6, the message comes at 22.1; opened at 24.0, below 22.7. A window that is already open when the app starts counts from its last change, with the first room value the app sees as the value at opening. The target is `target_indoor_temp`, 0.5 lower during `daytime_savings` (classic and `shadow`); with `adaptive` it is the controller's effective target of the last run (with the savings, increase, wind and rain shifts). The room is the indoor sensor (adaptive: the filtered value of the last run, or a new report). Table-mode heaters also compare with `target_indoor_temp`. It is sent again only after all windows were closed and one is opened again. The outdoor temperature and `getting_cold` play no part. Message: `Window near <name> is open and the inside temperature is <temp>°, target <target>°`. It is removed from the phone when all windows are closed.
- **"Window closed"**: sent once after all windows are closed, the first time the room is at or above the target plus `getting_hot_offset` (default 10) and the outdoor temperature is above `getting_cold`. Message: `No Window near <name> is open and it is getting hot inside! <temp>°`. It is removed from the phone when a window is opened, or when the room is more than 0.5 (0.9 F) below that line.
- **Removed from the phone** works for the Companion app (`mobile_app_...`) only, also after a restart of the app. On iOS the Companion app must have been used recently.
- **"Room sensor silent"** (since 1.6.0): sent once when `indoor_sensor_temp` has been unavailable or has not reported for 6 hours (or `room_sensor_stale_minutes`, if that is longer), with a WARNING in the log. When the sensor reports again the notification is removed from the phone (no second message), and a later dropout gives a new one. A restart of Home Assistant can give the sensor a new report time, and the 6 hours then start again. Checked in each device run, at any time of the day; not while `automate` is off. Message: `The room sensor <sensor> for <name> has not reported for 6 hours.`, plus the backup sensor when it is in use. Get it for a sensor that is fine? It only reports on change: set `room_sensor_stale_minutes`, see [Sensors that report rarely](#sensors-that-report-rarely).
- The window conditions are checked in each device run and, while a window is open, on each report of the room sensor in use.
- Before 1.5.0 "Window open" needed both the outdoor and the indoor temperature below `getting_cold` (default 18). A heated room seldom falls that low with a window open, so it was in practice never sent.

---
## Troubleshooting

Messages in the AppDaemon log, and what they mean:

| Level | Message | Meaning and fix |
|---|---|---|
| ERROR | `Invalid configuration for <app>, app not started: <key>: <problem>` | An app-level key has the wrong type. Fix the named key. |
| ERROR | `<climate>: invalid configuration, device skipped: <key>: <problem>` | A device key has the wrong type. Fix the named key. |
| ERROR | `Weather app 'weather' not found. ClimateCommander needs https://github.com/Pythm/ad-Weather ...` | Install ad-Weather, or set `weather_app` to its app name. Without it table mode never starts (unless the deprecated `outside_temperature` is set) and screens get no lux from it. |
| WARNING | `Could not find unit of measurement. Please configure 'unit_of_measurement' with C or F. Aborting <app> setup` | No `unit_of_measurement`, and no `indoor_sensor_temp` (or `outside_temperature`) with a unit. Set `unit_of_measurement`. The app does nothing until fixed. |
| WARNING | `Configuring several devices with 'HVAC:' / 'Heaters:' lists in one app is deprecated. ...` | Still works. Move to one app per device when convenient. |
| WARNING | `'outside_temperature' is deprecated. ...` (also `rain_sensor`, `anemometer`) | Still works. Configure the sensor in ad-Weather and remove it here. |
| WARNING | `Please change 'away_state' to 'vacation' in your configuration. ...` | Rename the key. |
| WARNING | `Unknown type '<type>' for <climate>. Use 'heater' or 'hvac'. Using 'heater'.` | Fix `type`. |
| WARNING | `Skipping device without 'climate': {...}` | A list entry has neither `climate` nor `heater`. |
| WARNING | `Notify app '<name>' not found. No notifications.` | Check `notify_app` against the name of your notification app. |
| WARNING | `<climate>: window sensor <entity> has no last_changed. Does it exist?` | The window sensor id is wrong or the entity is missing. |
| WARNING | `<climate>: screening entry without 'screen' is skipped: {...}` | Add `screen:` to the entry. |
| WARNING | `<climate>: the entity does not exist in namespace '<ns>'. Nothing is controlled until it exists. Check 'climate'.` | The `climate` id is wrong or the integration is gone. Logged once, not every run. |
| INFO | `<climate>: the entity is unavailable. Waiting for it to come back.` / `... is back (<state>).` | Logged once per outage. |
| WARNING | `Could not read <path>: <error>. Starting with empty data.` | The JSON file is damaged or unreadable. Learning starts again. |
| WARNING | `Could not create <path>: <error>. Set 'json_path' to a folder the app can write to.` | The default folder in AppDaemon's config folder could not be made. The app runs, but forgets what it learned at a restart. |
| WARNING | `Could not write <path>: <error>` | The `json_path` folder does not exist, is not writable, or the path does not end with `/`. The old file is left untouched. |
| WARNING | `Unregistered AC state: <state>. <name>. Will not automate` | The HVAC unit is in a mode such as `auto`, `dry` or `heat_cool`. The app only handles `heat`, `cool` and `fan_only`. Logged in every run. |
| WARNING | `<climate>: unknown power state '<state>' from <source>.` | ElectricalManagement sent a state other than `normal`, `save`, `spend` or `reduce`. Check the versions. |
| INFO | `<climate>: indoor temp is None. Aborting setting new temperature` | HVAC without a usable indoor temperature. Check `indoor_sensor_temp` and the backup. |
| INFO | `<climate>: power state '<state>' expired, back to normal.` | ElectricalManagement did not renew the state in time. |
| INFO | `<input> is not a valid number. Using <value>.` | `target_indoor_input` has no number at startup; `target_indoor_temp` is used until it has. |
| INFO | `Learned data for <climate> copied from <file>.` | First start of a one-device app: learned data was taken from the old app's JSON file. It is removed from the old file once that app is no longer configured, see [One app per device](#one-app-per-device). |
| WARNING | `<app>: no outdoor temperature has arrived since startup. ...` | 30 minutes after startup no outdoor temperature from the Weather app (or `outside_temperature`). Indoor mode uses 10 and learns nothing, table mode waits. Check that ad-Weather runs and sends `temp`. |
| WARNING | `<sensor> reports in <F/C>, but <app> runs in <C/F>. Mixed Celsius / Fahrenheit sensors are not supported.` | An indoor sensor uses another unit than the app. Use sensors in one unit. |
| DEBUG | `<climate>: waiting for the outdoor temperature from the Weather app.` | Table mode has no outdoor temperature yet. |
| WARNING | `<climate>: no fresh room sensor: using the climate's own sensor minus the learned offset (<x>). Integral frozen, no mode changes, no learning.` | Adaptive / shadow: the room sensor (and backup) is unavailable or silent for an hour. The room is estimated until it is back. Check the sensor's battery or connection. If the sensor is fine and only reports rarely, set `room_sensor_stale_minutes`, see [Sensors that report rarely](#sensors-that-report-rarely). |
| WARNING | `<climate>: no fresh room sensor and no usable internal-sensor offset: open loop (feed-forward only). internal_offset_table gives an estimate.` | Adaptive / shadow: no room sensor and nothing learned yet about the climate's own sensor. Fix the sensor, or add `internal_offset_table`. |
| WARNING | `<climate>: period time '<time>' not understood. The period starts and stops at the next run.` | The timer for a `daytime_savings` / `daytime_increasing` time could not be set. Check the time in the YAML. The period still works, but acts at the next run instead of 5 seconds after its time. |
| INFO | `<climate>: no report from <sensor> for <x> min. Using the backup <backup>.` / `... <sensor> is in use again.` | The indoor sensor went past `room_sensor_stale_minutes` (or is unavailable), and later reported again. Often, with a sensor that is fine: raise `room_sensor_stale_minutes`. |
| WARNING | `<climate>: <sensor> has not reported for <x> hours. Check its battery or connection.` | Sent as a notification too, see [Notifications](#notifications). |
| INFO | `<climate>: room sensor back (primary).` | The estimate or open loop has ended. |
| INFO | `<climate>: comfort guard: room <x>, target <y>, '<state>' offset dropped until the state changes.` | Adaptive: the room got `comfort_guard` too cold (save / reduce) or too warm (spend). Raise `comfort_guard` if this happens too often. |
| INFO | `<climate>: setpoint changed by hand to <x>: followed.` | Adaptive: the setpoint changed within 2 minutes after the controller's own command (not counted as manual mode) or at the first run after manual mode; the controller continues from it. |
| INFO | `<climate>: manual mode: ... by hand, held until <day> 04:00 (or the end of the savings then).` / `manual mode ended (<reason>).` | A change by hand is kept until then, see [Manual mode](#manual-mode-changes-by-hand). If nobody changed it, look for an automation, scene or thermostat schedule that does. |
| INFO | `<climate>: manual_control turned on, but the climate is under its window, vacation, away or off rule now (or automate is off): no manual mode.` | `manual_control` was turned on when manual mode cannot start; it is turned off again. |
| INFO | `<climate>: vacation ended, turned on again in <mode> (it was kept off on vacation).` | `vacation_keep_off`: the climate the app turned off is turned on (`heat` for a heater, `fan_only` for a heat pump), see [Vacation with the climate off](#vacation-with-the-climate-off). |
| WARNING | `<climate>: turned on after the vacation, but still off after 10 min. Left off: turn it on by hand.` | The climate did not report another state than `off` after the turn-on. Turn it on by hand; the next run controls it again. |
| WARNING | `<climate>: manual_control <entity> does not exist. Create it as a helper (input_boolean) in Home Assistant.` | Create the helper, or fix the id. Manual mode works without it. |
| INFO | `<climate>: adaptive state from another version or unit is ignored (learned models start empty).` | The `"adaptive"` entry in the JSON was saved in another unit or format. Learning starts again. |
| INFO | `<climate>: <keys> only work with controller 'shadow' or 'adaptive'. Ignored with the classic controller.` | Remove the keys, or set `controller`. |
| INFO | `<climate>: controller '<c>' is for indoor mode on HVAC ... the classic controller is used.` | An HVAC in table mode keeps the classic controller. |
| WARNING | `<climate>: window_offset_table needs window_sensor_temp. The table is not used.` | Add `window_sensor_temp`, or remove the table. |
| WARNING | `<climate>: internal_offset_table is set, but the climate reports no current_temperature (yet). ...` | The climate has no own temperature (or it was not there at startup). The table only works when it reports one. |
| any | `<climate>: [shadow] ...` | The same messages from a device in `shadow`: nothing was changed. |
| DEBUG | `<climate>: shadow heat src primary R ... sp_ctrl ... send ... hold ... classic ...` | One line per run in `shadow` / `adaptive` with `log_level: DEBUG`, see [Start with shadow](#start-with-shadow). |

**Nothing happens, and nothing is logged:**
- The `automate` entity is `off`.
- Manual mode keeps a change by hand (logged once when it starts, see [Manual mode](#manual-mode-changes-by-hand)).
- A heater in indoor mode has no indoor temperature, or the climate has no `temperature` attribute.
- A heater (table mode, and indoor mode since 1.6.0), or an HVAC unit, is `off`. The app does not turn it on (except when vacation ends: a table heater, and a climate the app turned off itself with `vacation_keep_off`).
- A cover has been moved by hand, or has no `current_position`.

---
## Notes on deliberate behaviour

These are intended. Please do not report them as bugs.

- Manual mode is always on: any change of the setpoint or HVAC mode that ClimateCommander did not send (also by an automation or a thermostat schedule) is kept until the next morning. A climate turned off by hand gets no frost protection.
- Indoor mode: small drops are rounded to -0.5 after 30 minutes, small rises wait 30 minutes (deliberate asymmetry).
- Indoor mode: the extra -1 when the setpoint has been 4 or more below the target for 4 hours.
- Cooling setpoints are not learned (they would mix with the heating data).
- Indoor mode: a learned setpoint is approached by at most 0.5 per run, not jumped to (or by the adjustment, if that is larger). All other setpoint moves are sent at once, see [the step rules](#indoor-mode-keep-a-fixed-indoor-temperature).
- Indoor mode: after a vacation the start setpoint can be up to 6 C above the target (the climate's `max_temp` at most) until the room is within 1 C of the target. That is the [cold start](#cold-start-after-vacation), not a fault.
- `vacation_keep_off`: only a climate the app turned off during the vacation is turned on at the end (in table mode any heater that is `off`). A climate turned off by hand before the vacation stays off, but a restart of Home Assistant, AppDaemon or the app during the vacation can make the app turn it on at the end. A restart of the app after the vacation ended, before the climate reported that it is on, leaves it off. While it is off there is no frost protection, and a heat pump does not cool. See [Vacation with the climate off](#vacation-with-the-climate-off).
- HVAC without `has_fireplace`: at target + 0.6 the setpoint is lowered first; `fan_only` only at the lowest setpoint or while the room still rises (not seen on a sensor that reports less often than about every 20 minutes, see [Sensors that report rarely](#sensors-that-report-rarely)). HVAC: nothing is learned within 2 hours of a mode change.
- Adaptive: in heat an increase goes +0.5 per 12 minutes (+1.0 once at a period start or end); the integral does not grow while the room rises; the heat to `fan_only` rise is judged over 30 minutes of reports. A slower morning in the first week is the recovery push still learning (`learning` on the diagnostic sensor).
- Adaptive, heat: the room is held in the band target - 0.3 to the target, so it often sits a little below the target; that is the aim, not an error. Above the target the setpoint steps down once per room report. An HVAC goes back to heat at target - 0.3 at the latest, whatever the sun term says. After a `daytime_savings` start an HVAC stays in heat for `increase_hold_hours` (the room comes down slowly instead of in `fan_only`).
- "Window open" comes once per opening, after 15 minutes, when the room is 0.3 below the target and has fallen 0.5 since the opening, also on a mild day. Close all windows to re-arm it.
- The "no cooling when it is cold outside" rule (`fan_only` to cool only with the outdoor temperature above `target_indoor_temp - 4`) applies with and without `has_fireplace`.
- Learned setpoints are only updated in normal operation (not on vacation, with open windows, during daytime savings / increasing, or in an ElectricalManagement state).
- Table mode: open windows and `reduce` use the **lowest** of the save and vacation temperature.
- Classic, shadow and table mode do not run on sensor reports; only `adaptive` in indoor mode does, see [When a device runs](#when-a-device-runs).
- Table mode: an entry applies from its `out` value and up.
- In cooling, rain and wind make the app cool less (same direction as in heating).
- With two own lux sensors the highest fresh value is used. In the Weather app the lowest temperature and the highest lux are used.
- `input_boolean.vacation` is the default vacation switch only if it exists (a convention shared with ElectricalManagement and ModeManagement).
- Fixed values in the rules (steps of 0.3 / 0.5 / 1, the fallback 10, `getting_hot_offset` 10, 400 lux, the target + 4 of the fast way back) are not converted for Fahrenheit; only the defaults in the tables above are, the 0.2 C per hour rise limit before `fan_only` (0.36 F), the 0.3 line back to heat, the period shifts (`daytime_increasing` / heat-pump `spend` 0.54 F, `daytime_savings` 0.9 F), the "Window open" steps and the cold start values (their F values are given where they are described).
- In table mode without a room value (no `indoor_sensor_temp`, or it and its backup unavailable), nothing lowers the setpoint for a room above `target_indoor_temp`: the climate's own `current_temperature` (on a floor heater often the floor temperature) is not compared with it. Set `indoor_sensor_temp` if the room must not get too warm.
- The rules above (the asymmetry, the extra -1, the learned setpoints) belong to the classic controller. The adaptive controller's own deliberate choices are listed in [What differs from classic](#what-differs-from-classic).

---
## 📌 License  

[MIT License](https://github.com/Pythm/ad-ClimateCommander/blob/main/LICENSE)

---
## 🙋 Contributing  

- Found a bug? Open an issue or submit a PR!  
- Want to add a feature? Discuss in the [GitHub Discussions](https://github.com/Pythm/ad-ClimateCommander/discussions).

---
**Climate Commander by [Pythm](https://github.com/Pythm)**  
[GitHub](https://github.com/Pythm/ad-ClimateCommander)
