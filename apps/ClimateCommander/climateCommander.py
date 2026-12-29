""" ClimateCommander by Pythm
    Control your climate entities (heaters and HVAC) and your screening covers based on weather
    and indoor sensors, optionally with save/spend states from ElectricalManagement.

    One app per climate entity (top-level `climate:` key) is the recommended setup. The older
    style with `HVAC:` / `Heaters:` lists in one app still works but is deprecated.

    @Pythm / https://github.com/Pythm
"""

__version__ = "1.6.0"

from appdaemon import adbase as ad
import datetime
import glob
import json
import os

from pydantic import ValidationError

from weather_data import OutdoorWeather
from cc_devices import Heater, Aircondition, Notify_Mobiles, to_float
from cc_config import AppConfig, DeviceConfig, APP_LEVEL_KEYS, UNIT_DEFAULTS, format_errors

OUT_TEMP_WARN_S = 1800   # one WARNING when no outdoor temperature has arrived this long after startup


def _holds_keys(new, old) -> bool:
    """ True when every key of old (at every dict level) is also in new: the old JSON entry was copied into new,
        which may have learned on since. """
    if not isinstance(old, dict):
        return True
    if not isinstance(new, dict):
        return False
    return all(key in new and _holds_keys(new[key], value) for key, value in old.items())


class WeatherState:
    """ Outdoor values for all devices in one app. Replaces the module globals used before 1.4.0,
        which were shared by every ClimateCommander app in the same AppDaemon. """

    def __init__(self):
        self.out_temp:float = 10.0
        self.out_temp_known:bool = False
        self.rain:float = 0.0
        self.wind:float = 0.0
        self.lux:float = 0.0
        self.cloud_cover:float = 0


class JsonStore:
    """ The app's JSON file, read once at startup and written when learned data changes. """

    def __init__(self, ADapi, path:str):
        self.ADapi = ADapi
        self.path = path
        self.data:dict = {}
        try:
            with open(path, 'r') as f:
                self.data = json.load(f)
        except FileNotFoundError:
            self.data = {}
        except (OSError, ValueError) as e:
            self.ADapi.log(f"Could not read {path}: {e}. Starting with empty data.", level = 'WARNING')
            self.data = {}

    def device(self, entity:str) -> dict:
        return self.data.setdefault(entity, {"data" : {}})

    def has_device(self, entity:str) -> bool:
        return entity in self.data

    def save(self) -> None:
        tmp = self.path + '.tmp'
        try:
            # Write to a temporary file and replace: a crash while writing cannot leave a half-written JSON
            with open(tmp, 'w') as f:
                json.dump(self.data, f, indent = 4)
            os.replace(tmp, self.path)
        except OSError as e:
            self.ADapi.log(f"Could not write {self.path}: {e}", level = 'WARNING')


class _WeatherApi:
    """ OutdoorWeather (weather_data.py, shared with Lightwand) calls ADAPI methods plus
        get_plugin_api on the object it gets. An ADBase app has the latter on itself. """

    def __init__(self, app):
        self._app = app

    def __getattr__(self, name):
        return getattr(self._app.ADapi, name)

    def get_plugin_api(self, name):
        return self._app.get_plugin_api(name)


class Climate(ad.ADBase):

    def initialize(self):
        self.ADapi = self.get_ad_api()
        self.devices:list = []
        self.store = None

            # Validated configuration (cc_config.py)
        try:
            self.cc_model = AppConfig.model_validate(dict(self.args))
        except ValidationError as e:
            self.ADapi.log(f"Invalid configuration for {self.name}, app not started: {format_errors(e)}", level = 'ERROR')
            return
        cfg = self.cc_model

            # Namespaces for HASS and MQTT
        self.HASS_namespace = cfg.HASS_namespace
        MQTT_namespace = cfg.MQTT_namespace

            # Set up your own notification app
        name_of_notify_app = cfg.notify_app
        if name_of_notify_app is not None:
            self.notify_app = self.ADapi.get_app(name_of_notify_app)
            if self.notify_app is None:
                self.ADapi.log(f"Notify app '{name_of_notify_app}' not found. No notifications.", level = 'WARNING')
        else:
            self.notify_app = Notify_Mobiles(self.ADapi, self.HASS_namespace)

            # Default vacation state for saving purposes
        if cfg.away_state is not None:
            vacation_state = cfg.away_state
            self.ADapi.log("Please change 'away_state' to 'vacation' in your configuration. This option will be removed in an upcoming release.", level = 'WARNING')
        elif 'vacation' in cfg.model_fields_set:
            vacation_state = cfg.vacation
        else:
            vacation_state = None
            # Convention shared with ElectricalManagement and ModeManagement: used only if it exists
            if self.ADapi.entity_exists('input_boolean.vacation', namespace = self.HASS_namespace):
                vacation_state = 'input_boolean.vacation'

        self.weather = WeatherState()

            # Weather app. Outdoor temperature, rain, wind and lux are published by the
            # Weather app (https://github.com/Pythm/ad-Weather) in the WEATHER_CHANGE event.
        weather_app_name = cfg.weather_app
        weather_app = self.ADapi.get_app(weather_app_name)
        if weather_app is None:
            self.ADapi.log(
                f"Weather app '{weather_app_name}' not found. ClimateCommander needs "
                "https://github.com/Pythm/ad-Weather for outdoor temperature, rain, wind and lux. "
                "Set 'weather_app' if your Weather app has another name.",
                level = 'ERROR'
            )

            # Weather sensors. Deprecated: configure them in the Weather app.
        for deprecated in ('outside_temperature', 'rain_sensor', 'anemometer'):
            if getattr(cfg, deprecated) is not None:
                self.ADapi.log(
                    f"'{deprecated}' is deprecated. Configure it in the Weather app instead. "
                    "It still works and takes priority while it reports.",
                    level = 'WARNING'
                )
        self.outside_temperature = cfg.outside_temperature
        self.rain_sensor = cfg.rain_sensor
        self.anemometer = cfg.anemometer
        now = self.ADapi.datetime(aware=True)

        self.out_temp_last_update = now - datetime.timedelta(minutes = 21)
        if self.outside_temperature:
            self.ADapi.listen_state(self._outsideTemperatureUpdated, self.outside_temperature,
                namespace = self.HASS_namespace
            )
            value = to_float(self.ADapi.get_state(self.outside_temperature, namespace = self.HASS_namespace))
            if value is not None:
                self.weather.out_temp = value
                self.weather.out_temp_known = True

        self.rain_last_update = now - datetime.timedelta(minutes = 21)
        if self.rain_sensor:
            self.ADapi.listen_state(self._rainSensorUpdated, self.rain_sensor,
                namespace = self.HASS_namespace
            )
            self.weather.rain = to_float(self.ADapi.get_state(self.rain_sensor, namespace = self.HASS_namespace)) or 0.0

        self.wind_last_update = now - datetime.timedelta(minutes = 21)
        if self.anemometer:
            self.ADapi.listen_state(self._anemometerUpdated, self.anemometer,
                namespace = self.HASS_namespace
            )
            self.weather.wind = to_float(self.ADapi.get_state(self.anemometer, namespace = self.HASS_namespace)) or 0.0

            # Outdoor lux for screen control. Own lux sensors are optional, without them (or while
            # they are silent for 20 minutes) the lux from the Weather app is used.
        self.weather_lux = OutdoorWeather(
            api = _WeatherApi(self),
            on_change = self._out_lux_changed,
            HASS_namespace = self.HASS_namespace,
            MQTT_namespace = MQTT_namespace,
            lux_sensor = cfg.OutLux_sensor,
            lux_sensor_mqtt = cfg.OutLuxMQTT,
            lux_sensor_2 = cfg.OutLux_sensor_2,
            lux_sensor_2_mqtt = cfg.OutLuxMQTT_2,
            min_react_minutes = 0,
        )
        self.weather.lux = self.weather_lux.out_lux

        self.ADapi.listen_event(self.weather_event, 'WEATHER_CHANGE',
            namespace = self.HASS_namespace
        )
        self.ADapi.run_in(self._check_out_temp, OUT_TEMP_WARN_S)

            # Devices: one device per app (recommended) or the old lists
        single = self.args.get('climate') or self.args.get('heater')
        raw_devices = []
        if single:
            kind = str(self.args.get('type') or 'heater').lower()
            if kind not in ('heater', 'hvac'):
                self.ADapi.log(f"Unknown type '{kind}' for {single}. Use 'heater' or 'hvac'. Using 'heater'.", level = 'WARNING')
                kind = 'heater'
            raw_devices.append((kind, dict(self.args)))
        else:
            raw_devices += [('hvac', ac) for ac in cfg.HVAC]
            raw_devices += [('heater', h) for h in cfg.Heaters]
            if raw_devices:
                self.ADapi.log(
                    "Configuring several devices with 'HVAC:' / 'Heaters:' lists in one app is deprecated. "
                    "Give each climate entity its own app with 'climate:' and 'type:' (see the README, "
                    "'One app per device'). The lists still work.",
                    level = 'WARNING'
                )

        unit = self._find_unit(raw_devices)
        if unit in UNIT_DEFAULTS:
            self.defaults = UNIT_DEFAULTS[unit]
        else:
            self.ADapi.log(
                "Could not find unit of measurement. Please configure 'unit_of_measurement' with C or F.\n"
                f"Aborting {self.name} setup",
                level = 'WARNING'
            )
            return
        self._warn_mixed_units(raw_devices, unit)

            # Persistent storage for learned setpoints and fan mode
        json_path = cfg.json_path
        if json_path is None:
            json_path = self._default_json_path()
        self.store = JsonStore(self.ADapi, json_path + str(self.name) + '.json')
        changed = False
        for kind, raw in raw_devices:
            entity = raw.get('climate') or raw.get('heater')
            if entity and not self.store.has_device(entity):
                if single:
                    self._migrate_device_data(entity)
                self.store.device(entity)
                changed = True
        if changed:
            self.store.save()
        self._remove_moved_data(json_path,
            [raw.get('climate') or raw.get('heater') for kind, raw in raw_devices])

        for kind, raw in raw_devices:
            cfg = self._device_cfg(raw, kind, vacation_state)
            if cfg is None:
                continue
            device_class = Aircondition if kind == 'hvac' else Heater
            self.devices.append(device_class(self, cfg))

            # The Weather app only sends on change. Start from its last values instead of waiting.
        last_sent = getattr(weather_app, 'last_sent', None) if weather_app is not None else None
        if isinstance(last_sent, dict):
            self.weather_event('WEATHER_CHANGE', last_sent)
            self.weather_lux.weather_event('WEATHER_CHANGE', last_sent)   # and the lux

    def terminate(self):
        """ Called by AppDaemon before a reload or stop: writes the state of shadow / adaptive controllers. """
        if self.store is not None and any([device.controller_terminate() for device in self.devices]):
            self.store.save()

    # ------------------------------------------------------------------ #
    # Setup helpers
    # ------------------------------------------------------------------ #

    def _default_json_path(self) -> str:
        """ Without `json_path`: persistent/Climate/ in AppDaemon's own config folder, wherever that is (Docker, Home
            Assistant add-on, pip). Created when missing. """
        path = os.path.join(str(self.AD.config_dir), 'persistent', 'Climate', '')
        try:
            os.makedirs(path, exist_ok = True)
        except OSError as e:
            self.ADapi.log(f"Could not create {path}: {e}. Set 'json_path' to a folder the app can write to.", level = 'WARNING')
        return path

    def _find_unit(self, raw_devices) -> str | None:
        unit = self.cc_model.unit_of_measurement
        if unit is None and self.outside_temperature:
            unit = self._unit_of(self.outside_temperature, self.HASS_namespace)
        if unit is None:
            for kind in ('hvac', 'heater'):
                for k, raw in raw_devices:
                    if k == kind and raw.get('indoor_sensor_temp'):
                        unit = self._unit_of(raw['indoor_sensor_temp'], raw.get('namespace', self.HASS_namespace))
                        if unit:
                            break
                if unit:
                    break
        if isinstance(unit, str):
            if 'C' in unit.upper():
                return 'C'
            if 'F' in unit.upper():
                return 'F'
        return None

    def _unit_of(self, sensor, namespace):
        uom = self.ADapi.get_state(sensor, attribute = 'unit_of_measurement', namespace = namespace)
        if isinstance(uom, str):
            if 'C' in uom:
                return 'C'
            if 'F' in uom:
                return 'F'
        return None

    def _warn_mixed_units(self, raw_devices, unit:str) -> None:
        """ One WARNING per indoor sensor whose unit is not the unit the app runs in (read once at startup). """
        for kind, raw in raw_devices:
            for key in ('indoor_sensor_temp', 'backup_indoor_sensor_temp'):
                sensor = raw.get(key)
                if not sensor:
                    continue
                found = self._unit_of(sensor, raw.get('namespace', self.HASS_namespace))
                if found is not None and found != unit:
                    self.ADapi.log(
                        f"{sensor} reports in {found}, but {self.name} runs in {unit}. "
                        "Mixed Celsius / Fahrenheit sensors are not supported.",
                        level = 'WARNING'
                    )

    def _check_out_temp(self, **kwargs) -> None:
        if not self.weather.out_temp_known:
            self.ADapi.log(
                f"{self.name}: no outdoor temperature has arrived since startup. Indoor mode uses "
                f"{self.weather.out_temp} and learns nothing until one arrives; table mode waits. "
                "Check that the Weather app sends 'temp'.",
                level = 'WARNING'
            )

    def _remove_moved_data(self, json_path:str, entities:list) -> None:
        """ Removes this app's devices from the JSON file of an older ClimateCommander app in the same folder (the
            list-style app before one app per device), once the data is in this app's own file: the own entry, as
            written on disk, holds every key of the old entry (learned buckets are never removed, so a copy that has
            learned on since still holds them). Only when the app that file belongs to is no longer configured; a file
            left empty is deleted. Other devices in that file are left alone. """
        configured = getattr(getattr(self, 'app_config', None), 'root', None)
        if not isinstance(configured, dict) or self.store is None:
            return
        try:
            with open(self.store.path, 'r') as f:
                own = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(own, dict):
            return
        mine = [e for e in entities if e and isinstance(own.get(e), dict)]
        if not mine:
            return
        folder = os.path.dirname(self.store.path) or '.'
        prefix = os.path.basename(json_path)
        for other in glob.glob(os.path.join(folder, '*.json')):
            if os.path.abspath(other) == os.path.abspath(self.store.path):
                continue
            base = os.path.basename(other)
            if not base.startswith(prefix):
                continue
            app_name = base[len(prefix):-len('.json')]
            if not app_name or app_name in configured:
                continue
            try:
                with open(other, 'r') as f:
                    data = json.load(f)
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            gone = [e for e in mine
                    if isinstance(data.get(e), dict) and 'data' in data[e] and _holds_keys(own[e], data[e])]
            if not gone:
                continue
            for e in gone:
                del data[e]
            try:
                if data:
                    tmp = other + '.tmp'
                    with open(tmp, 'w') as f:
                        json.dump(data, f, indent = 4)
                    os.replace(tmp, other)
                else:
                    os.remove(other)
            except OSError as e:
                self.ADapi.log(f"Could not remove moved data from {other}: {e}", level = 'WARNING')
                continue
            self.ADapi.log(f"Removed {gone} from {other} (moved to {self.store.path}).", level = 'DEBUG')

    def _migrate_device_data(self, entity:str) -> None:
        """ First start of a one-device app: take the learned data for this entity from another
            ClimateCommander JSON file in the same folder (the old list-style app). """
        folder = os.path.dirname(self.store.path) or '.'
        for other in glob.glob(os.path.join(folder, '*.json')):
            if os.path.abspath(other) == os.path.abspath(self.store.path):
                continue
            try:
                with open(other, 'r') as f:
                    data = json.load(f)
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and isinstance(data.get(entity), dict):
                self.store.data[entity] = data[entity]
                self.ADapi.log(f"Learned data for {entity} copied from {other}.", level = 'INFO')
                return

    def _device_cfg(self, raw:dict, kind:str, vacation_state) -> dict | None:
        """ Validates one device with DeviceConfig and returns the dict the device classes read.
            Accepts both the ClimateCommander keys and the ElectricalManagement climate keys
            (heater, window_temp, recipient, options). In the old list style, the keys in
            APP_LEVEL_KEYS fall back to the app level. """
        entity = raw.get('climate') or raw.get('heater')
        if not entity:
            self.ADapi.log(f"Skipping device without 'climate': {raw}", level = 'WARNING')
            return None

        merged = dict(raw)
        for key in APP_LEVEL_KEYS:
            if key in self.args and key not in raw:
                if key == 'notify_receiver' and 'recipient' in raw:
                    continue
                merged[key] = self.args[key]

        try:
            model = DeviceConfig.model_validate(merged)
        except ValidationError as e:
            self.ADapi.log(f"{entity}: invalid configuration, device skipped: {format_errors(e)}", level = 'ERROR')
            return None
        return model.runtime(defaults = self.defaults, hass_namespace = self.HASS_namespace,
                             vacation_state = vacation_state)

    # ------------------------------------------------------------------ #
    # Public API (ElectricalManagement)
    # ------------------------------------------------------------------ #

    def get_device(self, climate:str | None = None):
        """ The device for a climate entity. Without an entity: the only device of this app. """
        if climate is None:
            return self.devices[0] if len(self.devices) == 1 else None
        for device in self.devices:
            if device.heater == climate:
                return device
        return None

    # ------------------------------------------------------------------ #
    # Weather
    # ------------------------------------------------------------------ #

    def weather_event(self, event_name, data, **kwargs) -> None:
        """ Listens for weather change from the weather app. It sends None for data it does not have. """
        now = self.ADapi.datetime(aware=True)
        temp = to_float(data.get('temp'))
        if temp is not None and now - self.out_temp_last_update > datetime.timedelta(minutes = 20):
            self.weather.out_temp = temp
            self.weather.out_temp_known = True
        rain = to_float(data.get('rain'))
        if rain is not None and now - self.rain_last_update > datetime.timedelta(minutes = 20):
            self.weather.rain = rain
        wind = to_float(data.get('wind'))
        if wind is not None and now - self.wind_last_update > datetime.timedelta(minutes = 20):
            self.weather.wind = wind
            for device in self.devices:
                if wind >= device.anemometer_speed:
                    device.last_windy_time = now
        cloud_cover = to_float(data.get('cloud_cover'))
        if cloud_cover is not None:
            self.weather.cloud_cover = int(cloud_cover)

    def _outsideTemperatureUpdated(self, entity, attribute, old, new, **kwargs) -> None:
        value = to_float(new)
        if value is not None:
            self.weather.out_temp = value
            self.weather.out_temp_known = True
            self.out_temp_last_update = self.ADapi.datetime(aware=True)

    def _rainSensorUpdated(self, entity, attribute, old, new, **kwargs) -> None:
        value = to_float(new)
        if value is None:
            # Owner decision: an unavailable rain sensor counts as 0 (no rain), unlike outdoor temperature
            # which keeps its last value.
            self.weather.rain = 0.0
            self.ADapi.log(f"Not able to set new rain amount: {new}.", level = 'DEBUG')
            return
        self.weather.rain = value
        self.rain_last_update = self.ADapi.datetime(aware=True)
        if value > 0.0:
            for device in self.devices:
                device.tryScreenOpen()

    def _anemometerUpdated(self, entity, attribute, old, new, **kwargs) -> None:
        value = to_float(new)
        if value is None:
            # Owner decision: an unavailable anemometer counts as 0 (no wind), same as rain above.
            self.weather.wind = 0.0
            self.ADapi.log(f"Not able to set new wind amount: {new}.", level = 'DEBUG')
            return
        self.weather.wind = value
        now = self.ADapi.datetime(aware=True)
        self.wind_last_update = now
        for device in self.devices:
            if value >= device.anemometer_speed:
                device.last_windy_time = now
                device.tryScreenOpen()   # wind protection at once, as the rain sensor does

    def _out_lux_changed(self) -> None:
        """ LUX from the Weather app or own lux sensors, see weather_data.py """
        self.weather.lux = self.weather_lux.out_lux
        for device in self.devices:
            device.tryScreenOpen()
