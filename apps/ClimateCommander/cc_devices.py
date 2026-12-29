""" ClimateCommander devices: heaters, HVAC (heat pumps / AC) and screens.

    One device controls one climate entity. The app (climateCommander.py) creates the devices,
    owns the outdoor weather values and the JSON store, and hands both to every device.

    Two ways to find the setpoint (target_mode):
      'indoor' : keep a fixed indoor temperature (target_indoor_temp / target_indoor_input). The
                 setpoint is moved step by step after the indoor sensor, and the setpoint that held
                 the target is learned per outdoor temperature and lux (JSON store). The setpoint is
                 kept while the room trend (sensor reports of the last hour) reaches the target within
                 trend_hold_hours; a learned setpoint is approached one step per run. A normal move is the whole
                 computed adjustment in one run, rounded to the 0.5 grid. After a vacation a cold room gets a higher
                 start setpoint (cold start) until it is near the target; after an open window a classic heater goes
                 back to the setpoint it held before.
      'table'  : setpoint = target_heater_temp (or target_heater_input) + the `offset` (or the
                 absolute `normal`) from the `temperatures` table for the outdoor temperature,
                 corrected for rain, wind, a window temperature sensor and an indoor sensor above
                 target. This is the heater logic from ElectricalManagement.

    Power states (set by ElectricalManagement through set_power_state, see README):
      'normal', 'save' (high price), 'spend' (low price / solar), 'reduce' (over the kWh limit).

    controller (per device, default 'classic'): 'shadow' and 'adaptive' use the indoor controller in
    cc_control.py instead of the step rules and learned setpoints (indoor mode, and table mode for heaters).
    'shadow' keeps classic in control and only computes and logs what adaptive would do.

    When a device runs. Every controller: on window, vacation, target and power-state changes, 5 seconds after every
    start and stop of a daytime_savings / daytime_increasing period, and when a person in a period's presence list comes
    home or leaves. Classic and shadow (every run adds the full adjustment, so more runs would mean more gain) and table
    mode: every interval. Adaptive in indoor mode: on every report from the room sensor and on a bigger change at the
    window temperature sensor, at most once per min_run_gap_minutes; a report inside that gap gets one run at its end. The
    interval is then the longest time without a run. The backup sensor and the climate's own sensor never start a run.

    Manual mode (owner 2026-12-20, always on): a setpoint or HVAC mode changed by hand (anything the device did not send)
    is held until MANUAL_END_CLOCK or the end of the daytime_savings that apply then; the runs meanwhile only apply
    the night lowering, `reduce` and the vacation_temp floor (_manual_run).

    @Pythm / https://github.com/Pythm
"""

from __future__ import annotations

import bisect
import datetime
import math

from cc_control import (ControlConfig, IndoorController, Inputs, ROOM_STALE_S, SHIFT_DAY, SHIFT_INCREASE, TABLE_SEND_HYST,
                        ls_slope_h)
from cc_modes import load_translations, mode_matches, track
from cc_solar import sun_position

UNAVAIL = ('unavailable', 'unknown')
POWER_STATES = ('normal', 'save', 'spend', 'reduce')
DEFAULT_POWER_STATE_MINUTES = 45   # a power state without a refresh falls back to 'normal' after this
STABLE_CORRECTION_MIN_DIFF = 0.3   # indoor mode: correct a steady room that is this far off target
STABLE_CORRECTION_AFTER = datetime.timedelta(minutes = 30)
CONTROL_WRITE_EVERY = datetime.timedelta(minutes = 30)   # shadow / adaptive: JSON written at most this often (and on power-state changes)
DIAG_WRITE_EVERY = datetime.timedelta(minutes = 10)      # shadow / adaptive: diagnostic_sensor at most this often, at once when the setpoint or mode changes
PERIOD_RUN_DELAY = 5               # seconds after the start or stop of a daytime period: the run that acts on it
PERIOD_WAIT_STEP = 3600            # seconds: the wait for a period time is checked against the local clock at least this often
STEP = 0.5                         # one setpoint step (climate entities take 0.5 steps)
MODE_WINDOW_HOURS = 12             # a period with a `mode` and only one of start / stop: the other end is this far away
TREND_WINDOW = datetime.timedelta(minutes = 60)   # room trend: least squares over the reports of the last hour ...
TREND_MIN_POINTS = 3                               # ... with at least this many reports ...
TREND_MIN_SPAN = datetime.timedelta(minutes = 20)  # ... spanning at least this (else the trend is unknown, 0)
TREND_KEEP = datetime.timedelta(hours = 3)         # room reports kept this long
SUN_ROOM_BAND = 0.3                # owner 2026-12-10: the window (sun) correction lowers the setpoint by none of it at target - this,
                                   #    all of it at the target (linear between), not more while the room falls (x unit_scale)
SUN_FALL_SPAN = datetime.timedelta(minutes = 30)   # ... 'falls': the room trend over at least this (least squares, last hour)
FAN_RISE = 0.2                     # (C per hour) HVAC without has_fireplace: heat -> fan_only at target + 0.6 only while the room still rises this fast
RETURN_ABOVE_TARGET = 4            # HVAC: the fast way back after lowering for an overshoot goes at most this far above target
LEARN_AFTER_MODE_CHANGE = datetime.timedelta(hours = 2)   # HVAC: no setpoint learned this long after a mode change
COLD_START_MAX = 6.0               # vacation end, indoor mode: the cold start setpoint is at most this above target (x unit_scale) ...
COLD_BACK_WITHIN = 1.0             # ... and is held until the room is this close to target (x unit_scale) ...
COLD_START_MAX_TIME = datetime.timedelta(hours = 8)   # ... or this long after the vacation end
COLD_GOAL_ABOVE = 1.0              # way down without a held or learned setpoint: target + this (x unit_scale)
ROOM_SCREEN_EVERY = datetime.timedelta(minutes = 5)   # room trigger (_room_screens): at most one screen-close attempt per device
                                   # this often. A room sensor in the airflow reports every few seconds, and every attempt
                                   # reads several HA states per screen; one try per 5 min is still 6 times the run cadence.
DIAG_KEYS = ('src', 'R', 'in_f', 'rate', 'rate_wide', 'out_slow', 'out_day', 'excess', 'base_w', 'solar', 'bias_int',
             'target_eff', 'ff', 'i', 'p', 'trim', 'room_term', 'sp_ctrl', 'increase_hold',
             'rise', 'rise_fan', 'smoothing', 'hold', 'hold_n', 'push', 'push_g', 'learning', 'sun_elev', 'sun_az', 'cond', 'solar_exp',
             'antic', 'step_cap', 'sp_avg', 'boot', 'quick_down', 'floor_heat', 'mode_lost', 'sun_gate',
             'solar_used', 'sun_room', 'way_back')
SUN_EXTRAPOLATE = (600, 3600)      # sun_entity: the lead position from the reading 10 to 60 min old (no location known)
WINDOW_COLD_BELOW = 0.3            # owner: 'Window open' once per window event when the room is this far below the target (x unit_scale)
WINDOW_COLD_DROP = 0.5             # owner: ... and the room has fallen this much since the window opened (x unit_scale) ...
WINDOW_NOTIFY_AFTER = datetime.timedelta(minutes = 15)   # owner: ... and the window has been open this long
WINDOW_NOTIFY_WAIT = 24            # hours: the notify app keeps a window message this long for a receiver who is away
HOT_OVER_BELOW = 0.5               # 'Window closed' (getting hot) is over with the room this far below its line (x unit_scale)
HEAT_RETURN_BELOW = 0.3            # owner: classic HVAC fan_only -> heat when the room is this far below the target (x unit_scale)
MODE_REPEAT = datetime.timedelta(seconds = 60)       # owner 2026-12-18: classic sends the same hvac mode again only after this
TABLE_ROOM_MAX_AGE = datetime.timedelta(hours = 4)   # owner 2026-12-18: classic table mode uses an old room value (no usable
                                                     # backup) until it is this old (or room_sensor_stale_minutes, if longer)
ROOM_SILENT_NOTIFY = datetime.timedelta(hours = 6)   # owner 2026-12-23: one message when indoor_sensor_temp has not reported for
                                                     # this long (or room_sensor_stale_minutes, if longer)
FORECAST_MAX = 72                  # forecast entries kept from one WEATHER_CHANGE event
MANUAL_SETTLE_S = 30               # owner 2026-12-20, manual mode: a setpoint or hvac mode counts when it stayed this long ...
MANUAL_ECHO_S = 120                # ... and changed more than this after the device last wrote the climate (else it is the
                                   #    climate showing, or answering, what the device sent)
MANUAL_END_CLOCK = 4               # (hour) manual mode ends here, or when the daytime_savings that apply then stop applying
MANUAL_MODES = ('heat', 'cool', 'fan_only')   # HVAC: a change between these by hand starts manual mode (off does not)
TURN_ON_WAIT_S = 600               # owner 2026-12-20, vacation_keep_off: a climate turned on at the vacation end that still
                                   #    reports off this long after is left off (one WARNING)


def round_half(value: float) -> float:
    """ Climate entities take 0.5 steps. """
    return round(value * 2, 0) / 2


def to_float(value):
    """ float(value), or None for unavailable/unknown/None/text. """
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def clock_times(periods:list) -> list:
    """ The sorted start and stop times of a list of periods, as time strings. """
    times = set()
    for period in periods:
        for key in ('start', 'stop'):
            value = period.get(key)
            if isinstance(value, int) and 0 <= value < 86400:      # YAML 1.1 reads an unquoted 22:00:00 as 79200
                value = f"{value // 3600:02d}:{value % 3600 // 60:02d}:{value % 60:02d}"
            if isinstance(value, str):
                times.add(value)
    return sorted(times)


class Heater:
    """ Controls one climate entity that only heats (floor heating, panel heater, heat pump in heat). """

    hvac:bool = False

    def __init__(self, app, cfg:dict):
        self.app = app
        self.ADapi = app.ADapi
        self.weather = app.weather
        self.store = app.store
        self.heater:str = cfg['climate']
        self.namespace:str = cfg['namespace']
        self.target_mode:str = cfg['target_mode']
        self.interval:int = cfg['interval']
        self.min_run_gap = datetime.timedelta(seconds = cfg['min_run_gap'])
        self._last_run = None              # when the device last ran, whatever started the run
        self._run_timer = None             # the one waiting run (end of the minimum gap, or the interval) ...
        self._run_due = None               # ... and when it is due
        self.controller:str = 'classic'
        self.ctrl = None                   # cc_control.IndoorController with controller shadow / adaptive
        self.unit_scale:float = 1.8 if cfg.get('unit') == 'F' else 1.0   # C-based temperature differences x this in F
        now = self.ADapi.datetime(aware=True)

            # Sensors
        self.indoor_sensor_temp = cfg.get('indoor_sensor_temp')
        self.backup_indoor_sensor_temp = cfg.get('backup_indoor_sensor_temp')
        self.window_temp = cfg.get('window_temp')
        self.room_stale = datetime.timedelta(seconds = cfg['room_stale_s'] if cfg.get('room_stale_s') is not None else ROOM_STALE_S)
        self.backup_stale_s = cfg.get('backup_stale_s')   # None: no limit with classic, the controller's own default with shadow / adaptive
        self.window_stale_s = cfg.get('window_stale_s')   # the same
        self.window_trigger_delta:float = cfg['window_trigger_delta']
        self._window_at_run = None         # the window sensor value the last controller run used
        self.window_offset:float = cfg['window_offset']
        self.rain_level:float = cfg['rain_level']
        self.anemometer_speed = cfg['anemometer_speed']
        self.last_windy_time = now - datetime.timedelta(hours = 2)

            # Indoor target
        self.target_indoor_temp:float = cfg['target_indoor_temp']
        self.target_indoor_input = cfg.get('target_indoor_input')
        if self.target_indoor_input is not None:
            self.ADapi.listen_state(self._updateTarget, self.target_indoor_input,
                namespace = self.namespace
            )
            value = to_float(self.ADapi.get_state(self.target_indoor_input, namespace = self.namespace))
            if value is None:
                self.ADapi.log(
                    f"{self.target_indoor_input} is not a valid number. Using {self.target_indoor_temp}.",
                    level = 'INFO'
                )
            else:
                self.target_indoor_temp = value

            # Heater target and table (target_mode 'table')
        self.temperatures:list = cfg.get('temperatures') or []
        self.target_heater_temp:float = cfg['target_heater_temp']
        self.target_heater_input = cfg.get('target_heater_input')
        if self.target_mode == 'table' and self.target_heater_input is not None:
            self.ADapi.listen_state(self._updateHeaterTarget, self.target_heater_input,
                namespace = self.namespace
            )
            value = to_float(self.ADapi.get_state(self.target_heater_input, namespace = self.namespace))
            if value is not None:
                self.target_heater_temp = value
        self.save_temp = cfg.get('save_temp')
        self.save_temp_offset = cfg.get('save_temp_offset')
        self.spend_temp_offset:float = cfg['spend_temp_offset']
        self.min_temp = to_float(self.ADapi.get_state(self.heater, attribute = 'min_temp', namespace = self.namespace))
        if self.min_temp is None:
            self.min_temp = 5

        try:
            self.vacation_temp = float(cfg['vacation_temp']) if cfg.get('vacation_temp') is not None else None
        except (ValueError, TypeError):
            self.vacation_temp = 10
            self.ADapi.log(f"{self.heater}: error setting vacation temperature. Set to 10 degrees.", level = 'INFO')
        if self.vacation_temp is None and (self.target_mode == 'indoor' or self.hvac):
            # A heater table may leave it out (the table has its own floor); the HVAC code adds to it
            self.vacation_temp = 10
        self.vacation_keep_off:bool = cfg['vacation_keep_off']
        self.off_retry_count:int = 3
        self._kept_off:bool = False        # this app turned the climate off for this vacation (vacation_keep_off), memory only ...
        self._turn_on_pending = None       # ... turned on at the vacation end and still off: the timer of the give-up
        self._resume_after_off:bool = False   # the controller did not run while the climate was kept off: it resumes next run
        self.cold_start_deficit:float = cfg.get('cold_start_deficit') or 2.0 * self.unit_scale
        self._vacation_ended:bool = False  # vacation went from on to off: the next run starts the heating (indoor mode)
        self._cold_start:bool = False      # the cold start setpoint after a vacation is held (memory only)
        self._cold_start_since = None
        self._boost_in_unit:bool = False   # a cold start ended early: the unit may still hold its boost setpoint
        self._heat_setpoint_before_vacation = None

        self.daytime_savings:list = cfg.get('daytime_savings') or []
        self.daytime_increasing:list = cfg.get('daytime_increasing') or []
        self.increase_hold = datetime.timedelta(hours = cfg.get('increase_hold_hours', 2.0))
        self._increase_on:dict = {}        # daytime_increasing index -> its next clock stop (local, None without one) while it applies
        self._increase_ended:dict = {}     # daytime_increasing index -> when it last stopped applying (local): the hold counts from here
        self._increase_seen:dict = {}      # daytime_increasing index -> the last check (local) at which it applied
        self._started_local = self.ADapi.datetime()   # a period that stopped before this was not seen (restart)
        self.automate = cfg.get('automate')

            # House mode (optional): periods with a `mode` key
        self.mode_app_name = cfg.get('mode_app')
        self._tracked_mode = None          # the house mode seen in MODE_CHANGE events (used when mode_app gives none)
        self._mode_app_missing_logged = False
        self._translations = None
        if any(period.get('mode') for period in self.daytime_savings + self.daytime_increasing):
            self._translations = load_translations()
            self.ADapi.listen_event(self._mode_event, self._translations.MODE_CHANGE,
                namespace = self.namespace
            )

            # Indoor temperature trend
        self.trend_hold_hours:float = cfg.get('trend_hold_hours', 2.0)
        self._room_hist:dict = {'primary': [], 'backup': []}   # (report time, value) of distinct reports per sensor
        self._sun_used = None              # the window correction that lowered the setpoint at the last run (memory only)
        self._in_source:str = 'primary'    # the sensor get_in_temp used last
        self._room_ok_at = now             # when the indoor sensor last had a value (_check_room_sensor)
        self._room_source = 'primary'      # the sensor in use, as last logged
            # the message about this dropout was sent; in the JSON so a restart can still clear it
        self._room_silent_told:bool = self.store is not None and bool(self.store.device(self.heater).get('room_silent_told'))
        self._room_screen_last = None      # when the room trigger last tried to close the screens (ROOM_SCREEN_EVERY)
        for source, entity in (('primary', self.indoor_sensor_temp), ('backup', self.backup_indoor_sensor_temp)):
            if entity:
                self.ADapi.listen_state(self._room_reported, entity,
                    namespace = self.namespace,
                    source = source
                )
        self.prev_in_temp:float = 0.0
        in_temp = to_float(self.ADapi.get_state(self.indoor_sensor_temp, namespace = self.namespace)) if self.indoor_sensor_temp else None
        if in_temp is None and self.backup_indoor_sensor_temp is not None:
            in_temp = to_float(self.ADapi.get_state(self.backup_indoor_sensor_temp, namespace = self.namespace))
            if in_temp is None:
                in_temp = self.target_indoor_temp - 0.1
        if in_temp is not None:
            self.prev_in_temp = in_temp

        self.heater_temp_last_changed = now
        self.heater_temp_last_registered = now

            # Power state from ElectricalManagement
        self._power_state:str = 'normal'
        self._power_until = None
        self._power_source = None
        self._entity_problem = None        # 'missing' / 'unavailable' while the climate entity has a problem (logged once)
        self._applied_offset:float = 0.0   # offset that is in the climate's setpoint right now (indoor mode)
        self._base_setpoint = None         # setpoint without the offset while a power state is active
        self._last_commanded = None        # last temperature this device sent
        self._power_run = False            # classic: this run was started by a power-state change (power layer only)
        self._spend_seen = None            # heat pump: when spend (a target shift there) was last seen applying ...
        self._spend_ended = None           # ... and when it stopped: the hold after an increase counts from here
        self._table_sig = None             # table mode: the discrete inputs of the last run (_table_hold)

            # Windows
        self.windowsensors:list = cfg.get('windowsensors') or []
        self.windows_is_open:bool = False
        self.window_last_closed = now - datetime.timedelta(hours = 2)
        self._window_opened_at = None      # when the open-window event began (the first window of it opened)
        self._window_open_room = None      # the room at that moment ('Window open' needs a drop from it)
        self._window_notify_handle = None
        self._window_return = None         # classic indoor-mode heater: the setpoint held when the first window opened (no
                                           # power-state offset), sent again in the first run after all are closed ...
        self._window_return_cold:bool = False   # ... or: that window ended a cold start, whose way down is sent instead
        for window in self.windowsensors:
            is_open = self.ADapi.get_state(window, namespace = self.namespace) == 'on'
            if is_open:
                self.windows_is_open = True
            self.ADapi.listen_state(self._windowOpened, window,
                new = 'on',
                duration = 120,
                namespace = self.namespace
            )
            self.ADapi.listen_state(self._windowClosed, window,
                new = 'off',
                namespace = self.namespace
            )
            last_changed = self.ADapi.get_state(window, attribute = 'last_changed', namespace = self.namespace)
            if not last_changed:
                self.ADapi.log(f"{self.heater}: window sensor {window} has no last_changed. Does it exist?", level = 'WARNING')
                continue
            last_changed = self.ADapi.convert_utc(last_changed)
            if is_open and (self._window_opened_at is None or last_changed < self._window_opened_at):
                self._window_opened_at = last_changed
            # owner: only a window that is open now moves the stamp. A sensor that is 'off' (or unavailable) at startup
            # does not: its last_changed is the time Home Assistant came back, not a close, and AppDaemon starts the app
            # again when Home Assistant reconnects. The stamp then stays 2 h back, as if closed long ago; a real close
            # shortly before an app restart gets no hour after it (accepted).
            if is_open and self.window_last_closed < last_changed:
                self.window_last_closed = last_changed
        if self.windows_is_open and self._window_opened_at is None:
            self._window_opened_at = now

            # Notifications: once per window event (cold after opening, hot after closing)
        self.getting_cold:float = cfg['getting_cold']
        self.getting_hot_offset:float = cfg['getting_hot_offset']
        self.notify_cold_armed:bool = True
        self.notify_hot_armed:bool = False
            # the window messages sent and not cleared yet; in the JSON so a restart can still clear them
        self._window_told:set = {key for key in ('window_open_told', 'window_hot_told')
                                 if self.store is not None and self.store.device(self.heater).get(key)}
        self._window_target = None         # shadow / adaptive: the target_eff of the last run, for the 'Window open' message
        self.notify_app = app.notify_app
        self.recipients = cfg.get('notify_receiver')

            # Screens / covers
        self.screening:list = []
        for s in cfg.get('screening') or []:
            if not s.get('screen'):
                self.ADapi.log(f"{self.heater}: screening entry without 'screen' is skipped: {s}", level = 'WARNING')
                continue
            self.screening.append(Screen(app,
                screen = s['screen'],
                windowsensors = s.get('windowsensors', []),
                lux_close = s.get('lux_close', 40000),
                lux_open = s.get('lux_open', 15000),
                lux_open_when_media_is_on = s.get('lux_open_media', 4000),
                anemometer_speed_limit = self.anemometer_speed,
                cloud_cover_limit = cfg['cloud_cover'],
                not_when_home = s.get('not_when_home', []),
                mediaplayers = s.get('mediaplayers', []),
                namespace = self.namespace
            ))
        self.screening_temp:float = cfg['screening_temp']

            # Vacation
        self.vacation_entity = cfg.get('vacation')
        if self.vacation_entity is None:
            self.vacation_state:bool = False
        else:
            self.vacation_state = self.ADapi.get_state(self.vacation_entity, namespace = self.namespace) == 'on'
            self.ADapi.listen_state(self._vacationStateListen, self.vacation_entity,
                namespace = self.namespace
            )
            if self.vacation_keep_off:   # only a climate kept off is turned on again (_turn_on_after_vacation)
                self.ADapi.listen_state(self._turned_on_seen, self.heater,
                    namespace = self.namespace
                )

            # Manual mode (owner 2026-12-20): a setpoint or HVAC mode changed by hand is held until the next morning
        self.manual_control = cfg.get('manual_control')   # optional input_boolean, created by the user in Home Assistant
        self._manual = None                # dict while manual mode holds a change by hand (memory only: a restart ends it)
        self._manual_timer = None
        self._manual_house_mode = None     # the house mode of the last MODE_CHANGE event (away ends manual mode)
        self._write_at = None              # when this device last wrote the climate (setpoint, mode, off)
        self._manual_translations = self._translations if self._translations is not None else load_translations()
        self.ADapi.listen_state(self._climate_settled, self.heater,
            duration = MANUAL_SETTLE_S,
            namespace = self.namespace
        )
        self.ADapi.listen_state(self._climate_settled, self.heater,
            attribute = 'temperature',
            duration = MANUAL_SETTLE_S,
            namespace = self.namespace
        )
        self.ADapi.listen_event(self._manual_mode_event, self._manual_translations.MODE_CHANGE,
            namespace = self.namespace
        )
        if self.manual_control:
            if not self.ADapi.entity_exists(self.manual_control, namespace = self.namespace):
                self.ADapi.log(f"{self.heater}: manual_control {self.manual_control} does not exist. Create it as a helper "
                               "(input_boolean) in Home Assistant.", level = 'WARNING')
            self.ADapi.listen_state(self._manual_switch, self.manual_control,
                namespace = self.namespace
            )
            self._set_manual_switch('off')   # no manual mode over a restart
        if not self.hvac:
            self._setup_controller(cfg)   # Aircondition does it at the end of its own __init__
            self._setup_run_triggers()

            # Periodic run. Spread over the interval so many devices do not all call HA in the same second.
        self.ADapi.run_every(self._periodic_run, f"now+{cfg['start_delay']}", self.interval)

    # ------------------------------------------------------------------ #
    # Power state API for ElectricalManagement (may be called from another app's thread:
    # only store the request and let this app's own thread do the work)
    # ------------------------------------------------------------------ #

    def set_power_state(self, state:str, valid_minutes:float = DEFAULT_POWER_STATE_MINUTES, source = None) -> None:
        """ Sets 'normal', 'save', 'spend' or 'reduce'. Without a new call within valid_minutes the
            device returns to 'normal' by itself, so a stopped ElectricalManagement cannot leave it saving. """
        if state not in POWER_STATES:
            self.ADapi.log(f"{self.heater}: unknown power state '{state}' from {source}.", level = 'WARNING')
            return
        old = self.power_state
        changed = state != old
        self._power_until = self.ADapi.datetime(aware=True) + datetime.timedelta(minutes = valid_minutes)
        self._power_state = state
        self._power_source = source
        if changed:
            self._spend_now()   # spend that stops applying starts its hold at this moment (heat pump)
            # owner 2026-12-18: on a heat pump spend is a target shift and rare (1-2 h): its start and end get a full run
            spend_edge = self.hvac and 'spend' in (old, state)
            self.ADapi.run_in(self._set_indoortemp, 0, power_run = not spend_edge)

    @property
    def power_state(self) -> str:
        if (
            self._power_state != 'normal'
            and self._power_until is not None
            and self.ADapi.datetime(aware=True) > self._power_until
        ):
            self.ADapi.log(f"{self.heater}: power state '{self._power_state}' expired, back to normal.", level = 'INFO')
            self._power_state = 'normal'
        return self._power_state

    def in_daytime_saving(self) -> bool:
        return self.DaytimeSaving()

    def _power_offset(self, mode:str = 'heat') -> float:
        """ Indoor mode: degrees added to the setpoint for the current power state. Cooling turns the sign. """
        state = self.power_state
        if state == 'normal':
            return 0.0
        sign = -1 if mode == 'cool' else 1
        if state in ('save', 'reduce'):
            return sign * (self.save_temp_offset if self.save_temp_offset is not None else -0.3)
        if self._spend_shift():
            return 0.0   # a heat pump shifts the room instead (as daytime_increasing)
        return sign * self.spend_temp_offset

    def _spend_shift(self) -> bool:
        """ owner 2026-12-18: on a heat pump spend acts as daytime_increasing (the room held SHIFT_INCREASE warmer, in
            table mode the table setpoint that much higher; the fan_only line with it, the hold after it), not as
            spend_temp_offset on the setpoint. Heaters keep the offset. """
        return self.hvac and self.power_state == 'spend'

    def _shift(self, value:float) -> float:
        """ A period shift (daytime_increasing / spend SHIFT_INCREASE, daytime_savings SHIFT_DAY) in the device unit
            (owner 2026-12-18: converted for Fahrenheit, as the adaptive target shifts). """
        return value * self.unit_scale

    def _spend_now(self) -> None:
        """ Heat pump: when spend stops applying (the state changes or expires, or daytime_savings replace it) the hold
            after an increase follows (_after_increase), from that moment: the expiry or the savings clock start when that
            came first. An HVAC in fan_only then gets none. Memory only, as a hold started by an event. """
        if not self.hvac:
            return
        now = self.ADapi.datetime()
        if self._spend_shift() and not self.DaytimeSaving():
            self._spend_seen = now
            self._spend_ended = None
            return
        if self._spend_seen is None:
            return
        seen, self._spend_seen = self._spend_seen, None
        expired = None
        if self._power_until is not None:
            expired = now - (self.ADapi.datetime(aware=True) - self._power_until)
        moments = [t for t in (expired, self._savings_start(seen)) if t is not None and seen <= t <= now]
        if self.ADapi.get_state(self.heater, namespace = self.namespace) == 'fan_only':
            return
        since = min(moments) if moments else now
        self._spend_ended = since
        if self.controller == 'adaptive' and since + self.increase_hold > now:
            self.ADapi.run_in(self._hold_end, math.ceil((since + self.increase_hold - now).total_seconds()))

    # ------------------------------------------------------------------ #
    # Listeners
    # ------------------------------------------------------------------ #

    def _vacationStateListen(self, entity, attribute, old, new, **kwargs) -> None:
        if new == 'on' and not self.vacation_state:
            self._heat_setpoint_before_vacation = self._held_heat_setpoint()
        if new == 'on' and old == 'off':
            # a new vacation (not the entity coming back after a Home Assistant restart); a climate whose turn-on after the
            # last one is still waiting was kept off by this app
            self._kept_off = self._turn_on_pending is not None
            if self._turn_on_pending is not None:
                self.ADapi.cancel_timer(self._turn_on_pending, silent = True)
                self._turn_on_pending = None
        self.vacation_state = new == 'on'
        self.off_retry_count = 3
        if new == 'on':
            self._end_cold_start()
            self._forget_window_return()
        elif old == 'on' and new == 'off':
            self._note_vacation_end()
            kept, self._kept_off = self._kept_off, False
            if kept and self.ADapi.get_state(self.heater, namespace = self.namespace) == 'off':
                self._turn_on_after_vacation()
                return   # the run comes 5 s after the climate reports that it is on (_turned_on_seen)
        if (
            self.target_mode == 'table'
            and new == 'off'
            and self.ADapi.get_state(self.heater, namespace = self.namespace) == 'off'
        ):
            # Same as ElectricalManagement: a heater kept off on vacation is turned on again.
            self._note_write()
            self.ADapi.call_service('climate/set_hvac_mode',
                entity_id = self.heater,
                hvac_mode = 'heat',
                namespace = self.namespace
            )
        self.ADapi.run_in(self._set_indoortemp, 5)

    # ------------------------------------------------------------------ #
    # vacation_keep_off (owner 2026-12-20: every mode)
    # ------------------------------------------------------------------ #

    def _vacation_keep_off_run(self, state) -> bool:
        """ owner 2026-12-20: with vacation_keep_off the climate is off on vacation in every mode (heat pumps: no heat and
            no cooling either, no frost protection). Up to 4 turn-off attempts per vacation, a climate turned on again
            after that is left on. An open window or a power state changes nothing. The screens keep the vacation rule.
            True when the run ends here. """
        if not (self.vacation_state and self.vacation_keep_off):
            return False
        if state is None or state in UNAVAIL:
            return True
        if state != 'off':
            if self.off_retry_count >= 0:
                self._note_write()
                self.ADapi.call_service('climate/turn_off',
                    entity_id = self.heater,
                    namespace = self.namespace
                )
                self.off_retry_count -= 1
                self._kept_off = True
                if self.hvac:
                    self._mode_sent, self._mode_sent_at = 'off', self.ADapi.datetime(aware=True)
        elif not self._kept_off and self._off_since_vacation():
            self._kept_off = True   # turned off by this app before a restart
        self._keep_off_screens()
        return True

    def _off_since_vacation(self) -> bool:
        """ The climate went off after the vacation began, so this app turned it off (the note is memory only). A climate
            turned off before the vacation is not counted: it stays off at the end. """
        try:
            off_at = self.ADapi.convert_utc(self.ADapi.get_state(self.heater, attribute = 'last_changed', namespace = self.namespace))
            vac_at = self.ADapi.convert_utc(self.ADapi.get_state(self.vacation_entity, attribute = 'last_changed', namespace = self.namespace))
        except (TypeError, ValueError, AttributeError):
            return False
        return off_at >= vac_at

    def _keep_off_screens(self) -> None:
        """ Screens while the climate is kept off: the vacation rule of the runs (room above the target and outdoor above
            screening_temp: close, the screen checks the sun; else no waiting for lux). """
        room = self._screen_room()[0]
        if not self.screening or room is None or self.target_indoor_temp is None:
            return
        if self._heater_room_warm(room):
            if self.weather.out_temp > self.screening_temp:
                for s in self.screening:
                    s.try_screen_close()
        else:
            for s in self.screening:
                s.can_close_on_lux = False

    def _turn_on_after_vacation(self) -> None:
        """ owner 2026-12-20: at the vacation end a climate this app kept off is turned on: a heater in heat, a heat pump in
            fan_only (no heat, no cooling), where the run after it picks heat (cold start), cool or fan_only from the room.
            That run comes 5 s after the climate reports that it is on (_turned_on_seen); until then runs wait, so the
            start after the vacation is not lost. """
        mode = 'fan_only' if self.hvac else 'heat'
        self._turn_on_pending = self.ADapi.run_in(self._turn_on_gave_up, TURN_ON_WAIT_S)
        if self.hvac:
            self._mode_sent = None   # the turn-on is never held back by MODE_REPEAT
            self._set_hvac_mode(mode)
        else:
            self._note_write()
            self.ADapi.call_service('climate/set_hvac_mode',
                entity_id = self.heater,
                hvac_mode = mode,
                namespace = self.namespace
            )
        self.ADapi.log(f"{self.heater}: vacation ended, turned on again in {mode} (it was kept off on vacation).", level = 'INFO')

    def _turned_on_seen(self, entity, attribute, old, new, **kwargs) -> None:
        if self._turn_on_pending is None or new is None or new == 'off' or new in UNAVAIL:
            return
        self.ADapi.cancel_timer(self._turn_on_pending, silent = True)
        self._turn_on_pending = None
        self.ADapi.run_in(self._set_indoortemp, 5)

    def _turn_on_gave_up(self, **kwargs) -> None:
        if self._turn_on_pending is None:
            return
        self._turn_on_pending = None
        self._vacation_ended = False
        self.ADapi.log(f"{self.heater}: turned on after the vacation, but still off after {TURN_ON_WAIT_S // 60} min. "
                       "Left off: turn it on by hand.", level = 'WARNING')

    def _turn_on_waits(self) -> bool:
        """ A run while the climate turned on at the vacation end still reports off: nothing runs yet. """
        return self._turn_on_pending is not None and self.ADapi.get_state(self.heater, namespace = self.namespace) == 'off'

    def _room_reported(self, entity, attribute, old, new, **kwargs) -> None:
        source = kwargs.get('source', 'primary')
        self._note_room(source, entity)
        self._room_screens(source)
        if self.windows_is_open:
            # between runs too: with a window open the adaptive runs come only every interval
            room = to_float(new)
            if room is not None and source == self._room_now()[1]:
                tgt = self._window_target
                self._window_notifications(room, tgt if self.ctrl is not None else None)
        if source == 'primary' and to_float(new) is not None and self._reports_start_runs():
            self._request_run()

    def _updateTarget(self, entity, attribute, old, new, **kwargs) -> None:
        value = to_float(new)
        if value is None:
            return
        self.target_indoor_temp = value
        self.ADapi.run_in(self._set_indoortemp, 5)

    def _updateHeaterTarget(self, entity, attribute, old, new, **kwargs) -> None:
        value = to_float(new)
        if value is None:
            return
        self.target_heater_temp = value
        self.ADapi.run_in(self._set_indoortemp, 5)

    def _windowOpened(self, entity, attribute, old, new, **kwargs) -> None:
        if self.windowsopened() != 0:
            if not self.windows_is_open:
                self.notify_cold_armed = True
                # the listener fires after the 2 minute delay: the window opened then
                self._window_opened_at = self.ADapi.datetime(aware=True) - datetime.timedelta(seconds = 120)
                self._window_open_room = self._room_now()[0]
                if self._window_notify_handle is not None:
                    self.ADapi.cancel_timer(self._window_notify_handle, silent = True)
                self._window_notify_handle = self.ADapi.run_in(self._window_notify_timer,
                    WINDOW_NOTIFY_AFTER.total_seconds() - 120 + 1)
                self._note_window_return()
            self.windows_is_open = True
            self._end_cold_start()
            self.ADapi.run_in(self._set_indoortemp, 1)

    def _windowClosed(self, entity, attribute, old, new, **kwargs) -> None:
        if self.windowsopened() == 0:
            if old != 'on' and not self.windows_is_open:
                # Not a close: the sensor came back as 'off' (from unavailable, as after a Home Assistant restart) with
                # no window open. A close stamp here would hold raises and learning back for an hour.
                return
            if self.windows_is_open:
                self.notify_hot_armed = True
            self.window_last_closed = self.ADapi.datetime(aware=True)
            self.windows_is_open = False
            self._window_messages_over(closed = True)
            self.ADapi.run_in(self._set_indoortemp, 60)

    def _window_notify_timer(self, **kwargs) -> None:
        """ WINDOW_NOTIFY_AFTER after the opening: the 'Window open' check without waiting for a run or a report. """
        self._window_notify_handle = None
        if self.windows_is_open and not self._automation_off():
            room = self._room_now()[0]
            if room is not None:
                self._window_notifications(room, self._window_target if self.ctrl is not None else None)

    def windowsopened(self) -> int:
        """ Returns number of opened windows """
        opened:int = 0
        for window in self.windowsensors:
            if self.ADapi.get_state(window, namespace = self.namespace) == 'on':
                opened += 1
        return opened

    def tryScreenOpen(self) -> None:
        """ On rain, wind (anemometer) and every lux change, also from own lux sensors: tries to open each screen. One
            that does not open and waits for lux (can_close_on_lux) tries to close with the lux in use now. """
        for s in self.screening:
            s.retry_on_weather()

    # ------------------------------------------------------------------ #
    # What starts a run: the periodic tick, sensor reports, persons, period boundaries
    # ------------------------------------------------------------------ #

    def _setup_run_triggers(self) -> None:
        """ Called when the controller is known. Period boundaries and persons for every controller; the window
            temperature sensor where sensor reports start runs. Open and close of `windowsensors` have their own listeners. """
        self._schedule_period_runs()
        persons = set()
        for period in self.daytime_savings + self.daytime_increasing:
            persons.update(period.get('presence') or [])
        for person in sorted(persons):
            self.ADapi.listen_state(self._person_changed, person,
                namespace = self.namespace
            )
        if self.window_temp and self.window_trigger_delta > 0 and self._event_driven():
            self.ADapi.listen_state(self._window_temp_reported, self.window_temp,
                namespace = self.namespace
            )

    def _event_driven(self) -> bool:
        """ Adaptive in indoor mode. Classic and shadow keep the fixed interval: every classic run adds the full
            adjustment, so more runs on a chatty sensor would mean more gain. Table mode keeps it too: its setpoint comes
            from the outdoor table, and its sends have no minimum time between them. """
        return self.controller == 'adaptive' and self.target_mode == 'indoor'

    def _reports_start_runs(self) -> bool:
        """ An open window or a vacation has its own setpoint, and the interval is enough for that. """
        return self._event_driven() and not self.windows_is_open and not self.vacation_state

    def _periodic_run(self, **kwargs) -> None:
        """ The tick of run_every. Classic: always a run. Event driven: a safety net for a silent sensor, weather and
            expiring power states, so the interval is the longest time without a run: a run came in between, so the
            next one is due one interval after it. """
        if self._event_driven() and self._last_run is not None:
            due = self._last_run + datetime.timedelta(seconds = self.interval)
            if self.ADapi.datetime(aware=True) < due - datetime.timedelta(seconds = 1):
                self._arm_run(due)
                return
        self._set_indoortemp()

    def _request_run(self) -> None:
        """ A report or a person wants a run: at once, or at the end of the minimum gap since the last run. A report
            inside the gap is never dropped, the waiting run reads the newest values. """
        now = self.ADapi.datetime(aware=True)
        self._arm_run(now if self._last_run is None else max(now, self._last_run + self.min_run_gap))

    def _arm_run(self, due) -> None:
        """ One waiting run per device; the earliest time wanted counts. """
        if self._run_timer is not None:
            if self._run_due <= due:
                return
            self.ADapi.cancel_timer(self._run_timer, silent = True)
        self._run_due = due
        self._run_timer = self.ADapi.run_in(self._waiting_run, math.ceil((due - self.ADapi.datetime(aware=True)).total_seconds()))

    def _waiting_run(self, **kwargs) -> None:
        self._run_timer = None
        self._set_indoortemp()

    def _mark_run(self) -> None:
        """ At the start of every run, whatever started it. The minimum gap counts from here, and a waiting run has
            nothing left to do: this run reads the same values. The daytime_increasing periods that apply are noted, and
            one that stopped applying starts its hold. """
        self._last_run = self.ADapi.datetime(aware=True)
        if self._run_timer is not None:
            self.ADapi.cancel_timer(self._run_timer, silent = True)
            self._run_timer = None
        self._increasing_now()
        self._spend_now()
        self._check_room_sensor()
        self._window_messages_over()

    def _window_temp_reported(self, entity, attribute, old, new, **kwargs) -> None:
        """ window_sensor_temp: a run when the value moved window_trigger_delta since the run that last used it. """
        value = to_float(new)
        if value is None or not self._reports_start_runs():
            return
        if self._window_at_run is None or round(abs(value - self._window_at_run), 3) >= self.window_trigger_delta:
            self._request_run()

    def _person_changed(self, entity, attribute, old, new, **kwargs) -> None:
        """ Periods only ask whether a person is home. Classic: only while a period with that person applies by the
            clock, so a person coming and going adds no classic runs (each run adds the full adjustment). """
        if (old == 'home') == (new == 'home'):
            return
        self._increasing_now()   # a period that stops applying now starts its hold at this moment, not at the run
        if self.controller != 'adaptive' and not self._person_period_now(entity):
            return
        self._request_run()

    def _person_period_now(self, person:str) -> bool:
        for period in self.daytime_savings + self.daytime_increasing:
            if person in (period.get('presence') or []):
                if 'start' not in period or 'stop' not in period:
                    return True
                if self.ADapi.now_is_between(period['start'], period['stop']):
                    return True
        return False

    def _schedule_period_runs(self) -> None:
        for value in self._period_clock_times():
            self._arm_period_time(value)

    def _period_clock_times(self) -> list:
        """ The clock times that start a run: every start and stop, the end of a period with a mode and only one of them,
            and (adaptive) the end of the hold after a daytime_increasing stop, where fan_only may be allowed again. """
        times = set(clock_times(self.daytime_savings + self.daytime_increasing))
        for period in self.daytime_savings + self.daytime_increasing:
            if period.get('mode') and (period.get('start') is None) != (period.get('stop') is None):
                if period.get('start') is None:
                    times.add(self._shift_clock(period['stop'], -MODE_WINDOW_HOURS))
                else:
                    times.add(self._shift_clock(period['start'], MODE_WINDOW_HOURS))
        if self.controller == 'adaptive' and self.increase_hold.total_seconds() > 0:
            for period in self.daytime_increasing:
                if period.get('stop') is not None and (period.get('start') is not None or period.get('mode')):
                    times.add(self._shift_clock(period['stop'], self.increase_hold.total_seconds() / 3600))
        times.discard(None)
        return sorted(times)

    def _arm_period_time(self, value:str) -> None:
        """ Waits for the next time this clock time comes, and is set again when it comes. """
        try:
            when = self.ADapi.parse_datetime(value)
            now = self.ADapi.datetime()
            while when <= now:
                when += datetime.timedelta(days = 1)
        except (ValueError, TypeError, NotImplementedError):
            self.ADapi.log(f"{self.heater}: period time '{value}' not understood. The period starts and stops at the next run.", level = 'WARNING')
            return
        self._period_wait(clock = value, when = when)

    def _period_wait(self, *args, **kwargs) -> None:
        """ Compares with the local wall clock in steps of at most PERIOD_WAIT_STEP, so the time holds on the days
            daylight saving time changes: 10:00 stays 10:00. A time inside the hour the clock skips comes right after the skip. """
        left = (kwargs['when'] - self.ADapi.datetime()).total_seconds()
        if left > 0:
            self.ADapi.run_in(self._period_wait, min(math.ceil(left), PERIOD_WAIT_STEP), clock = kwargs['clock'], when = kwargs['when'])
            return
        self._arm_period_time(kwargs['clock'])
        self._period_boundary()

    def _period_boundary(self) -> None:
        """ A period started or stopped: a decision point, so no minimum gap. The run comes a few seconds later, when
            now_is_between gives the new answer, and takes the place of any run that was waiting. """
        if self._run_timer is not None:
            self.ADapi.cancel_timer(self._run_timer, silent = True)
            self._run_timer = None
        self._arm_run(self.ADapi.datetime(aware=True) + datetime.timedelta(seconds = PERIOD_RUN_DELAY))

    # ------------------------------------------------------------------ #
    # Screens between runs: the room trigger (a report from the room sensor in use)
    # ------------------------------------------------------------------ #

    def _screen_target(self) -> float:
        """ The target the screen checks compare the room with. Controller adaptive with a target_table: the target
            of the controller's last run without its shifts (the table value), so the screens follow the target the
            room is steered to. Else, and before the first run: target_indoor_temp (classic and shadow always). """
        if self.controller == 'adaptive' and self.ctrl is not None and self.ctrl.cfg.target_table and self.ctrl.base_tgt is not None:
            return self.ctrl.base_tgt
        return self.target_indoor_temp

    def _room_warm(self, room:float) -> bool:
        """ The normal close condition of the runs: the room above target + 0.2 and no wind for 45 min. """
        return (
            room > self._screen_target() + 0.2
            and self.ADapi.datetime(aware=True) - self.last_windy_time > datetime.timedelta(minutes = 45)
        )

    def _heater_room_warm(self, room:float) -> bool:
        """ The heater's close condition: on vacation the room above target (no +0.2, no wind check, as the classic
            vacation branch), otherwise _room_warm. The outdoor check (screening_temp) is separate. """
        if self.vacation_state:
            return room > self._screen_target()
        return self._room_warm(room)

    def _screen_room(self):
        """ (room value, 'primary' / 'backup') for the room trigger, read only. Controller adaptive: the indoor sensor
            when it reported within its stale limit, else the backup plus the controller's learned bias, never the
            estimate. Classic and shadow: the sensor the classic run would use (_room_now). (None, None) without one. """
        if self.controller != 'adaptive' or self.ctrl is None:
            return self._room_now()
        room, age = self._sensor_reading(self.indoor_sensor_temp)
        if room is not None and age <= self.ctrl.room_stale:
            return room, 'primary'
        backup, age = self._sensor_reading(self.backup_indoor_sensor_temp)
        if backup is not None and age <= self.ctrl.backup_stale:
            return backup + (self.ctrl.backup_bias or 0.0), 'backup'
        return None, None

    def _room_screen_rule(self, room:float) -> bool:
        """ Whether the room trigger may try to close the screens now: the close rule of the run that is in control,
            on the raw room value. Classic and shadow: heaters (indoor and table mode) use the heater rule; an HVAC only
            in heat and not on vacation (cool, fan_only, off and the HVAC vacation rule are left to the run).
            Adaptive: the _controller_screens rule in every mode but cool (its target: _screen_target). """
        out_warm = self.weather.out_temp > self.screening_temp
        state = self.ADapi.get_state(self.heater, namespace = self.namespace)
        if self.controller == 'adaptive':
            if self.hvac:
                if state not in ('heat', 'fan_only', 'off'):
                    return False
                return out_warm and self._room_warm(room)
            if state is None or state in UNAVAIL:
                return False
            return out_warm and self._heater_room_warm(room)
        if self.hvac:
            if state != 'heat' or self.vacation_state:
                return False
            return out_warm and self._room_warm(room)
        return out_warm and self._heater_room_warm(room)

    def _room_screens(self, source:str) -> None:
        """ Room trigger, called from _room_reported: closes the screens between runs as soon as the room sensor in use
            says the room is warm, instead of up to one interval later. It only closes (Screen.try_screen_close, which
            applies rain, wind, Screen windows, not_when_home, lux and cloud cover): it never clears can_close_on_lux
            and never touches the setpoint, the HVAC mode or any state of the run. At most one attempt per
            ROOM_SCREEN_EVERY; a report from the sensor that is not in use is ignored. """
        if not getattr(self, 'screening', None) or self._automation_off() or self.windows_is_open or self._vacation_ended:
            return
        if self.target_indoor_temp is None:
            return
        room, picked = self._screen_room()
        if room is None or picked != source:
            return
        now = self.ADapi.get_now()
        if self._room_screen_last is not None and now - self._room_screen_last < ROOM_SCREEN_EVERY:
            return
        if not self._room_screen_rule(room):
            return
        self._room_screen_last = now
        for s in self.screening:
            s.try_screen_close()

    # ------------------------------------------------------------------ #
    # Reading sensors
    # ------------------------------------------------------------------ #

    def _sensor_stamp(self, entity):
        """ When the sensor last reported, or None: the latest of the stamps the entity has. A namespace other than
            Home Assistant may only have last_changed. Home Assistant sends AppDaemon no event for a report with an
            unchanged value, so the stamps can be one heartbeat old: room_sensor_stale_minutes is what allows for that. """
        latest = None
        for attribute in ('last_reported', 'last_updated', 'last_changed'):
            stamp = self.ADapi.get_state(entity, attribute = attribute, namespace = self.namespace)
            if not stamp:
                continue
            try:
                stamp = self.ADapi.convert_utc(stamp)
            except (TypeError, ValueError):
                continue
            if latest is None or stamp > latest:
                latest = stamp
        return latest

    def _sensor_age(self, entity):
        """ Time since the sensor last reported. """
        stamp = self._sensor_stamp(entity)
        if stamp is None:
            return datetime.timedelta(0)
        return self.ADapi.datetime(aware=True) - stamp

    def _note_room(self, source:str, entity) -> None:
        """ Adds the sensor's present report to the trend history when its report time is new. """
        value = to_float(self.ADapi.get_state(entity, namespace = self.namespace))
        if value is None:
            return
        now = self.ADapi.datetime(aware=True)
        stamp = self._sensor_stamp(entity) or now
        hist = self._room_hist[source]
        if hist and stamp <= hist[-1][0]:
            return
        hist.append((stamp, value))
        self._room_hist[source] = [(t, v) for t, v in hist if now - t <= TREND_KEEP]

    def _record_room(self) -> None:
        """ Every run, in every mode (also fan_only): a report with an unchanged value fires no state event. """
        if self.indoor_sensor_temp:
            self._note_room('primary', self.indoor_sensor_temp)
        if self.backup_indoor_sensor_temp:
            self._note_room('backup', self.backup_indoor_sensor_temp)

    def _room_rate(self) -> float:
        """ Room trend in degrees (of the sensor) per hour from the reports of the sensor in use, 0 when unknown
            (fewer than TREND_MIN_POINTS reports spanning TREND_MIN_SPAN within TREND_WINDOW). """
        rate = ls_slope_h(self._room_hist.get(self._in_source, []), self.ADapi.datetime(aware=True),
                          TREND_WINDOW.total_seconds(), TREND_MIN_SPAN.total_seconds(), TREND_MIN_POINTS)
        return 0.0 if rate is None else rate

    def _sun_share(self, sun:float, room) -> float:
        """ The part of the window sensor's correction (sun, degrees above target + window_offset) that may lower the
            setpoint (owner 2026-12-10). The sun on the window helps a room below the target up, so it must not turn the
            climate down then, nor while the room falls: none of it with the room at target - SUN_ROOM_BAND, all of it at
            the target (linear between); while the room falls (trend over SUN_FALL_SPAN or more below 0) no more than at
            the last run; an unknown trend counts as falling below the target and not at or above it. room None (no
            room sensor): all of it, as before. """
        if room is None:
            self._sun_used = sun
            return sun
        target = self.target_indoor_temp
        band = SUN_ROOM_BAND * self.unit_scale
        used = sun * min(1.0, max(0.0, (room - (target - band)) / band))
        rate = ls_slope_h(self._room_hist.get(self._in_source, []), self.ADapi.datetime(aware=True),
                          TREND_WINDOW.total_seconds(), SUN_FALL_SPAN.total_seconds(), TREND_MIN_POINTS)
        falling = rate < 0 if rate is not None else room < target
        if falling:
            used = min(used, self._sun_used or 0.0)
        self._sun_used = used
        return used

    def _trend_rule(self, in_temp:float) -> tuple[bool, bool]:
        """ Returns (hold, not_valid). hold: the room moves towards target and reaches it within trend_hold_hours
            at its present rate, so the setpoint is kept. not_valid: the room moves towards target too slowly (or at
            an unknown rate), or away from it: the learned setpoint is not forced. The direction comes from the
            time-based trend; while that is unknown, from the change since the last run. """
        target = self.target_indoor_temp
        rate = self._room_rate()
        direction = rate if rate != 0 else in_temp - self.prev_in_temp
        if (in_temp < target and direction > 0) or (in_temp > target and direction < 0):
            if rate != 0 and abs(target - in_temp) / abs(rate) <= self.trend_hold_hours:
                return True, False
            return False, True
        if rate != 0 and in_temp != target:
            return False, True
        return False, False

    def _room_now(self):
        """ (value, source) of the room sensor the run uses, with no side effects: the indoor sensor when it has a value
            and reported within room_stale, else the backup sensor ('backup', within backup_stale_s when that is set);
            without a usable backup the stale indoor value ('primary', better than nothing); (None, None) when there is
            no value at all. """
        in_temp = None
        if self.indoor_sensor_temp is not None:
            in_temp = to_float(self.ADapi.get_state(self.indoor_sensor_temp, namespace = self.namespace))
            stale = in_temp is not None and self._sensor_age(self.indoor_sensor_temp) > self.room_stale
            if in_temp is not None and not stale:
                return in_temp, 'primary'
        if self.backup_indoor_sensor_temp is not None:
            backup = to_float(self.ADapi.get_state(self.backup_indoor_sensor_temp, namespace = self.namespace))
            if backup is not None and not self._older_than(self.backup_indoor_sensor_temp, self.backup_stale_s):
                return backup, 'backup'
        return in_temp, ('primary' if in_temp is not None else None)

    def _older_than(self, entity, limit_s) -> bool:
        """ The sensor has not reported for limit_s seconds. Without a limit: False. """
        return limit_s is not None and self._sensor_age(entity).total_seconds() > limit_s

    def _window_reading(self):
        """ Classic: the window temperature, None when unavailable or silent for window_sensor_stale_minutes (if set). """
        value = to_float(self.ADapi.get_state(self.window_temp, namespace = self.namespace))
        if value is None or self._older_than(self.window_temp, self.window_stale_s):
            return None
        return value

    def get_in_temp(self):
        """ Indoor temperature from the indoor sensor. Uses the backup sensor when the indoor sensor
            is unavailable or has not reported within room_sensor_stale_minutes. None when there is no usable value.
            Remembers the sensor used (_in_source, for the trend) and logs the backup use. """
        in_temp, source = self._room_now()
        self._in_source = 'primary'
        if source == 'backup':
            self.ADapi.log(f"{self.heater}: using backup indoor temp {in_temp}", level = 'DEBUG')
            self._in_source = 'backup'
        return in_temp

    def get_heater_temp(self):
        """ Returns set heater temperature for the climate entity. """
        return to_float(self.ADapi.get_state(self.heater, attribute = 'temperature', namespace = self.namespace))

    def friendly_name(self) -> str:
        return self.ADapi.get_state(self.heater, attribute = 'friendly_name', namespace = self.namespace) or self.heater

    def _automation_off(self) -> bool:
        return bool(self.automate) and self.ADapi.get_state(self.automate, namespace = self.namespace) == 'off'

    def DaytimeIncreasing(self) -> tuple[bool, bool]:
        """ Checks if it is time during day to increase temperature.
            Also returns a boolean if is has been increased to prevent setting fan_only or cooling after increasing periode. """
        return self._increasing_now(), self._after_increase()

    def _increasing_now(self) -> bool:
        """ Whether a daytime_increasing period applies now (its times, mode and presence). Every run calls it (_mark_run),
            whatever the run does next, and so do house mode and person changes: the first run or event at which a period
            that applied no longer applies starts its hold (_increase_stopped). For the hold, a period also stops applying
            when daytime_savings start: they replace the increase. The value returned does not look at the savings. """
        doDaytimeIncreasing = False
        saving = self.DaytimeSaving()
        now = self.ADapi.datetime()
        # Overlapping periods (intended): the result is set by each period whose times apply, in list order, so a later
        # period with `presence` and nobody home turns the increase off again even when an earlier one switched it on.
        for index, daytime in enumerate(self.daytime_increasing):
            applies = False
            daytime = self._mode_period(daytime)
            if daytime is None:
                pass
            elif 'start' in daytime and 'stop' in daytime:
                if self.ADapi.now_is_between(daytime['start'], daytime['stop']):
                    doDaytimeIncreasing = True
                    if 'presence' in daytime:
                        doDaytimeIncreasing = self._anyone_home(daytime['presence'])
                    applies = doDaytimeIncreasing
            elif daytime.get('_always'):
                doDaytimeIncreasing = True
                if 'presence' in daytime:
                    doDaytimeIncreasing = self._anyone_home(daytime['presence'])
                applies = doDaytimeIncreasing
            applies = applies and not saving
            if applies:
                self._increase_on[index] = self._next_stop(daytime.get('stop'))
                self._increase_ended.pop(index, None)   # it applies again: the hold comes when it stops again
                self._increase_seen[index] = now
            elif index in self._increase_on:
                self._increase_stopped(index, self._increase_on.pop(index), self._increase_seen.pop(index, None))
        return doDaytimeIncreasing

    def _next_stop(self, stop):
        """ The clock stop of a period that applies now (today's, or tomorrow's for a period past midnight), local.
            None without a stop (a period that lasts as long as its mode) or when the time is not understood. """
        if stop is None:
            return None
        try:
            end = self.ADapi.parse_datetime(self._clock_str(stop))
        except (ValueError, TypeError, NotImplementedError):
            return None
        if end < self.ADapi.datetime():
            end += datetime.timedelta(days = 1)
        return end

    def _savings_start(self, after):
        """ The earliest clock start (local) after `after` of the daytime_savings periods that apply now by their times,
            mode and presence. None when no start time came after `after`: savings without times, or savings that a mode
            or presence event started after their start time. """
        if after is None:
            return None
        now = self.ADapi.datetime()
        first = None
        for period in self.daytime_savings:
            period = self._mode_period(period)
            if period is None or 'start' not in period or 'stop' not in period:
                continue
            if not self.ADapi.now_is_between(period['start'], period['stop']):
                continue
            if 'presence' in period and self._anyone_home(period['presence']):
                continue
            try:
                start = self.ADapi.parse_datetime(self._clock_str(period['start']))
            except (ValueError, TypeError, NotImplementedError):
                continue
            if start > now:
                start -= datetime.timedelta(days = 1)
            if after < start and (first is None or start < first):
                first = start
        return first

    def _increase_stopped(self, index:int, stop, seen) -> None:
        """ Period `index` applied at the last run or event (`seen`) and does not now. The hold counts from its clock stop
            when that has passed, or from the clock start of daytime_savings that came after `seen` (the savings replaced
            it), the earlier of the two; else from now: its mode or presence ended it early, or savings started by a mode
            or presence event. An HVAC in fan_only at this moment gets no hold (it is not heating). Adaptive: a run comes
            at the end of a hold that does not end at a clock time. """
        now = self.ADapi.datetime()
        moments = [t for t in (stop, self._savings_start(seen)) if t is not None and t <= now]
        since = min(moments) if moments else now
        if self.hvac and self.ADapi.get_state(self.heater, namespace = self.namespace) == 'fan_only':
            self._increase_ended.pop(index, None)
            return
        self._increase_ended[index] = since
        clock_end = since == stop and self.daytime_increasing[index].get('stop') is not None
        if self.controller == 'adaptive' and not clock_end and since + self.increase_hold > now:
            self.ADapi.run_in(self._hold_end, math.ceil((since + self.increase_hold - now).total_seconds()))

    def _hold_end(self, **kwargs) -> None:
        self._period_boundary()

    def _after_increase(self) -> bool:
        """ Within increase_hold_hours after a daytime_increasing period stopped applying: at its clock stop, or when its
            mode or presence or the start of daytime_savings ended it before that (_increase_stopped). The hold keeps an
            HVAC from heat -> fan_only also while the savings apply. A period whose times, mode and presence never held
            together has no hold. After a restart the app has not seen what came before: see _restart_hold. """
        if self.increase_hold.total_seconds() <= 0:
            return False
        now = self.ADapi.datetime()
        if self._spend_ended is not None and self._spend_ended <= now < self._spend_ended + self.increase_hold:
            return True   # heat pump: spend acts as an increase, and so does its end (_spend_now)
        for index, daytime in enumerate(self.daytime_increasing):
            since = self._increase_ended.get(index)
            if since is not None and since <= now < since + self.increase_hold:
                return True
            if self._restart_hold(daytime, now):
                return True
        return False

    def _restart_hold(self, period:dict, now) -> bool:
        """ Started (or restarted) after the last clock stop of the period and within the hold after it: the app has not
            seen the period, so its mode and presence now decide, the same gate as while it runs. The last stop may be
            yesterday's (a stop before midnight, asked after it). A period without a clock stop has none here, and a hold
            that a mode change or a person leaving started before the restart is not known. """
        stop = period.get('stop')
        if stop is None or ('start' not in period and not period.get('mode')):
            return False
        try:
            end = self.ADapi.parse_datetime(self._clock_str(stop))
        except (ValueError, TypeError, NotImplementedError):
            return False
        if end > now:
            end -= datetime.timedelta(days = 1)
        if not end <= now < end + self.increase_hold or self._started_local < end:
            return False
        if self._mode_period(period) is None:
            return False
        return 'presence' not in period or self._anyone_home(period['presence'])

    def DaytimeSaving(self) -> bool:
        doDaytimeSaving = False
        for daytime in self.daytime_savings:
            daytime = self._mode_period(daytime)
            if daytime is None:
                continue
            if 'start' in daytime and 'stop' in daytime:
                if self.ADapi.now_is_between(daytime['start'], daytime['stop']):
                    doDaytimeSaving = True
                    if 'presence' in daytime:
                        for presence in daytime['presence']:
                            if self.ADapi.get_state(presence, namespace = self.namespace) == 'home':
                                doDaytimeSaving = False

            elif 'presence' in daytime:
                doDaytimeSaving = True
                for presence in daytime['presence']:
                    if self.ADapi.get_state(presence, namespace = self.namespace) == 'home':
                        doDaytimeSaving = False

            elif daytime.get('_always'):
                doDaytimeSaving = True

        return doDaytimeSaving

    def _anyone_home(self, persons) -> bool:
        for person in persons:
            if self.ADapi.get_state(person, namespace = self.namespace) == 'home':
                return True
        return False

    # ------------------------------------------------------------------ #
    # House mode (periods with a `mode` key)
    # ------------------------------------------------------------------ #

    def _mode_event(self, event_name, data, **kwargs) -> None:
        """ MODE_CHANGE: follows the house mode and starts a run, so a period with that mode acts at once. """
        mode = track(data.get('mode') if isinstance(data, dict) else None, self._translations)
        if not mode or mode == self._tracked_mode:
            return
        self._tracked_mode = mode
        self._increasing_now()   # a period that stops applying now starts its hold at this moment, not at the run
        self._period_boundary()

    def _house_mode(self):
        """ The house mode: ModeManagement's current_mode (mode_app) when it has one, else the last house mode seen in a
            MODE_CHANGE event, else None (unknown matches no mode). """
        if self.mode_app_name:
            app = self.ADapi.get_app(self.mode_app_name)
            mode = getattr(app, 'current_mode', None) if app is not None else None
            if isinstance(mode, str) and mode:
                return mode
            if app is None and not self._mode_app_missing_logged:
                self._mode_app_missing_logged = True
                self.ADapi.log(f"{self.heater}: mode_app '{self.mode_app_name}' not found. Following MODE_CHANGE events only.", level = 'WARNING')
        return self._tracked_mode

    def _mode_period(self, period:dict):
        """ The period as it applies now, or None when it does not. Without a `mode` it is the period itself. With one, the
            house mode must match; a period with only `stop` starts MODE_WINDOW_HOURS before it, one with only `start` ends
            that long after it, and one with neither lasts as long as the mode (marked `_always`). """
        modes = period.get('mode')
        if not modes:
            return period
        if self._translations is None or not mode_matches(self._house_mode(), modes, self._translations):
            return None
        start, stop = period.get('start'), period.get('stop')
        if start is None and stop is None:
            return {**period, '_always': True}
        if start is None:
            start = self._shift_clock(stop, -MODE_WINDOW_HOURS)
        elif stop is None:
            stop = self._shift_clock(start, MODE_WINDOW_HOURS)
        if start is None or stop is None:
            return None
        return {**period, 'start': self._clock_str(start), 'stop': self._clock_str(stop)}

    @staticmethod
    def _clock_str(value):
        """ YAML 1.1 reads an unquoted 22:00:00 as the number 79200: back to a clock string. """
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 86400:
            return f"{value // 3600:02d}:{value % 3600 // 60:02d}:{value % 60:02d}"
        return value

    def _shift_clock(self, value, hours:float):
        """ A clock time moved by hours (over midnight), as HH:MM:SS; None when the time is not understood. """
        try:
            at = self.ADapi.parse_time(self._clock_str(value))
        except (ValueError, TypeError, NotImplementedError):
            self.ADapi.log(f"{self.heater}: period time '{value}' not understood.", level = 'WARNING')
            return None
        seconds = (at.hour * 3600 + at.minute * 60 + at.second + int(round(hours * 3600))) % 86400
        return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"

    # ------------------------------------------------------------------ #
    # Notifications
    # ------------------------------------------------------------------ #

    def _window_notifications(self, in_temp, target = None) -> None:
        """ Once per window event: 'Window open' when a window has been open WINDOW_NOTIFY_AFTER, the room is below the
            target - 0.3 and has fallen WINDOW_COLD_DROP since the opening (x unit_scale; owner; before 1.6.0 it came as
            soon as the room was below the line, so a room already there got it at once), 'getting hot' after all closed. target: the effective target of the controller;
            None: target_indoor_temp, 0.5 lower during daytime_savings. """
        if in_temp is None or self.notify_app is None:
            return
        out_temp = self.weather.out_temp
        if target is None:
            target = self.target_indoor_temp - (0.5 * self.unit_scale if self.DaytimeSaving() else 0.0)
        if (
            self.windows_is_open
            and self.notify_cold_armed
            and in_temp < target - WINDOW_COLD_BELOW * self.unit_scale
            and self._window_cold_due(in_temp)
        ):
            self.notify_app.send_notification(
                message = f"Window near {self.friendly_name()} is open and the inside temperature is {round(in_temp, 1)}°, target {round(target, 1)}°",
                message_title = "Window open",
                message_recipient = self.recipients,
                also_if_not_home = False,
                wait_until_home = True,
                max_wait_hours = WINDOW_NOTIFY_WAIT,
                data = {'tag': f"window_open_{self.heater}"}
            )
            self.notify_cold_armed = False
            self._set_window_told('window_open_told', True)
        elif (
            not self.windows_is_open
            and self.notify_hot_armed
            and in_temp >= self.target_indoor_temp + self.getting_hot_offset
            and out_temp > self.getting_cold
        ):
            self.notify_app.send_notification(
                message = f"No Window near {self.friendly_name()} is open and it is getting hot inside! {in_temp}°",
                message_title = "Window closed",
                message_recipient = self.recipients,
                also_if_not_home = False,
                wait_until_home = True,
                max_wait_hours = WINDOW_NOTIFY_WAIT,
                data = {'tag': f"window_hot_{self.heater}"}
            )
            self.notify_hot_armed = False
            self._set_window_told('window_hot_told', True)

    def _window_messages_over(self, closed:bool = False) -> None:
        """ Every run (an opened window starts one) and when all windows closed: clears a window message whose condition is
            over, on the phones and in a notify app that still holds it. 'Window open': all windows closed (closed: just
            seen; else, as after a restart, every sensor must say so). 'Window closed' (getting hot): a window opened, or the
            room HOT_OVER_BELOW under the line. """
        if 'window_open_told' in self._window_told and (
            closed or all(self.ADapi.get_state(w, namespace = self.namespace) == 'off' for w in self.windowsensors)
        ):
            self._set_window_told('window_open_told', False)
            self._clear_notification("Window open", f"window_open_{self.heater}")
        if 'window_hot_told' in self._window_told:
            room = self._room_now()[0]
            if room is None and self.target_mode == 'table':   # the reading the message was based on (_table_cycle)
                room = to_float(self.ADapi.get_state(self.heater, attribute = 'current_temperature', namespace = self.namespace))
            line = self.target_indoor_temp + self.getting_hot_offset - HOT_OVER_BELOW * self.unit_scale
            if self.windows_is_open or (room is not None and room < line):
                self._set_window_told('window_hot_told', False)
                self._clear_notification("Window closed", f"window_hot_{self.heater}")

    def _clear_notification(self, title:str, tag:str) -> None:
        if self.notify_app is not None:
            self.notify_app.send_notification(
                message = 'clear_notification',
                message_title = title,
                message_recipient = self.recipients,
                also_if_not_home = True,       # also who left after getting it
                data = {'tag': tag}
            )

    def _check_room_sensor(self) -> None:
        """ Every run: logs a change between the indoor sensor and its backup, and tells once per dropout (WARNING and a
            notification) when the indoor sensor has been unavailable or silent for ROOM_SILENT_NOTIFY. When it reports
            again the notification is cleared from the phones and the next dropout can tell again. """
        if self.indoor_sensor_temp is None:
            return
        now = self.ADapi.datetime(aware=True)
        has_value = to_float(self.ADapi.get_state(self.indoor_sensor_temp, namespace = self.namespace)) is not None
        if has_value:
            self._room_ok_at = now - self._sensor_age(self.indoor_sensor_temp)
        silent = now - self._room_ok_at

        source = self._screen_room()[1]    # None (the estimate): logged by the controller
        if source is not None and source != self._room_source:
            self._room_source = source
            if source == 'backup':
                text = (f"no report from {self.indoor_sensor_temp} for {int(silent.total_seconds() // 60)} min. "
                        f"Using the backup {self.backup_indoor_sensor_temp}.")
            else:
                text = f"{self.indoor_sensor_temp} is in use again."
            self.ADapi.log(f"{self.heater}: {text}", level = 'INFO')

        if silent < max(ROOM_SILENT_NOTIFY, self.room_stale):
            if self._room_silent_told and has_value:   # no value: the app just restarted, the sensor is not back
                self._set_room_silent_told(False)
                self._clear_notification("Room sensor silent", f"room_sensor_{self.heater}")
            return
        if self._room_silent_told or self._automation_off():
            return
        self._set_room_silent_told(True)
        hours = int(silent.total_seconds() // 3600)
        use = f" The backup sensor {self.backup_indoor_sensor_temp} is used." if source == 'backup' else ""
        self.ADapi.log(f"{self.heater}: {self.indoor_sensor_temp} has not reported for {hours} hours. Check its battery "
                       f"or connection.{use}", level = 'WARNING')
        if self.notify_app is not None:
            self.notify_app.send_notification(
                message = f"The room sensor {self.indoor_sensor_temp} for {self.friendly_name()} has not reported for {hours} hours.{use}",
                message_title = "Room sensor silent",
                message_recipient = self.recipients,
                also_if_not_home = False,
                deliver = 'daytime',
                wait_until_home = True,
                max_wait_hours = 0,            # no limit: it is cleared when the sensor is back
                data = {'tag': f"room_sensor_{self.heater}"}
            )

    def _set_room_silent_told(self, told:bool) -> None:
        self._room_silent_told = told
        self._store_told('room_silent_told', told)

    def _set_window_told(self, key:str, told:bool) -> None:
        if told:
            self._window_told.add(key)
        else:
            self._window_told.discard(key)
        self._store_told(key, told)

    def _store_told(self, key:str, told:bool) -> None:
        if self.store is None:
            return
        device = self.store.device(self.heater)
        if told:
            device[key] = True
        else:
            device.pop(key, None)
        self.store.save()

    def _window_cold_due(self, in_temp:float) -> bool:
        """ 'Window open' timing: open at least WINDOW_NOTIFY_AFTER and the room WINDOW_COLD_DROP below its value at the
            opening (when that is unknown, e.g. open at startup: the first value seen here). """
        now = self.ADapi.datetime(aware=True)
        if self._window_open_room is None:
            self._window_open_room = in_temp
        if self._window_opened_at is None:
            self._window_opened_at = now
        if now - self._window_opened_at < WINDOW_NOTIFY_AFTER:
            return False
        return round(self._window_open_room - in_temp, 3) >= WINDOW_COLD_DROP * self.unit_scale

    # ------------------------------------------------------------------ #
    # Manual mode (owner 2026-12-20)
    # ------------------------------------------------------------------ #

    def _note_write(self) -> None:
        """ Every command that changes the climate's setpoint or mode: the change that follows is not one by hand. """
        self._write_at = self.ADapi.datetime(aware=True)

    def _climate_settled(self, entity, attribute, old, new, **kwargs) -> None:
        """ The climate's mode (attribute 'state') or setpoint stayed MANUAL_SETTLE_S at a new value. Changed more than
            MANUAL_ECHO_S after this device last wrote the climate, it was changed by hand (or by another app or the maker's
            app: they cannot be told apart) and manual mode holds it. Not counted: a change from or to `off` (a climate
            turned off by hand is left alone; turned on again it is under normal control), a setpoint that appears or
            goes with a mode change, a value the device sent itself, and changes while a window is open, on vacation, with
            the house in away mode or with `automate` off. Turning the climate off ends manual mode. """
        changed_at = self.ADapi.datetime(aware=True) - datetime.timedelta(seconds = MANUAL_SETTLE_S)
        if self._write_at is not None and (changed_at - self._write_at).total_seconds() < MANUAL_ECHO_S:
            return
        state = self.ADapi.get_state(self.heater, namespace = self.namespace)
        if attribute == 'state':
            if new == 'off':
                if self._manual is not None:
                    self._manual_end('turned off')
                return
            if not self.hvac or old not in MANUAL_MODES or new not in MANUAL_MODES or old == new:
                return
            what = f"mode {new}"
        else:
            value, before = to_float(new), to_float(old)
            if value is None or before is None or value == before or state is None or state == 'off' or state in UNAVAIL:
                return
            if self._last_commanded is not None and value == self._last_commanded:
                return
            what = f"setpoint {value}"
        if self._automation_off() or self.windows_is_open or self.vacation_state or self._house_away():
            return
        self._manual_start(what)

    def _house_away(self) -> bool:
        """ The house is in the away mode (ModeManagement's current_mode with mode_app, else the last MODE_CHANGE). """
        mode = self._house_mode() if self.mode_app_name else None
        if mode is None:
            mode = self._manual_house_mode
        return mode_matches(mode, ['away'], self._manual_translations)

    def _manual_mode_event(self, event_name, data, **kwargs) -> None:
        """ MODE_CHANGE: the away mode ends manual mode at once (owner: away = nobody home). """
        mode = track(data.get('mode') if isinstance(data, dict) else None, self._manual_translations)
        if not mode:
            return
        self._manual_house_mode = mode
        if self._manual is not None and mode_matches(mode, ['away'], self._manual_translations):
            self._manual_end('house mode away')
            self._period_boundary()

    def _manual_switch(self, entity, attribute, old, new, **kwargs) -> None:
        """ manual_control turned by the user: off ends manual mode, on starts it with the climate's present setpoint and
            mode. The device's own writes find the state they set and do nothing. """
        if new == 'off' and self._manual is not None:
            self._manual_end('manual_control turned off')
            self._period_boundary()
        elif new == 'on' and self._manual is None:
            state = self.ADapi.get_state(self.heater, namespace = self.namespace)
            if (self._automation_off() or self.windows_is_open or self.vacation_state or self._house_away()
                    or state is None or state == 'off' or state in UNAVAIL):
                self.ADapi.log(f"{self.heater}: manual_control turned on, but the climate is under its window, vacation, "
                               "away or off rule now (or automate is off): no manual mode.", level = 'INFO')
                self._set_manual_switch('off')
                return
            self._manual_start('manual_control turned on')

    def _set_manual_switch(self, value:str) -> None:
        if not self.manual_control or self.ADapi.get_state(self.manual_control, namespace = self.namespace) in (value, None):
            return
        self.ADapi.call_service(f"input_boolean/turn_{value}",
            entity_id = self.manual_control,
            namespace = self.namespace
        )

    def _manual_start(self, what:str) -> None:
        """ Holds the climate's setpoint and mode as they are now until _manual_until(). A new change by hand while it
            holds starts it again from that change. The night lowering is already done when the change comes during a
            daytime_savings period with a `mode` (the hand value wins then). """
        now = self.ADapi.datetime()
        first = self._manual is None
        self._manual = {
            'setpoint': self.get_heater_temp(),
            'until': self._manual_until(now),
            'night_done': self._mode_savings_now(),
        }
        self.heater_temp_last_changed = self.ADapi.datetime(aware=True)   # classic learns nothing of the hand setpoint
        self._clear_power_offset()
        if self._manual_timer is not None:
            self.ADapi.cancel_timer(self._manual_timer, silent = True)
            self._manual_timer = None
        self._manual_wait()
        self.ADapi.log(f"{self.heater}: manual mode: {what} by hand, held until "
                       f"{self._manual['until'].strftime('%a %H:%M')} (or the end of the savings then).", level = 'INFO')
        if first:
            self._set_manual_switch('on')
        self._manual_apply(self.ADapi.get_state(self.heater, namespace = self.namespace))

    def _manual_end(self, reason:str) -> None:
        """ Back to normal control from the next run. The adaptive controller starts again from the climate's setpoint
            without integrating the time in manual mode (IndoorController.resume). """
        if self._manual is None:
            return
        self._manual = None
        if self._manual_timer is not None:
            self.ADapi.cancel_timer(self._manual_timer, silent = True)
            self._manual_timer = None
        self.heater_temp_last_changed = self.ADapi.datetime(aware=True)
        self._table_sig = None
        if self.ctrl is not None:
            self.ctrl.resume(self.ADapi.datetime(aware=True))
        self.ADapi.log(f"{self.heater}: manual mode ended ({reason}).", level = 'INFO')
        self._set_manual_switch('off')

    def _manual_until(self, now):
        """ The next MANUAL_END_CLOCK (local, 04:00). Manual mode ends then, or, when daytime_savings apply at that moment
            (by their times, mode and presence, as DaytimeSaving), at the first run after they stop applying, so the
            normal start after the night savings comes as usual (_manual_run). """
        end = now.replace(hour = MANUAL_END_CLOCK, minute = 0, second = 0, microsecond = 0)
        if end <= now:
            end += datetime.timedelta(days = 1)
        return end

    def _manual_wait(self, **kwargs) -> None:
        """ Waits for the end of manual mode against the local wall clock (steps of at most PERIOD_WAIT_STEP, as the
            period times, so 04:00 stays 04:00 on the days daylight saving time changes), then a run ends it. """
        self._manual_timer = None
        if self._manual is None:
            return
        left = (self._manual['until'] - self.ADapi.datetime()).total_seconds()
        if left > 0:
            self._manual_timer = self.ADapi.run_in(self._manual_wait, min(math.ceil(left), PERIOD_WAIT_STEP))
            return
        self._period_boundary()

    def _mode_savings_now(self) -> bool:
        """ A daytime_savings period with a `mode` (night, away) applies now by its mode, clock times and presence. """
        for period in self.daytime_savings:
            if not period.get('mode'):
                continue
            applied = self._mode_period(period)
            if applied is None:
                continue
            if 'start' in applied and 'stop' in applied:
                if not self.ADapi.now_is_between(applied['start'], applied['stop']):
                    continue
            elif not applied.get('_always'):
                continue
            if 'presence' in applied and self._anyone_home(applied['presence']):
                continue
            return True
        return False

    def _manual_run(self) -> bool:
        """ Every run while manual mode holds: True when the run is manual mode's (nothing else runs, nothing is
            learned). A window open, vacation, the climate off, the house in away mode or the end time end it, and the
            run goes on as a normal one. """
        if self._manual is None:
            return False
        if self._automation_off():
            return True
        state = self.ADapi.get_state(self.heater, namespace = self.namespace)
        reason = None
        if self.windows_is_open:
            reason = 'window open'
        elif self.vacation_state:
            reason = 'vacation'
        elif state == 'off':
            reason = 'turned off'
        elif self._house_away():
            reason = 'house mode away'
        elif self.ADapi.datetime() >= self._manual['until'] and not self.DaytimeSaving():
            reason = 'end of the night'
        if reason is not None:
            self._manual_end(reason)
            return False
        if state is None or state in UNAVAIL:
            return True
        self._manual_apply(state)
        return True

    def _manual_apply(self, state) -> None:
        """ What manual mode still does: lowers the hand setpoint once when a daytime_savings period with a `mode` starts
            (never raises it), applies the ElectricalManagement `reduce` state and goes back to the hand setpoint after it,
            and keeps the setpoint at vacation_temp or above in heat (frost). Screens and the HVAC silence fan mode as
            usual. No hvac mode is sent. """
        m = self._manual
        if m is None or state is None or state == 'off' or state in UNAVAIL:
            return
        heating = state == 'heat' or not self.hvac
        if not m['night_done'] and self._mode_savings_now():
            m['night_done'] = True
            lower = self._manual_night_setpoint(m['setpoint']) if heating else None
            if lower is not None and round_half(lower) < m['setpoint']:
                self.ADapi.log(f"{self.heater}: manual mode: night savings, setpoint {m['setpoint']} lowered to "
                               f"{round_half(lower)}.", level = 'INFO')
                m['setpoint'] = round_half(lower)
        if self.hvac:
            self._silence()
        self._controller_screens(self._room_now()[0], state)
        hold = m['setpoint']
        if hold is None or (self.hvac and state not in ('heat', 'cool')):
            return
        want = hold
        if self.power_state == 'reduce':
            if self.target_mode == 'table' and heating:
                want = min(hold, self._reduce_temperatures()[1])
            else:
                want = hold + self._power_offset('cool' if state == 'cool' else 'heat')
        if heating and self.vacation_temp is not None:
            want = max(want, self.vacation_temp)   # owner: never below vacation_temp by hand (frost)
        want = round_half(want)
        if self.get_heater_temp() != want:
            self._send_temperature(want)

    def _manual_night_setpoint(self, hold):
        """ The setpoint manual mode goes down to when night (or away) savings start: the hand setpoint minus the
            savings shift in indoor mode, the table's savings setpoint in table mode. None when unknown. """
        if hold is None:
            return None
        if self.target_mode == 'table':
            if not self.weather.out_temp_known:
                return None
            room = self._room_now()[0]
            return min(hold, self._table_setpoint(room, vacation = False, room = room))
        return hold - self._shift(SHIFT_DAY)

    # ------------------------------------------------------------------ #
    # Main cycle
    # ------------------------------------------------------------------ #

    def _note_entity_state(self) -> None:
        """ Logs once per problem (not every run) when the climate entity is missing or unavailable, and once when it is back. """
        state = self.ADapi.get_state(self.heater, namespace = self.namespace)
        problem = 'missing' if state is None else ('unavailable' if state in UNAVAIL else None)
        if problem == self._entity_problem:
            return
        previous, self._entity_problem = self._entity_problem, problem
        if problem == 'missing':
            self.ADapi.log(f"{self.heater}: the entity does not exist in namespace '{self.namespace}'. Nothing is controlled until it exists. Check 'climate'.", level = 'WARNING')
        elif problem == 'unavailable':
            self.ADapi.log(f"{self.heater}: the entity is {state}. Waiting for it to come back.", level = 'INFO')
        elif previous is not None:
            self.ADapi.log(f"{self.heater}: the entity is back ({state}).", level = 'INFO')

    def _set_indoortemp(self, **kwargs) -> None:
        if 'classic_only' not in kwargs:
            self._mark_run()
            self._power_run = bool(kwargs.get('power_run'))   # shadow: the classic run inside keeps it
            if self._manual_run():
                return
            if self._turn_on_waits():
                return
        if self.ctrl is not None and 'classic_only' not in kwargs:
            self._controller_cycle()
            return
        if self._automation_off():
            return
        self._note_entity_state()
        if self.target_mode == 'table':
            self._table_cycle()
            return
        if self._vacation_keep_off_run(self.ADapi.get_state(self.heater, namespace = self.namespace)):
            return

        in_temp = self.get_in_temp()
        if in_temp is None:
            return
        self._record_room()
        heater_temp = self.get_heater_temp()
        if heater_temp is None:
            return
        self._window_notifications(in_temp)
        if self.ADapi.get_state(self.heater, namespace = self.namespace) == 'off':
            # owner 2026-12-18: an off heater is left alone, as in table mode. Setpoints sent to it climbed while the room
            # cooled, and the top value was learned. A cold start ends: the heater was turned off.
            self._end_cold_start()
            return

        shifted = False   # target moved by daytime increasing/saving: do not learn the setpoint
        doDaytimeIncreasing, afterDaytimeIncrease = self.DaytimeIncreasing()
        saving = self.DaytimeSaving()
        if doDaytimeIncreasing and not saving:   # savings replace an increase, they do not add to it
            in_temp -= self._shift(SHIFT_INCREASE)
            shifted = True

        if saving:
            in_temp += self._shift(SHIFT_DAY)
            shifted = True
        else:
            # Correct indoor temp when high amount of wind
            if self.ADapi.datetime(aware=True) - self.last_windy_time < datetime.timedelta(minutes = 30):
                in_temp -= 0.3 # Trick indoor temp sensor to set temp a bit higher

            # Correct indoor temp when rain
            elif self.weather.rain >= self.rain_level:
                in_temp -= 0.3 # Trick indoor temp sensor to set temp a bit higher

        learn = False
        if self.windows_is_open:
            new_temperature = self._window_open_temp()
            self._clear_power_offset()
            self._vacation_ended = False

        elif self.vacation_state:
            new_temperature = self.vacation_temp
            self._clear_power_offset()
            if in_temp > self.target_indoor_temp:
                if self.weather.out_temp > self.screening_temp:
                    for s in self.screening:
                        s.try_screen_close()
            else:
                # Room not warm: an armed close attempt must not wait for the next bright moment (as the HVAC run)
                for s in self.screening:
                    s.can_close_on_lux = False
        elif self._vacation_ended:
            new_temperature = self._after_vacation(in_temp)
        else:
            new_temperature = self._after_window(in_temp)
            if new_temperature is None:
                new_temperature = self._indoor_setpoint(heater_temp = heater_temp, in_temp = in_temp)
                learn = not shifted and self.power_state == 'normal'

                # Check if it is hot inside
            if (
                in_temp > self.target_indoor_temp + 0.2
                and self.ADapi.datetime(aware=True) - self.last_windy_time > datetime.timedelta(minutes = 45)
            ):
                if self.weather.out_temp > self.screening_temp:
                    for s in self.screening:
                        s.try_screen_close()
            else:
                # Room not warm (or wind within 45 min): stop waiting for lux, as the HVAC run does
                for s in self.screening:
                    s.can_close_on_lux = False

        self.updateClimateTemperature(heater_temp = heater_temp, new_temperature = new_temperature, learn = learn)

    def _clear_power_offset(self) -> None:
        self._applied_offset = 0.0
        self._base_setpoint = None

    def _indoor_setpoint(self, heater_temp:float, in_temp:float, mode:str = 'heat') -> float:
        """ Indoor mode setpoint. In 'normal' the setpoint follows the indoor sensor. In a power state
            the setpoint is held at the value from before the state plus the state's offset, so the
            regulation does not work against the saving and nothing is learned. """
        offset = self._power_offset(mode)
        cold = self._cold_start and mode == 'heat'
        if offset == 0:
            base = heater_temp
            if self._applied_offset != 0 and self._base_setpoint is not None:
                if self._last_commanded is not None and heater_temp != self._last_commanded:
                    base = heater_temp - self._applied_offset   # changed by hand during the state
                else:
                    base = self._base_setpoint
            self._clear_power_offset()
            if cold:
                return self._cold_start_step(base, in_temp)
            if self._power_run and mode == 'heat':
                # owner 2026-12-18: a run started by a power-state change only takes the offset off. The room adjustment
                # stays with the other runs: each run adds the whole room error, so a state that flips would multiply it.
                return round_half(base)
            new_temperature = self.adjust_set_temperature_by(heater_set_temp = base, in_temp = in_temp)
            if self.target_mode != 'indoor':
                return new_temperature
            return round_half(new_temperature)   # indoor mode: the whole move at once, on the 0.5 grid

        if self._applied_offset == 0 or self._base_setpoint is None:
            self._base_setpoint = heater_temp
        elif self._last_commanded is not None and heater_temp != self._last_commanded:
            self._base_setpoint = heater_temp - self._applied_offset   # changed by hand during the state
        if cold:
            self._base_setpoint = self._cold_start_step(self._base_setpoint, in_temp)
        self._applied_offset = offset
        self.prev_in_temp = in_temp
        return self._base_setpoint + offset

    # ------------------------------------------------------------------ #
    # After a vacation (indoor mode): cold start, way down
    # ------------------------------------------------------------------ #

    def _note_vacation_end(self) -> None:
        if self.target_mode == 'indoor':
            self._vacation_ended = True

    def _end_cold_start(self) -> None:
        if self._cold_start:
            self._boost_in_unit = True
        self._cold_start = False
        self._cold_start_since = None

    def _held_heat_setpoint(self):
        """ The setpoint the heater holds now without a power-state offset (None with an open window or in table mode). """
        heater_temp = self.get_heater_temp()
        if self.target_mode != 'indoor' or self.windows_is_open or heater_temp is None:
            return None
        return heater_temp - self._applied_offset

    # ------------------------------------------------------------------ #
    # After an open window (classic indoor-mode heater): back to the setpoint held before
    # ------------------------------------------------------------------ #

    def _note_window_return(self) -> None:
        """ The first window opens. owner: a classic indoor-mode heater goes back to the setpoint it holds now (without
            the power-state offset) in the first run after all windows are closed, instead of climbing from the
            open-window setpoint for hours. A cold start that the window ends is noted instead: its way down is the
            setpoint to go back to. Not on vacation (the heater holds the vacation setpoint), and not while an
            earlier value still waits to be sent (the heater holds the open-window setpoint then). Memory only. """
        if self.hvac or self.controller != 'classic' or self.target_mode != 'indoor':
            return
        if self.vacation_state or self._vacation_ended or self._window_return is not None or self._window_return_cold:
            return
        if self._cold_start:
            self._window_return_cold = True
        else:
            self._window_return = self._held_heat_setpoint()

    def _forget_window_return(self) -> None:
        self._window_return = None
        self._window_return_cold = False

    def _after_window(self, in_temp:float):
        """ The first run with all windows closed: the remembered setpoint (after a cold start that the window ended:
            _cold_start_goal()), with no minus 1 and with the power-state offset of this moment, kept the way
            _indoor_setpoint keeps it. Then it is forgotten: later runs follow the normal rules, the hour without a
            raise after a close included. None when nothing is remembered. """
        goal, cold = self._window_return, self._window_return_cold
        self._forget_window_return()
        if self.controller != 'classic' or (goal is None and not cold):
            return None
        if cold:
            goal = self._cold_start_goal()
        offset = self._power_offset()
        if offset == 0:
            self._clear_power_offset()
        else:
            self._base_setpoint = goal
            self._applied_offset = offset
        self.prev_in_temp = in_temp
        return goal + offset

    def _lowest_heat(self) -> float:
        """ Heater: the climate's min_temp (max_setpoint_drop is for HVAC). """
        return self.min_temp

    def _max_temp(self):
        return to_float(self.ADapi.get_state(self.heater, attribute = 'max_temp', namespace = self.namespace))

    def _learned_ceiling(self):
        """ The learned setpoint for the present weather, None without learned data. """
        if self.store is None or not self.store.device(self.heater).get('data'):
            return None
        return self._getHeatingTempFromPersisten()[0]

    def _after_vacation(self, in_temp:float) -> float:
        """ The first run after a vacation ended. Room at least cold_start_deficit below target: the cold start setpoint
            target + the deficit (at most COLD_START_MAX above target and the climate's max_temp), held by
            _cold_start_step. Else the restart setpoint as after fan_only: the setpoint held before the vacation, at
            most the learned setpoint (without learned data: the target) minus 1, not below _lowest_heat(). """
        self._vacation_ended = False
        deficit = self.target_indoor_temp - in_temp
        if deficit >= self.cold_start_deficit:
            start = self.target_indoor_temp + min(deficit, COLD_START_MAX * self.unit_scale)
            max_temp = self._max_temp()
            if max_temp is not None:
                start = min(start, max_temp)
            self._cold_start = True
            self._cold_start_since = self.ADapi.datetime(aware=True)
            self.ADapi.log(f"{self.heater}: vacation ended with the room {round(deficit, 1)} below target: "
                           f"cold start at {round_half(start)} until the room is near the target.", level = 'INFO')
            self.prev_in_temp = in_temp
            return round_half(start)
        learned = self._learned_ceiling()
        temp = (learned if learned is not None else self.target_indoor_temp) - 1
        if self._heat_setpoint_before_vacation is not None:
            temp = min(temp, self._heat_setpoint_before_vacation)
        self._heat_setpoint_before_vacation = None
        self.prev_in_temp = in_temp
        return round_half(max(temp, self._lowest_heat()))

    def _cold_start_step(self, current:float, in_temp:float) -> float:
        """ While the cold start runs: the setpoint is held until the room is within COLD_BACK_WITHIN of target, or
            COLD_START_MAX_TIME after the vacation end; then one move to _cold_start_goal() and the normal rules. """
        self.prev_in_temp = in_temp
        if (
            in_temp < self.target_indoor_temp - COLD_BACK_WITHIN * self.unit_scale
            and self.ADapi.datetime(aware=True) - self._cold_start_since < COLD_START_MAX_TIME
        ):
            return current
        self._end_cold_start()
        return self._cold_start_goal()

    def _cold_start_goal(self) -> float:
        """ The way down after a cold start: the lower of the setpoint held before the vacation and the learned setpoint
            (the one that exists, else target + COLD_GOAL_ABOVE), not below _lowest_heat(), not above max_temp. """
        held, learned = self._heat_setpoint_before_vacation, self._learned_ceiling()
        self._heat_setpoint_before_vacation = None
        known = [v for v in (held, learned) if v is not None]
        goal = min(known) if known else self.target_indoor_temp + COLD_GOAL_ABOVE * self.unit_scale
        goal = max(goal, self._lowest_heat())
        max_temp = self._max_temp()
        if max_temp is not None:
            goal = min(goal, max_temp)
        self.ADapi.log(f"{self.heater}: cold start ended, setpoint {round_half(goal)}.", level = 'INFO')
        return round_half(goal)

    def updateClimateTemperature(self, heater_temp, new_temperature, learn:bool = True) -> None:
        """ Updates climate with new temperature and learns the setpoint when it has been stable. """
        if heater_temp != round_half(new_temperature):
            self._send_temperature(round_half(new_temperature))
        elif (
            learn
            and self.store is not None
            and self.weather.out_temp_known   # the outdoor bucket would be the startup default
            and self.ADapi.datetime(aware=True) - self.heater_temp_last_changed > datetime.timedelta(hours = 2)
            and self.ADapi.datetime(aware=True) - self.heater_temp_last_registered > datetime.timedelta(hours = 2)
            and self._may_learn()
        ):
            self._registerHeatingtemp(heater_temp = new_temperature)
            self.heater_temp_last_registered = self.ADapi.datetime(aware=True)

    def _may_learn(self) -> bool:
        return not self._cold_start

    def _send_temperature(self, temperature:float) -> None:
        self._note_write()
        self.ADapi.call_service('climate/set_temperature',
            entity_id = self.heater,
            temperature = temperature,
            namespace = self.namespace
        )
        self._last_commanded = temperature
        self.heater_temp_last_changed = self.ADapi.datetime(aware=True)

    def adjust_set_temperature_by(self, heater_set_temp:float, in_temp:float) -> float:
        """ Calculates if heater temperature needs to be adjusted based on temperatures.
            Returns adjusted temperature. """
        new_temperature:float = heater_set_temp
        adjust_temp_by:float = 0
        now = self.ADapi.datetime(aware=True)

        if self.window_temp is not None:
            window_temp = self._window_reading()
            if window_temp is None:
                window_temp = self.target_indoor_temp + self.window_offset
                self.ADapi.log(f"{self.window_temp} has no temperature. Probably offline", level = 'DEBUG')

            sun = max(0.0, window_temp - (self.target_indoor_temp + self.window_offset))
            adjust_temp_by = -round(self._sun_share(sun, in_temp), 1)

        adjust_temp_by += round(self.target_indoor_temp - in_temp, 1)

        # Deliberate asymmetry: small drops are rounded up to -0.5 after 30 min, small rises wait
        if (
            now - self.heater_temp_last_changed > datetime.timedelta(minutes = 30)
            and adjust_temp_by < 0
            and adjust_temp_by > -0.3
        ):
            adjust_temp_by = -0.5
        elif (
            now - self.heater_temp_last_changed < datetime.timedelta(minutes = 30)
            and adjust_temp_by > 0
            and adjust_temp_by < 0.4
        ):
            adjust_temp_by = 0

        persistent_temperature, valid_temp_data = self._getHeatingTempFromPersisten()

        hold, not_valid = self._trend_rule(in_temp)
        if hold:
            # The room reaches target within trend_hold_hours at its present rate: keep the setpoint
            self.prev_in_temp = in_temp
            return heater_set_temp
        if not_valid:
            valid_temp_data = False

        if self.prev_in_temp > in_temp:
            # Temp is dropping
            if (
                new_temperature <= self.target_indoor_temp - 4
                and in_temp < self.target_indoor_temp
                and now - self.heater_temp_last_changed > datetime.timedelta(hours = 4)
            ):
                # Has been turned down for more than 4 hours. The extra -1 is deliberate.
                self.prev_in_temp = in_temp
                return new_temperature + adjust_temp_by -1

            if (
                now - self.window_last_closed > datetime.timedelta(hours = 1)
                or in_temp < self.target_indoor_temp -1
            ):
                new_temperature += adjust_temp_by

                if (
                    valid_temp_data
                    and round_half(new_temperature) < round_half(persistent_temperature)
                ):
                    self.prev_in_temp = in_temp
                    return self._toward_learned(heater_set_temp, new_temperature, persistent_temperature)

        elif self.prev_in_temp < in_temp:
            # Temp is increasing
            new_temperature += adjust_temp_by

            if (
                valid_temp_data
                and round_half(new_temperature) > round_half(persistent_temperature)
            ):
                self.prev_in_temp = in_temp
                return self._toward_learned(heater_set_temp, new_temperature, persistent_temperature)

        elif (
            abs(self.target_indoor_temp - in_temp) >= STABLE_CORRECTION_MIN_DIFF
            and now - self.heater_temp_last_changed >= STABLE_CORRECTION_AFTER
        ):
            # Temperature is steady but off target: move the setpoint by the difference
            new_temperature += adjust_temp_by

        if valid_temp_data:
            # Restrict from going +- 4 degrees away from valid persistent temperature data
            if new_temperature > persistent_temperature + 4:
                new_temperature = persistent_temperature + 4
            elif new_temperature < persistent_temperature - 4:
                new_temperature = persistent_temperature - 4
        else:
            # Restrict from going +- 8 degrees away from target indoor temperature when persistent data has not been able to gather enough info
            if new_temperature > self.target_indoor_temp + 8:
                new_temperature = self.target_indoor_temp + 8
            elif new_temperature < self.target_indoor_temp - 8:
                new_temperature = self.target_indoor_temp - 8

        self.prev_in_temp = in_temp
        return new_temperature

    def _toward_learned(self, current:float, new:float, learned:float) -> float:
        """ The learned setpoint limits the computed move, it is not a jump target: when it lies beyond the computed
            setpoint, the setpoint moves at most one STEP towards it per run (or the computed move, if larger). """
        if min(current, new) <= learned <= max(current, new):
            return learned
        step = current + max(-STEP, min(STEP, learned - current))
        if (learned - current) * (new - current) > 0 and abs(new - current) > abs(step - current):
            return new
        return step

    # ------------------------------------------------------------------ #
    # Learned setpoints (JSON store, indoor mode)
    # ------------------------------------------------------------------ #

    def _registerHeatingtemp(self, heater_temp:float) -> None:
        device = self.store.device(self.heater)
        data = device.setdefault('data', {})
        out_temp_str = str(math.floor(self.weather.out_temp / 2.) * 2)
        out_lux_str = str(math.floor(self.weather.lux / 5000))

        if out_temp_str not in data:
            data[out_temp_str] = {out_lux_str : {"temp" : heater_temp, "Counter" : 1}}
        elif out_lux_str not in data[out_temp_str]:
            data[out_temp_str][out_lux_str] = {"temp" : heater_temp, "Counter" : 1}
        else:
            heatingData = data[out_temp_str][out_lux_str]
            counter = heatingData['Counter'] + 1
            avgheating = round(((heatingData['temp'] * heatingData['Counter']) + heater_temp) / counter,1)
            if counter > 100:
                counter = 10   # weight recent samples
            data[out_temp_str][out_lux_str] = {"temp" : avgheating, "Counter" : counter}
        self.store.save()

    def _getHeatingTempFromPersisten(self) -> tuple[float, bool]:
        heatingData = {}
        if self.store is not None:
            heatingData = self.store.device(self.heater).get('data', {})

        if heatingData: # Empty until the first temperature is registered: fall back to the heater below
            out_temp_str = str(math.floor(self.weather.out_temp / 2.) * 2)
            out_lux_str = str(math.floor(self.weather.lux / 5000))

            valid_temp_data:bool = True

            out_temp = self.weather.out_temp
            if out_temp_str in heatingData:
                lux_temp_data = heatingData[out_temp_str]
            else:
                # Nearest outdoor temperature bucket (same tie rules as before 1.4.0)
                valid_temp_data = False
                temp_diff = 0
                closest_temp = None
                for temps in heatingData:
                    if out_temp > float(temps):
                        if temp_diff != 0 and temp_diff < out_temp - float(temps):
                            continue
                        temp_diff = out_temp - float(temps)
                    else:
                        if temp_diff != 0 and temp_diff < float(temps) - out_temp:
                            continue
                        temp_diff = float(temps) - out_temp
                    closest_temp = temps
                out_temp_str = closest_temp
                lux_temp_data = heatingData[out_temp_str]

            if out_lux_str in lux_temp_data:
                temp = lux_temp_data[out_lux_str]['temp']
            else:
                # Nearest lux bucket (same tie rules as before 1.4.0)
                valid_temp_data = False
                lux_diff = 0
                closest_lux = None
                luxCheck = math.floor(self.weather.lux / 5000)
                for luxs in lux_temp_data:
                    if luxCheck > int(luxs):
                        if lux_diff == 0 or lux_diff >= luxCheck - int(luxs):
                            lux_diff = luxCheck - int(luxs)
                            closest_lux = luxs
                    else:
                        if lux_diff == 0 or lux_diff > int(luxs) - luxCheck:
                            lux_diff = int(luxs) - luxCheck
                            closest_lux = luxs
                if closest_lux is None:
                    return self.target_indoor_temp, False
                out_lux_str = closest_lux
                temp = lux_temp_data[out_lux_str]['temp']

            if int(lux_temp_data[out_lux_str]['Counter']) < 10:
                valid_temp_data = False

            return float(temp), valid_temp_data

        temp = self.get_heater_temp()
        if temp is None:
            return self.target_indoor_temp, False
        if temp > self.target_indoor_temp + 6 or temp < self.target_indoor_temp - 6:
            temp = self.target_indoor_temp
        return temp, False

    def _setHeatingTempFromPersisten(self, **kwargs) -> None:
        offset:float = kwargs.get('offset', 0.0)
        temp, valid_temp_data = self._getHeatingTempFromPersisten()
        temp += offset
        self._send_temperature(round_half(temp))   # the same 0.5 grid as every other command

    # ------------------------------------------------------------------ #
    # Table mode (heater logic from ElectricalManagement)
    # ------------------------------------------------------------------ #

    def find_target_temperatures(self) -> int:
        """ Index of the last `temperatures` entry whose `out` is less than or equal to the outdoor
            temperature (an entry applies from its out value and up). Below the first entry the first is used. """
        if not self.temperatures:
            return 0
        out_values = [t['out'] for t in self.temperatures]
        idx = bisect.bisect_right(out_values, self.weather.out_temp)
        return max(0, idx - 1)

    def current_target_temp_entry(self) -> dict:
        if not self.temperatures:
            return {'offset': 0}
        return self.temperatures[self.find_target_temperatures()]

    def _table_base(self, target_temp:dict) -> float:
        if 'offset' in target_temp:
            return self.target_heater_temp + target_temp['offset']
        if 'normal' in target_temp:
            return target_temp['normal']
        return self.target_heater_temp

    def getSaveTemp(self, current_target_temp:float, target_temp:dict) -> float:
        """ Returns save temperature. """
        if self.save_temp_offset is not None:
            current_target_temp += self.save_temp_offset
        elif self.save_temp is not None:
            if current_target_temp > self.save_temp + target_temp.get('offset', 0):
                current_target_temp = self.save_temp + target_temp.get('offset', 0)
        elif 'save' in target_temp:
            if current_target_temp > target_temp['save']:
                current_target_temp = target_temp['save']
        else:
            current_target_temp = self.min_temp   # nothing configured: the climate's own minimum
        return current_target_temp

    def getVacationTemp(self, current_target_temp:float, target_temp:dict) -> float:
        """ Returns vacation temperature. """
        if self.vacation_temp is not None:
            if current_target_temp > self.vacation_temp + target_temp.get('offset', 0):
                current_target_temp = self.vacation_temp + target_temp.get('offset', 0)
        elif 'vacation' in target_temp:
            if current_target_temp > target_temp['vacation']:
                current_target_temp = target_temp['vacation']
        else:
            current_target_temp = self.min_temp   # nothing configured: the climate's own minimum
        return current_target_temp

    def _window_open_temp(self) -> float:
        """ Setpoint of an indoor mode heater with a window open: the lowest of vacation_temp and, when one is
            configured, save_temp (a heater whose vacation_temp is above its save_temp must not heat more for an
            open window than for a save period). Same rule as table mode (_apply_reduce); nothing configured for
            save means vacation_temp, as before. """
        if self.save_temp is not None:
            return min(self.vacation_temp, self.save_temp)
        return self.vacation_temp

    def _apply_reduce(self) -> None:
        """ Overconsumption and open windows: the lowest of the save and the vacation temperature
            (stops the heater drawing power fastest). Only sent when the setpoint is above the save temperature. """
        self._table_sig = None   # the first normal table run after this sends at once (_table_hold)
        if self.ADapi.get_state(self.heater, namespace = self.namespace) not in ('heat', 'cool'):
            return
        save_temp, new_temp = self._reduce_temperatures()
        heater_temp = self.get_heater_temp()
        if heater_temp is None:
            self._send_temperature(self.min_temp)
        elif heater_temp > save_temp:
            self._send_temperature(new_temp)

    def _reduce_temperatures(self) -> tuple[float, float]:
        """ Returns (save temperature, the lowest of the save and the vacation temperature). """
        target_temp = self.current_target_temp_entry()
        new_temperature = self._table_base(target_temp)
        save_temp = self.getSaveTemp(current_target_temp = new_temperature, target_temp = target_temp)
        vacation_temp = self.getVacationTemp(current_target_temp = new_temperature, target_temp = target_temp)
        return save_temp, min(save_temp, vacation_temp)

    def _table_setpoint(self, in_temp, vacation:bool, room = None) -> float:
        """ Setpoint from the table, weather, window/indoor sensors, power state and daytime savings. in_temp: the room
            reading for the 'room above target' part, None leaves that part out (never the climate's own reading: on
            a floor thermostat that is the floor). room: the room sensor's value, for the window part. """
        target_temp = self.current_target_temp_entry()
        new_temperature = self._table_base(target_temp)
        vacation_temp = self.getVacationTemp(current_target_temp = new_temperature, target_temp = target_temp)

        # Adjust temperature based on weather
        if self.weather.rain >= self.rain_level:
            new_temperature += 1
        elif self.weather.wind >= self.anemometer_speed:
            new_temperature += 1

        adjust = 0
        if self.window_temp is not None:
            window_temp = self._window_reading()
            if window_temp is None:
                window_temp = self.target_indoor_temp + self.window_offset   # at the threshold: no correction
                self.ADapi.log(f"{self.window_temp} has no temperature. Probably offline", level = 'DEBUG')
            sun = max(0.0, float(window_temp - (self.target_indoor_temp + self.window_offset)))
            adjust = self._sun_share(sun, room)

        if in_temp is not None and in_temp > self.target_indoor_temp:
            adjust += float(in_temp - self.target_indoor_temp)
        # The window and indoor corrections together never lower the setpoint by more than 3 degrees
        adjust = min(adjust, 3)
        new_temperature -= adjust

        if vacation:
            new_temperature = vacation_temp

        # Price savings or daytime savings
        state = self.power_state
        if state == 'save':
            new_temperature = self.getSaveTemp(current_target_temp = new_temperature, target_temp = target_temp)
        elif self.DaytimeSaving():
            new_temperature = self.getSaveTemp(current_target_temp = new_temperature, target_temp = target_temp)

        # Low price for electricity or solar power. A heat pump (owner 2026-12-18): the daytime_increasing shift instead of
        # spend_temp_offset, and daytime savings win over it as over an increase
        if state == 'spend':
            if not self._spend_shift():
                new_temperature += self.spend_temp_offset
            elif not self.DaytimeSaving():
                new_temperature += self._shift(SHIFT_INCREASE)

        # Avoid setting lower temp than vacation and the climate's minimum
        if new_temperature < vacation_temp:
            new_temperature = vacation_temp
        if new_temperature < self.min_temp:
            new_temperature = self.min_temp
        return new_temperature

    def _table_screens(self, room) -> None:
        """ Table-mode heater: screens as in indoor mode, on the room sensor only (not the climate's own sensor) and
            with target_indoor_temp. Closes with the heater rule (normal / vacation), else clears can_close_on_lux
            as the HVAC run does. Without a room value or a target nothing happens. """
        if not self.screening or room is None or self.target_indoor_temp is None:
            return
        if self._heater_room_warm(room):
            if self.weather.out_temp > self.screening_temp:
                for s in self.screening:
                    s.try_screen_close()
        else:
            for s in self.screening:
                s.can_close_on_lux = False

    def _table_cycle(self) -> None:
        if self._vacation_keep_off_run(self.ADapi.get_state(self.heater, namespace = self.namespace)):
            return   # owner 2026-12-20: the screens keep working (they were skipped for the whole vacation before)
        if not self.weather.out_temp_known:
            # The table needs the outdoor temperature. Wait for the Weather app instead of using a default.
            self.ADapi.log(f"{self.heater}: waiting for the outdoor temperature from the Weather app.", level = 'DEBUG')
            return
        state = self.ADapi.get_state(self.heater, namespace = self.namespace)
        if state is None or state == 'off' or state in UNAVAIL:
            return
        if self.power_state == 'reduce':
            self._apply_reduce()
            return

        heater_temp = self.get_heater_temp()
        if heater_temp is None:
            heater_temp = self.target_heater_temp
        room = self.get_in_temp()
        if (
            room is not None
            and self._in_source == 'primary'
            and self._sensor_age(self.indoor_sensor_temp) >= max(TABLE_ROOM_MAX_AGE, self.room_stale)
        ):
            room = None    # a sensor silent this long (no usable backup): the run has no room value
        if room is not None:
            self._record_room()    # the room trend for the window correction (_sun_share)
        # The climate's own reading is for the window notifications only. The setpoint is the table's: a room sensor
        # only stops the room getting too hot (the thermostat's own sensor would flip the setpoint around the target)
        in_temp = room
        if in_temp is None:
            in_temp = to_float(self.ADapi.get_state(self.heater, attribute = 'current_temperature', namespace = self.namespace))
        self._window_notifications(in_temp)

        if self.windows_is_open:
            self._apply_reduce()
            return
        self._table_screens(room)

        new_temperature = self._table_setpoint(room, vacation = self.vacation_state, room = room)
        hold = self._table_hold(heater_temp, new_temperature)
        if heater_temp != round_half(new_temperature) and not hold:
            self._send_temperature(round_half(new_temperature))

    def _table_hold(self, heater_temp:float, new_temperature:float) -> bool:
        """ Table mode (owner 2026-12-18): the setpoint is kept while the value is within TABLE_SEND_HYST of it, so a noisy
            room sensor near the target cannot flip it at a .25 / .75 boundary. A run in which vacation, the power state,
            daytime savings, the table entry, the heater target or rain / wind changed, or the first after the window /
            reduce path, sends at once as before. """
        sig = (self.vacation_state, self.power_state, self.DaytimeSaving(), self.find_target_temperatures(),
               self.target_heater_temp, self.weather.rain >= self.rain_level or self.weather.wind >= self.anemometer_speed)
        changed, self._table_sig = sig != self._table_sig, sig
        return not changed and abs(new_temperature - heater_temp) <= TABLE_SEND_HYST * self.unit_scale

    # ------------------------------------------------------------------ #
    # Indoor controller (controller: shadow / adaptive, cc_control.py)
    # ------------------------------------------------------------------ #

    def _setup_controller(self, cfg:dict) -> None:
        """ Creates the controller for 'shadow' and 'adaptive' and restores its learned state from the JSON
            ('adaptive' key; the classic 'data' buckets are neither read nor written by it). """
        controller = cfg.get('controller') or 'classic'
        if controller == 'classic':
            if cfg.get('adaptive_keys'):
                self.ADapi.log(f"{self.heater}: {', '.join(cfg['adaptive_keys'])} only work with controller "
                               "'shadow' or 'adaptive'. Ignored with the classic controller.", level = 'INFO')
            return
        if self.hvac and self.target_mode == 'table':
            self.ADapi.log(f"{self.heater}: controller '{controller}' is for indoor mode on HVAC (heaters: indoor or "
                           "table mode). This HVAC is in table mode, so the classic controller is used.", level = 'INFO')
            return
        if cfg.get('window_offset_table') and not self.window_temp:
            self.ADapi.log(f"{self.heater}: window_offset_table needs window_sensor_temp. The table is not used.", level = 'WARNING')
        if cfg.get('internal_offset_table') and self.ADapi.get_state(self.heater, attribute = 'current_temperature', namespace = self.namespace) is None:
            self.ADapi.log(f"{self.heater}: internal_offset_table is set, but the climate reports no current_temperature "
                           "(yet). The table is used only when it does.", level = 'WARNING')
        max_temp = to_float(self.ADapi.get_state(self.heater, attribute = 'max_temp', namespace = self.namespace))
        self.controller = controller
        self.ctrl = IndoorController(ControlConfig(
            kind = 'hvac' if self.hvac else 'heater',
            target_mode = self.target_mode,
            unit = cfg['unit'],
            min_temp = self.min_temp,
            max_temp = max_temp if max_temp is not None else 35.0,
            vacation_temp = self.vacation_temp,
            max_vacation_temp = getattr(self, 'max_vacation_temp', 30.0),
            save_temp_offset = self.save_temp_offset,
            save_temp = self.save_temp,
            spend_temp_offset = self.spend_temp_offset,
            window_offset = cfg['window_offset_prior'],
            window_offset_table = cfg['window_offset_table'],
            internal_offset_table = cfg['internal_offset_table'],
            target_table = cfg['target_table'],
            outdoor_gain = cfg['outdoor_gain'],
            solar_gain = cfg['solar_gain'],
            solar_max = cfg['solar_max'],
            comfort_guard = cfg['comfort_guard'],
            temperatures = self.temperatures,
            target_heater_temp = self.target_heater_temp,
            has_fireplace = cfg.get('has_fireplace', False),
            max_setpoint_drop = cfg.get('max_setpoint_drop'),
            interval_s = self.interval,
            cold_start_deficit = cfg.get('cold_start_deficit'),
            room_stale_s = cfg.get('room_stale_s'),
            backup_stale_s = cfg.get('backup_stale_s'),
            window_stale_s = cfg.get('window_stale_s'),
            room_tau_s = cfg.get('room_tau_s'),
            recovery_h = cfg.get('recovery_hours', 2.0),
            sun_anticipation = cfg.get('sun_anticipation', True),
            drop_hold_s = self.increase_hold.total_seconds(),
        ))
        self._setup_weather_inputs(cfg)
        self.diagnostic_sensor = cfg.get('diagnostic_sensor')
        self._virtual_setpoint = None      # shadow: the setpoint and mode the controller proposed last,
        self._virtual_mode = None          # fed back to it instead of the real ones
        self._ctrl_last_write = None
        self._diag_last_write = None       # when and what the diagnostic sensor last got
        self._diag_last = None
        self._lux_seen = False             # lux stays 0 without any lux source: use day / night until one reports
        for level, text in self.ctrl.restore(self.store.device(self.heater).get('adaptive')):
            self.ADapi.log(f"{self.heater}: {text}", level = level)

    def _setup_weather_inputs(self, cfg:dict) -> None:
        """ Shadow / adaptive: the weather condition and forecast from WEATHER_CHANGE (ad-Weather 0.3.0; older versions
            send neither, which is fine), and the sun position: computed from AppDaemon's latitude / longitude, else read
            from the optional sun_entity (its elevation and azimuth), else none (no sun learning or anticipation). """
        self._condition = None
        self._forecast = []
        self._sun_entity = cfg.get('sun_entity')
        self._sun_readings = []            # sun_entity: (time, elevation, azimuth) of the last hour
        self._lat = self._lon = None
        ad_config = getattr(self.app, 'config', None)
        if ad_config is not None:
            get = ad_config.get if isinstance(ad_config, dict) else (lambda key: getattr(ad_config, key, None))
            lat, lon = to_float(get('latitude')), to_float(get('longitude'))
            if lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180:
                self._lat, self._lon = lat, lon
        self._sun_src = 'location' if self._lat is not None else 'entity' if self._sun_entity else None
        if self._sun_src is None:
            self.ADapi.log(f"{self.heater}: no latitude / longitude in the AppDaemon configuration and no sun_entity: "
                           "no learned sun term by sun position and no sun anticipation.", level = 'INFO')
        self.ADapi.listen_event(self._weather_inputs, 'WEATHER_CHANGE',
            namespace = getattr(self.app, 'HASS_namespace', self.namespace)
        )
        cc_model = getattr(self.app, 'cc_model', None)
        weather_app = self.ADapi.get_app(cc_model.weather_app) if cc_model is not None else None
        last_sent = getattr(weather_app, 'last_sent', None) if weather_app is not None else None
        if isinstance(last_sent, dict):
            self._weather_inputs('WEATHER_CHANGE', last_sent)   # the Weather app only sends on change

    def _weather_inputs(self, event_name, data, **kwargs) -> None:
        """ condition (str or None) and forecast (list of entries with an ISO 'time' with offset) from WEATHER_CHANGE.
            Missing keys are None / empty; entries without a valid aware time are skipped. """
        if not isinstance(data, dict):
            return
        condition = data.get('condition')
        self._condition = condition if isinstance(condition, str) and condition and condition not in UNAVAIL else None
        forecast = []
        raw = data.get('forecast')
        for entry in (raw if isinstance(raw, list) else [])[:FORECAST_MAX]:
            if not isinstance(entry, dict) or not isinstance(entry.get('time'), str):
                continue
            try:
                when = datetime.datetime.fromisoformat(entry['time'])
            except ValueError:
                continue
            if when.tzinfo is None:
                continue
            cond = entry.get('condition')
            forecast.append({'time': when, 'temp': to_float(entry.get('temp')),
                             'condition': cond if isinstance(cond, str) and cond else None,
                             'cloud_cover': to_float(entry.get('cloud_cover')), 'rain': to_float(entry.get('rain')),
                             'wind': to_float(entry.get('wind'))})
        self._forecast = sorted(forecast, key = lambda e: e['time'])

    def _sun_now(self, now):
        """ ((elevation, azimuth) now, (elevation, azimuth) at now + the controller's lead), each None when unknown. """
        lead = datetime.timedelta(seconds = self.ctrl.lead_s())
        if self._lat is not None:
            return sun_position(now, self._lat, self._lon), sun_position(now + lead, self._lat, self._lon)
        if not self._sun_entity:
            return None, None
        el = to_float(self.ADapi.get_state(self._sun_entity, attribute = 'elevation', namespace = self.namespace))
        az = to_float(self.ADapi.get_state(self._sun_entity, attribute = 'azimuth', namespace = self.namespace))
        if el is None or az is None:
            return None, None
        lo, hi = SUN_EXTRAPOLATE
        self._sun_readings = [r for r in self._sun_readings if (now - r[0]).total_seconds() <= hi] + [(now, el, az)]
        older = [r for r in self._sun_readings if (now - r[0]).total_seconds() >= lo]
        if not older:
            return (el, az), None
        t0, el0, az0 = older[-1]
        dt_s = (now - t0).total_seconds()
        turn = (az - az0 + 180) % 360 - 180     # the azimuth change, also across north
        k = lead.total_seconds() / dt_s
        return (el, az), (el + k * (el - el0), (az + k * turn) % 360)

    def _sensor_reading(self, entity):
        """ (value, seconds since last reported), or (None, None). """
        if entity is None:
            return None, None
        value = to_float(self.ADapi.get_state(entity, namespace = self.namespace))
        if value is None:
            return None, None
        return value, self._sensor_age(entity).total_seconds()

    def _controller_inputs(self, state:str, setpoint) -> Inputs:
        now = self.ADapi.datetime(aware=True)
        room, room_age = self._sensor_reading(self.indoor_sensor_temp)
        backup, backup_age = self._sensor_reading(self.backup_indoor_sensor_temp)
        window, window_age = self._sensor_reading(self.window_temp)
        self._window_at_run = window
        if self.weather.lux > 0:
            self._lux_seen = True
        increasing, after_increase = self.DaytimeIncreasing()
        preset_modes = self.ADapi.get_state(self.heater, attribute = 'preset_modes', namespace = self.namespace) or []
        fan_mode = self.ADapi.get_state(self.heater, attribute = 'fan_mode', namespace = self.namespace)
        sun, sun_lead = self._sun_now(now)
        return Inputs(
            now = now,
            target = self.target_indoor_temp,
            setpoint = setpoint,
            hvac_mode = state,
            room = room, room_age_s = room_age,
            backup = backup, backup_age_s = backup_age,
            window = window, window_age_s = window_age,
            internal = to_float(self.ADapi.get_state(self.heater, attribute = 'current_temperature', namespace = self.namespace)),
            out_temp = self.weather.out_temp if self.weather.out_temp_known else None,
            lux = self.weather.lux if self._lux_seen else None,
            daytime = self.ADapi.now_is_between('sunrise', 'sunset - 00:30:00'),
            since_windy_s = (now - self.last_windy_time).total_seconds(),
            wind_now = self.weather.wind >= self.anemometer_speed,
            raining = self.weather.rain >= self.rain_level,
            rain = self.weather.rain,
            windows_open = self.windows_is_open,
            since_window_closed_s = (now - self.window_last_closed).total_seconds(),
            vacation = self.vacation_state,
            power_state = self.power_state,
            increasing = increasing,
            after_increase = after_increase,
            saving = self.DaytimeSaving(),
            preset = self.ADapi.get_state(self.heater, attribute = 'preset_mode', namespace = self.namespace),
            boost_available = 'boost' in preset_modes and fan_mode != 'Silence',
            condition = self._condition,
            forecast = list(self._forecast),
            sun_elev = sun[0] if sun else None,
            sun_az = sun[1] if sun else None,
            sun_lead = sun_lead,
        )

    def _controller_cycle(self) -> None:
        """ One run with controller shadow / adaptive. Shadow: classic runs first and stays in control; the
            controller then gets its own last proposals as setpoint and mode, so it does not follow classic. """
        shadow = self.controller == 'shadow'
        classic_setpoint = classic_mode = None
        if shadow:
            changed_before = self.heater_temp_last_changed
            self._set_indoortemp(classic_only = True)
            classic_setpoint = self._last_commanded if self.heater_temp_last_changed != changed_before else self.get_heater_temp()
            classic_mode = self.ADapi.get_state(self.heater, namespace = self.namespace)
        if self._automation_off():
            return
        if not shadow:
            self._note_entity_state()
        state = self.ADapi.get_state(self.heater, namespace = self.namespace)
        if state is None or state in UNAVAIL:
            return
        if not shadow and self._vacation_keep_off_run(state):
            self._resume_after_off = True   # no controller run while the climate is kept off
            return
        if not shadow and self._resume_after_off:
            self._resume_after_off = False
            self.ctrl.resume(self.ADapi.datetime(aware=True), vacation = True)
        if self.hvac:
            if state not in ('heat', 'cool', 'fan_only', 'off'):
                if not shadow:
                    self.ADapi.log(f"Unregistered AC state: {state}. {self.friendly_name()}. Will not automate", level = 'WARNING')
                return
            if not shadow:
                self._silence()
        else:
            state = 'off' if state == 'off' else 'heat'

        setpoint = self.get_heater_temp()
        if shadow:
            if state in ('heat', 'cool', 'fan_only'):
                self._virtual_mode = self._virtual_mode or state
                state = self._virtual_mode
            else:
                self._virtual_mode = None
            if self._virtual_setpoint is None:
                self._virtual_setpoint = setpoint
            setpoint = self._virtual_setpoint
        if self.target_mode == 'table':
            self.ctrl.cfg.target_heater_temp = self.target_heater_temp   # target_heater_input may have changed
        inp = self._controller_inputs(state, setpoint)
        pw_before = self.ctrl.pw_state
        dec = self.ctrl.update(inp)
        if not shadow:
            self._vacation_ended = False   # the controller makes its own start after a vacation (cold start) in this run
        for level, text in dec.logs:
            self.ADapi.log(f"{self.heater}: {'[shadow] ' if shadow else ''}{text}", level = level)

        if shadow:
            if dec.hvac_mode is not None and self._virtual_mode is not None:
                self._virtual_mode = dec.hvac_mode
            if dec.temperature is not None:
                self._virtual_setpoint = dec.temperature
            holds, mode = self._virtual_setpoint, self._virtual_mode or state
        else:
            if dec.hvac_mode is not None and self.hvac and dec.hvac_mode != state:
                self._set_hvac_mode(dec.hvac_mode)
                # A new mode and the fan mode in the same moment can lose one of them in the unit: set the
                # Silence fan mode separately a few seconds later, as classic does (it re-runs after a mode change).
                if self.silence:
                    self.ADapi.run_in(self._silence_later, 5)
            if dec.temperature is not None and dec.temperature != setpoint:
                self._send_temperature(dec.temperature)
            if dec.preset is not None and self.hvac:
                self.ADapi.call_service('climate/set_preset_mode',
                    entity_id = self.heater,
                    preset_mode = dec.preset,
                    namespace = self.namespace
                )
            holds = dec.temperature if dec.temperature is not None else setpoint
            mode = dec.hvac_mode or state
            self._window_target = dec.diag.get('target_eff')
            room = dec.diag.get('in_f') if dec.diag.get('in_f') is not None else dec.diag.get('R')
            self._window_notifications(room, self._window_target)
            self._controller_screens(dec.diag.get('R'), mode)
            if dec.retry_s is not None:
                # The change waits for the minimum time between changes: it must not depend on the next report
                self._arm_run(inp.now + datetime.timedelta(seconds = dec.retry_s))

        self._controller_persist(dec, pw_before, inp.now)
        self._controller_report(dec, holds, mode, classic_setpoint, classic_mode)

    def _controller_screens(self, room, mode:str) -> None:
        """ Screens as in classic: an HVAC always tries in cool, else when the room is 0.2 above target, no wind for
            45 min and the outdoor temperature is above screening_temp; a heater uses the classic heater rule (on
            vacation: room above target, no wind check). The target is the controller's when a target_table sets it
            (_screen_target). When the room is not warm enough, can_close_on_lux is
            cleared (heaters too, so an armed attempt does not close on the next bright moment regardless of the room). """
        if not self.screening or room is None:
            return
        if mode == 'cool':
            for s in self.screening:
                s.try_screen_close()
            return
        warm = self._room_warm(room) if self.hvac else self._heater_room_warm(room)
        if warm:
            if self.weather.out_temp > self.screening_temp:
                for s in self.screening:
                    s.try_screen_close()
        else:
            for s in self.screening:
                s.can_close_on_lux = False

    def _controller_persist(self, dec, pw_before:str, now) -> None:
        """ The controller state goes under 'adaptive' in the JSON. The file is written at most every 30 min, at
            once when a power state starts or ends (a restart must not add the offset twice), and on terminate. """
        if self.store is None:
            return
        edge = self.ctrl.pw_state != pw_before
        due = self._ctrl_last_write is None or now - self._ctrl_last_write >= CONTROL_WRITE_EVERY
        if dec.save or due or edge:
            self.store.device(self.heater)['adaptive'] = self.ctrl.snapshot()
        if due or edge:
            self.store.save()
            self._ctrl_last_write = now

    def controller_terminate(self) -> bool:
        """ App terminate: puts the latest controller state in the store. True when there is one to write. """
        if self.ctrl is None or self.store is None:
            return False
        self.store.device(self.heater)['adaptive'] = self.ctrl.snapshot()
        return True

    def _controller_report(self, dec, holds, mode, classic_setpoint, classic_mode) -> None:
        """ One DEBUG line per run, and the optional diagnostic_sensor (state: the setpoint the controller holds,
            in shadow the one it would hold; attributes: the terms). """
        d = dec.diag

        def num(v, digits = 2):
            return round(v, digits) if isinstance(v, (int, float)) and not isinstance(v, bool) else v

        terms = ' '.join(f"{k} {num(d[k])}" for k in DIAG_KEYS if k in d and d[k] is not None)
        text = f"{self.heater}: {self.controller} {mode} {terms} send {dec.temperature} hold {holds} frozen {d.get('frozen')}"
        if self.controller == 'shadow':
            text += f" classic {classic_setpoint} {classic_mode}"
        self.ADapi.log(text, level = 'DEBUG')
        if not self.diagnostic_sensor:
            return
        now = self.ADapi.datetime(aware=True)
        if (holds, mode) == self._diag_last and self._diag_last_write is not None and now - self._diag_last_write < DIAG_WRITE_EVERY:
            return
        self._diag_last, self._diag_last_write = (holds, mode), now
        attributes = {k: num(d[k], 3) for k in DIAG_KEYS if k in d}
        attributes.update(
            controller = self.controller,
            climate = self.heater,
            hvac_mode = mode,
            send = dec.temperature,
            frozen = d.get('frozen'),
            sun_src = self._sun_src,
            unit_of_measurement = '°F' if self.ctrl.cfg.unit == 'F' else '°C',
            friendly_name = f"{self.friendly_name()} controller",
        )
        if self.controller == 'shadow':
            attributes.update(classic_setpoint = classic_setpoint, classic_mode = classic_mode)
        self.ADapi.set_state(self.diagnostic_sensor,
            state = holds if holds is not None else 'unknown',
            attributes = attributes,
            replace = True,
            check_existence = False,
            namespace = self.namespace
        )


class Aircondition(Heater):
    """ Heat pump / AC with heat, cool and fan_only. """

    hvac:bool = True

    def __init__(self, app, cfg:dict):
        self._last_heat_setpoint = None    # last setpoint sent in heat (indoor mode, without a power offset), memory only
        self._last_heat_setpoint_before_lowering = None   # setpoint before it was lowered for an overshoot instead of fan_only
        self._last_mode_change = None      # when the hvac mode last changed (set by the app or seen at a run)
        self._mode_seen = None
        self._mode_sent = self._mode_sent_at = None   # classic: the last mode command and when (MODE_REPEAT)
        super().__init__(app, cfg)

        try:
            self.max_vacation_temp = float(cfg['max_vacation_temp'])
        except (ValueError, TypeError):
            self.max_vacation_temp:float = 30
            self.ADapi.log(f"{self.heater}: error setting max vacation temperature. Set to 30 degrees.", level = 'INFO')

        self.silence:list = cfg.get('silence') or []
        self.fan_mode = self.ADapi.get_state(self.heater, attribute = 'fan_mode', namespace = self.namespace)
        self.fan_mode_persistent = self.fan_mode

        if self.store is not None:
            stored = self.store.device(self.heater).get('fan_mode')
            if stored is not None:
                self.fan_mode_persistent = stored

        if self.fan_mode_persistent is None or self.fan_mode_persistent == 'Silence':
            self.fan_mode_persistent = 'Auto'

        self.has_fireplace:bool = cfg.get('has_fireplace', False)
        self.max_setpoint_drop:float = cfg.get('max_setpoint_drop') or 3.0 * self.unit_scale

        self._schedule_silence()
        self._setup_controller(cfg)
        self._setup_run_triggers()

    def _set_hvac_mode(self, mode:str) -> bool:
        """ Sends the mode; returns whether it was sent. Classic and shadow (owner 2026-12-18): not the same mode again
            within MODE_REPEAT. A unit that reports its new mode late made the re-run after a switch send it every 5 s. """
        now = self.ADapi.datetime(aware=True)
        if (
            self.controller != 'adaptive'
            and mode == self._mode_sent
            and self._mode_sent_at is not None
            and now - self._mode_sent_at < MODE_REPEAT
        ):
            return False
        self._note_write()
        self.ADapi.call_service('climate/set_hvac_mode',
            entity_id = self.heater,
            hvac_mode = mode,
            namespace = self.namespace
        )
        self._last_mode_change = now
        self._mode_seen = mode
        self._mode_sent, self._mode_sent_at = mode, now
        return True

    def _heat_setpoint(self, heater_temp:float, in_temp:float, real_in_temp:float) -> float:
        if self.target_mode == 'table':
            if self.power_state == 'reduce':
                # As a table heater: the lowest of the save and the vacation temperature
                return self._reduce_temperatures()[1]
            return self._table_setpoint(real_in_temp, vacation = False, room = real_in_temp)
        return self._indoor_setpoint(heater_temp = heater_temp, in_temp = in_temp, mode = 'heat')

    # ------------------------------------------------------------------ #
    # Heating in indoor mode: lowest setpoint, way back after lowering, restart from fan_only
    # ------------------------------------------------------------------ #

    def _lowest_heat(self) -> float:
        """ Lowest heat setpoint in indoor mode. A unit idles once its setpoint is at or below its own sensor reading,
            so a lower setpoint only makes the way back up slow. """
        return max(self.min_temp, self.target_indoor_temp - self.max_setpoint_drop)

    def _send_temperature(self, temperature:float) -> None:
        super()._send_temperature(temperature)
        if self._manual is None:   # a setpoint manual mode sends is not the start value after fan_only
            self._note_heat_setpoint(temperature)

    def _note_heat_setpoint(self, temperature:float) -> None:
        """ Remembers the setpoint sent in heat (indoor mode; not on vacation, not with a window open, not during a cold
            start) without the power-state offset in it. Used for the start after fan_only and after a vacation. """
        if (
            self.target_mode == 'indoor'
            and not self.vacation_state
            and not self.windows_is_open
            and not self._cold_start
            and self.ADapi.get_state(self.heater, namespace = self.namespace) == 'heat'
        ):
            self._last_heat_setpoint = temperature - self._applied_offset
            self._boost_in_unit = False

    def _held_heat_setpoint(self):
        """ The last setpoint sent in heat; before anything was sent (app start) the one the unit holds in heat. """
        if self._last_heat_setpoint is not None:
            return self._last_heat_setpoint
        if self.ADapi.get_state(self.heater, namespace = self.namespace) != 'heat':
            return None
        return super()._held_heat_setpoint()

    def _setHeatingTempFromPersisten(self, **kwargs) -> None:
        """ Setpoint after fan_only -> heat (offset -1). Indoor mode, valid learned setpoint: the setpoint held in heat
            before, with the learned setpoint + offset as the ceiling (after an app restart only the latter). Without a
            valid learned setpoint (owner): the setpoint held in heat before, after an app restart the climate's
            present setpoint, no offset; when that is the boost of a cold start that ended early (a window), the cold
            start's way down instead. Never below _lowest_heat(). Sent also when the unit already holds that value, on
            purpose: the mode command alone does not set the temperature, so the climate picks up the right one. """
        if self.target_mode != 'indoor':
            # Table mode too, by design: fan_only means the room is warm, so the way back to heat starts at the setpoint
            # minus 1 and the next run brings the table value, slowly.
            super()._setHeatingTempFromPersisten(**kwargs)
            return
        temp, valid_temp_data = self._getHeatingTempFromPersisten()
        if valid_temp_data:
            temp += kwargs.get('offset', 0.0)
            if self._last_heat_setpoint is not None:
                temp = min(temp, self._last_heat_setpoint)
        elif self._last_heat_setpoint is not None:
            temp = self._last_heat_setpoint
        elif self._boost_in_unit:
            temp = self._cold_start_goal()
        else:
            present = self.get_heater_temp()
            temp = present if present is not None else temp + kwargs.get('offset', 0.0)
        self._send_temperature(round_half(max(temp, self._lowest_heat())))

    def _heat_limits(self, heater_temp:float, in_temp:float, new_temperature:float) -> float:
        """ Indoor mode, normal power state. After the setpoint was lowered for an overshoot (instead of fan_only), the
            way back is one move once the room is at or below target and not reaching it in time by itself: to the
            setpoint from before the lowering, at most the learned setpoint and target + RETURN_ABOVE_TARGET.
            The result is never below _lowest_heat(). """
        before = self._last_heat_setpoint_before_lowering
        if before is not None and in_temp <= self.target_indoor_temp:
            rate = self._room_rate()
            rising = rate > 0 and (self.target_indoor_temp - in_temp) / rate <= self.trend_hold_hours
            if heater_temp >= before:
                self._last_heat_setpoint_before_lowering = None
            elif not rising:
                goal = min(before, self.target_indoor_temp + RETURN_ABOVE_TARGET)
                ceiling = self._learned_ceiling()
                if ceiling is not None:
                    goal = min(goal, ceiling)
                new_temperature = max(new_temperature, goal)
                self._last_heat_setpoint_before_lowering = None
        return max(new_temperature, self._lowest_heat())

    def _period_shift(self) -> float:
        """ How far a period moves the target, the shifts the heat side puts on the room value: daytime_savings -SHIFT_DAY
            (they replace an increase and spend), daytime_increasing or spend +SHIFT_INCREASE (one shift), else 0. """
        if self.DaytimeSaving():
            return -self._shift(SHIFT_DAY)
        if self._increasing_now() or self._spend_shift():
            return self._shift(SHIFT_INCREASE)
        return 0.0

    def _fan_only_now(self, heater_temp:float) -> bool:
        """ heat -> fan_only at target + 0.6: at once with has_fireplace, in table mode and in save / reduce. Else only
            when the setpoint is at _lowest_heat() or the room still rises FAN_RISE per hour; until then the setpoint
            is lowered by the computed adjustment and the unit stays in heat. """
        if self.has_fireplace or self.target_mode != 'indoor' or (self.power_state != 'normal' and not self._spend_shift()):
            return True   # spend: a target shift on a heat pump in indoor mode, the normal rules (as an increase)
        return heater_temp <= self._lowest_heat() or self._room_rise() >= FAN_RISE * self.unit_scale

    def _room_rise(self) -> float:
        """ 'The room still rises' for heat -> fan_only: the lower of the room trend with and without the newest report
            (as adaptive), so one report that jumps (a sensor in the air flow) is not a rise. 0 when either is unknown. """
        hist = self._room_hist.get(self._in_source, [])
        now = self.ADapi.datetime(aware=True)
        rates = [ls_slope_h(h, now, TREND_WINDOW.total_seconds(), TREND_MIN_SPAN.total_seconds(), TREND_MIN_POINTS)
                 for h in (hist, hist[:-1])]
        return min(0.0 if r is None else r for r in rates)

    def _may_learn(self) -> bool:
        """ No learning within LEARN_AFTER_MODE_CHANGE of a mode change (cycling heat / fan_only teaches too high
            setpoints) or while the unit reports an hvac_action other than heating / idle, nor during a cold start. """
        if self._cold_start:
            return False
        if (
            self._last_mode_change is not None
            and self.ADapi.datetime(aware=True) - self._last_mode_change < LEARN_AFTER_MODE_CHANGE
        ):
            return False
        action = self.ADapi.get_state(self.heater, attribute = 'hvac_action', namespace = self.namespace)
        return action is None or action in ('heating', 'idle')

    # ------------------------------------------------------------------ #
    # Silence fan mode
    # ------------------------------------------------------------------ #

    def _silence_fan_available(self) -> bool:
        fan_modes = self.ADapi.get_state(self.heater, attribute = 'fan_modes', namespace = self.namespace)
        return fan_modes is not None and 'Silence' in fan_modes

    def _in_silence_period(self) -> bool:
        """ True while a silence period applies: inside start/stop, not on vacation, and (with `presence`)
            at least one listed person is home. """
        wanted = False
        for time in self.silence:
            if 'start' in time and 'stop' in time:
                if (
                    self.ADapi.now_is_between(time['start'], time['stop'])
                    and not self.vacation_state
                ):
                    if 'presence' in time:
                        for presence in time['presence']:
                            if self.ADapi.get_state(presence, namespace = self.namespace) == 'home':
                                wanted = True
                    else:
                        wanted = True
                    break
        return wanted

    def _fan_to_silence(self) -> None:
        """ Sets the fan mode Silence and remembers the fan mode that was set before. """
        fan_mode_now = self.ADapi.get_state(self.heater, attribute = 'fan_mode', namespace = self.namespace)
        if fan_mode_now == 'Silence':
            return
        self.fan_mode = fan_mode_now
        self.ADapi.call_service('climate/set_fan_mode',
            entity_id = self.heater,
            fan_mode = 'Silence',
            namespace = self.namespace
        )
        if self.fan_mode != self.fan_mode_persistent and self.fan_mode is not None:
            self.fan_mode_persistent = self.fan_mode
            if self.store is not None:
                self.store.device(self.heater)['fan_mode'] = self.fan_mode
                self.store.save()

    def _fan_back_from_silence(self) -> None:
        """ Sets the fan mode back to the one that was set before Silence (Auto if none is known). """
        fan_mode_now = self.ADapi.get_state(self.heater, attribute = 'fan_mode', namespace = self.namespace)
        if fan_mode_now != 'Silence':
            return
        self.ADapi.call_service('climate/set_fan_mode',
            entity_id = self.heater,
            fan_mode = self.fan_mode_persistent,
            namespace = self.namespace
        )

    def _silence(self) -> None:
        """ Makes the fan mode match the silence periods: Silence inside a period, the earlier fan mode outside.
            Called at every run, 5 seconds after a mode change, and by the timers at each period start and stop. """
        if not self._silence_fan_available():
            return
        if self._in_silence_period():
            self._fan_to_silence()
        else:
            self._fan_back_from_silence()

    def _silence_later(self, *args, **kwargs) -> None:
        self._silence()

    def _silence_timer(self, *args, **kwargs) -> None:
        """ Timer at the start or stop of a silence period: also covers a period that ends while nobody runs. """
        if self._automation_off():
            return
        self._silence()

    def _schedule_silence(self) -> None:
        """ One daily timer at every start and stop time of the silence periods, so the fan mode changes on time
            and not at the next run. """
        for value in clock_times(self.silence):
            try:
                self.ADapi.run_daily(self._silence_timer, value)
            except (ValueError, TypeError, NotImplementedError):
                self.ADapi.log(f"{self.heater}: silence time '{value}' not understood. Silence changes at the next run.", level = 'WARNING')

    def _set_indoortemp(self, **kwargs) -> None:
        if 'classic_only' not in kwargs:
            self._mark_run()
            self._power_run = bool(kwargs.get('power_run'))   # shadow: the classic run inside keeps it
            if self._manual_run():
                return
            if self._turn_on_waits():
                return
        if self.ctrl is not None and 'classic_only' not in kwargs:
            self._controller_cycle()
            return
        if self._automation_off():
            return
        self._note_entity_state()
        if self._vacation_keep_off_run(self.ADapi.get_state(self.heater, namespace = self.namespace)):
            return
            # Set variables from indoor sensor and heater
        in_temp = self.get_in_temp()
        if in_temp is None:
            self.ADapi.log(f"{self.heater}: indoor temp is None. Aborting setting new temperature", level = 'INFO')
            return
        self._record_room()
        real_in_temp = in_temp
        heater_temp = self.get_heater_temp()
        ac_state = self.ADapi.get_state(self.heater, namespace = self.namespace)
        if ac_state in ('heat', 'cool', 'fan_only', 'off') and ac_state != self._mode_seen:
            if self._mode_seen is not None:
                self._last_mode_change = self.ADapi.datetime(aware=True)
            self._mode_seen = ac_state
        if ac_state != 'heat':
            self._end_cold_start()
            if ac_state != 'fan_only':
                self._vacation_ended = False

        self._silence()
        self._window_notifications(real_in_temp)
        if self.target_mode == 'table' and (ac_state != 'heat' or self.windows_is_open or self.vacation_state):
            self._table_sig = None   # the first normal heat run after this sends at once (_table_hold)

        if ac_state == 'heat':
            if heater_temp is None:
                return

            if self.windows_is_open:
                self._clear_power_offset()
                self._vacation_ended = False
                self._set_hvac_mode('fan_only')
                return

            shifted = False
            doDaytimeIncreasing, afterDaytimeIncrease = self.DaytimeIncreasing()
            saving = self.DaytimeSaving()
            if (doDaytimeIncreasing or self._spend_shift()) and not saving:   # savings replace an increase (and spend);
                in_temp -= self._shift(SHIFT_INCREASE)                       # spend with an increase: one shift
                shifted = True

            if saving:
                in_temp += self._shift(SHIFT_DAY)
                shifted = True
            else:
                # Correct indoor temp when high amount of wind
                if self.ADapi.datetime(aware=True) - self.last_windy_time < datetime.timedelta(minutes = 30):
                    in_temp -= 0.3 # Trick indoor temp sensor to set temp a bit higher

                # Correct indoor temp when rain
                elif self.weather.rain >= self.rain_level:
                    in_temp -= 0.3 # Trick indoor temp sensor to set temp a bit higher

            learn = False
            # Holliday temperature
            if self.vacation_state:
                self._clear_power_offset()
                self._last_heat_setpoint = None
                self._last_heat_setpoint_before_lowering = None
                new_temperature = self.vacation_temp
                if (
                    in_temp > self.target_indoor_temp -3
                    and in_temp > self.vacation_temp + 3
                ):
                    self._set_hvac_mode('fan_only')
                    if self.weather.out_temp > self.screening_temp:
                        for s in self.screening:
                            s.try_screen_close()
                    return
                else:
                    for s in self.screening:
                        s.can_close_on_lux = False
            elif self._vacation_ended:
                new_temperature = self._after_vacation(in_temp)
            else:
                new_temperature = self._heat_setpoint(heater_temp, in_temp, real_in_temp)
                if self.target_mode == 'table' and self._table_hold(heater_temp, new_temperature):
                    new_temperature = heater_temp
                learn = self.target_mode == 'indoor' and not shifted and self.power_state == 'normal'
                if self.target_mode == 'indoor' and (self.power_state == 'normal' or self._spend_shift()):
                    new_temperature = self._heat_limits(heater_temp, in_temp, new_temperature)

                # Check if there is a need to boost the ac when windy
                if (
                    self.ADapi.datetime(aware=True) - self.last_windy_time < datetime.timedelta(minutes = 25)
                    and in_temp < self.target_indoor_temp -0.7
                ):
                    if self.ADapi.get_state(self.heater, attribute='fan_mode', namespace = self.namespace) != 'Silence':
                        if 'boost' in (self.ADapi.get_state(self.heater, attribute='preset_modes', namespace = self.namespace) or []):
                            if self.ADapi.get_state(self.heater, attribute='preset_mode', namespace = self.namespace) != 'boost':
                                self.ADapi.call_service('climate/set_preset_mode',
                                    entity_id = self.heater,
                                    preset_mode = 'boost',
                                    namespace = self.namespace
                                )

                elif self.ADapi.get_state(self.heater, attribute='preset_mode', namespace = self.namespace) == 'boost':
                    self.ADapi.call_service('climate/set_preset_mode',
                        entity_id = self.heater,
                        preset_mode = 'none',
                        namespace = self.namespace
                    )

                # Check if it is hot inside
                if (
                    in_temp > self.target_indoor_temp + 0.2
                    and self.ADapi.datetime(aware=True) - self.last_windy_time > datetime.timedelta(minutes = 45)
                ):
                    if self.weather.out_temp > self.screening_temp:
                        for s in self.screening:
                            s.try_screen_close()
                    if (
                        in_temp > self.target_indoor_temp + 0.6
                        and not afterDaytimeIncrease
                    ):
                        if self._fan_only_now(heater_temp):
                            if self._set_hvac_mode('fan_only'):
                                self.ADapi.run_in(self._set_indoortemp, 5) # To set silence to new fan mode, if time for it
                            return
                        # Lower by the computed adjustment, not below the lowest setpoint
                        lowered = min(heater_temp, max(new_temperature, self._lowest_heat()))
                        if round_half(lowered) < heater_temp and self._last_heat_setpoint_before_lowering is None:
                            self._last_heat_setpoint_before_lowering = heater_temp
                        new_temperature = lowered
                else:
                    for s in self.screening:
                        s.can_close_on_lux = False

            # Update with new temperature
            self.updateClimateTemperature(heater_temp = heater_temp, new_temperature = new_temperature, learn = learn)

        elif ac_state == 'cool':
            if heater_temp is None:
                return

            if self.windows_is_open:
                self._clear_power_offset()
                self._set_hvac_mode('fan_only')
                return

            doDaytimeIncreasing, afterDaytimeIncrease = self.DaytimeIncreasing()
            saving = self.DaytimeSaving()
            if (doDaytimeIncreasing or self._spend_shift()) and not saving:
                in_temp += self._shift(SHIFT_INCREASE)

            if saving:
                in_temp -= self._shift(SHIFT_DAY)
            else:
                # Wind/rain: same direction as in heating, less cooling needed (deliberate)
                if self.ADapi.datetime(aware=True) - self.last_windy_time < datetime.timedelta(minutes = 30):
                    in_temp -= 0.3
                elif self.weather.rain >= self.rain_level:
                    in_temp -= 0.3

            for s in self.screening:
                s.try_screen_close()

            set_fan_mode = False
            if (
                not self.ADapi.now_is_between('sunrise', 'sunset - 00:30:00')
                and self.weather.rain > 0
                and in_temp < self.target_indoor_temp + 2
            ):
                set_fan_mode = True
            elif in_temp < self.target_indoor_temp + 1:
                set_fan_mode = True
            if set_fan_mode:
                self._clear_power_offset()
                self._set_hvac_mode('fan_only')
                return
            if self.vacation_state:
                if in_temp < self.max_vacation_temp - 2:
                    self._clear_power_offset()
                    self._set_hvac_mode('fan_only')
                    return

            new_temperature = self._indoor_setpoint(heater_temp = heater_temp, in_temp = in_temp, mode = 'cool')

            # Cooling setpoints are not learned (they would pollute the heating data)
            if heater_temp != round_half(new_temperature):
                self._send_temperature(round_half(new_temperature))

        elif ac_state == 'fan_only':
            self._clear_power_offset()
            # Checking temperature hvac_mode == fan_only
            if (
                not self.windows_is_open
                and not self.vacation_state
            ):
                set_cool = False
                # No cooling when it is cold outside (outdoor below target - 4): airing out (opening a window) is better. Deliberate.
                if (
                    in_temp > self.target_indoor_temp + 2
                    and self.weather.out_temp > self.target_indoor_temp - 4
                ):
                    if (
                        self.ADapi.now_is_between('sunrise', 'sunset - 00:30:00')
                        and self.weather.rain == 0
                    ):
                        set_cool = True
                    elif in_temp > self.target_indoor_temp + 3:
                        set_cool = True
                    if set_cool:
                        self._set_hvac_mode('cool')

                elif in_temp <= self.target_indoor_temp + self._period_shift() - HEAT_RETURN_BELOW * self.unit_scale:
                    # owner: back to heat at target - 0.3, as the adaptive band floor (was: at target); the target moved
                    # by the period as on the heat side (owner 2026-12-18)
                    if not self._set_hvac_mode('heat'):
                        return   # sent within MODE_REPEAT: the setpoint run is already on its way
                    # Set new temperature after change to heating
                    if self._vacation_ended:
                        self.ADapi.run_in(self._set_indoortemp, 10)   # the heat run starts after the vacation
                    else:
                        self.ADapi.run_in(self._setHeatingTempFromPersisten, 10, offset = -1)
                    return
            elif not self.windows_is_open: # And vacation
                if (
                    in_temp <= self.target_indoor_temp -5
                    or in_temp <= self.vacation_temp + 2
                ):
                    # Set new temperature after change to heating
                    if self._set_hvac_mode('heat'):
                        self.ADapi.run_in(self._set_indoortemp, 20)
                elif in_temp > self.max_vacation_temp:
                    if self._set_hvac_mode('cool'):
                        self.ADapi.run_in(self._set_indoortemp, 20)
            self._vacation_ended = False   # still fan_only (room above target, or a window open): no start after the vacation

            if self.weather.out_temp > float(self.screening_temp):
                for s in self.screening:
                    s.try_screen_close()

        elif ac_state not in ('off', None) and ac_state not in UNAVAIL:
            # hvac state that is not heat/cool/fan_only/off. Log for notice.
            self.ADapi.log(
                f"Unregistered AC state: {ac_state}. {self.friendly_name()}. Will not automate",
                level = 'WARNING'
            )


class Screen:
    """ Class to control cover entities based on inside temperature and weather sensors. """

    def __init__(self, app,
        screen:str,
        windowsensors:list,
        lux_close:int,
        lux_open:int,
        lux_open_when_media_is_on:int,
        anemometer_speed_limit:int,
        cloud_cover_limit:float,
        not_when_home:list,
        mediaplayers:list,
        namespace:str
    ):
        self.ADapi = app.ADapi
        self.weather = app.weather
        self.namespace = namespace

            # Sensors
        self.screen = screen
        self.windowsensors = windowsensors
        self.mediaplayers = mediaplayers
        self.not_when_home = not_when_home

            # Variables
        self.lux_close:int = lux_close
        self.lux_open_normal:int = lux_open
        self.lux_open_when_media_is_on:int = lux_open_when_media_is_on
        self.anemometer_speed_limit:int = anemometer_speed_limit
        self.cloud_cover_limit:float = cloud_cover_limit   # close only below this cloud cover (%)
        self.can_close_on_lux:bool = False   # armed by a close attempt below lux_close, see weather_updated

        self.screen_position = self.ADapi.get_state(self.screen, attribute='current_position', namespace = self.namespace)

        self.ADapi.listen_event(self.weather_updated, 'WEATHER_CHANGE',
            namespace = self.namespace
        )

    def windowsopened(self) -> int:
        """ Returns number of opened windows. """
        opened:int = 0
        for window in self.windowsensors:
            if self.ADapi.get_state(window, namespace = self.namespace) == 'on':
                opened += 1
        return opened

    def _adopt_position(self) -> None:
        """ The cover had no current_position at startup (unavailable): the first number it reports is taken as the
            start, once, as a normal startup would have. A cover that never reports one stays as it is. """
        if self.screen_position is not None:
            return
        position = self.ADapi.get_state(self.screen, attribute='current_position', namespace = self.namespace)
        if isinstance(position, (int, float)) and not isinstance(position, bool):
            self.screen_position = position

    def try_screen_close(self) -> None:
        """ Checks conditions to close screens. """
        self._adopt_position()
        if (
            self.weather.rain == 0
            and self.weather.wind < self.anemometer_speed_limit
            and self.windowsopened() == 0
        ):
            for person in self.not_when_home:
                if self.ADapi.get_state(person, namespace = self.namespace) == 'home':
                    return

            if (
                self.weather.lux >= self.lux_close
                and self.weather.cloud_cover < self.cloud_cover_limit
            ):
                # Owner decision: closing needs the cover to report its own current_position (== 100, and equal
                # to what we last set); a cover that never reports it is left alone rather than guessed at.
                position = self.ADapi.get_state(self.screen, attribute='current_position', namespace = self.namespace)
                if position == self.screen_position and position == 100:
                    self.ADapi.call_service('cover/close_cover',
                        entity_id= self.screen,
                        namespace = self.namespace
                    )
                    self.screen_position = 0

            elif not self.can_close_on_lux:
                self.can_close_on_lux = True

    def weather_updated(self, event_name, data, **kwargs) -> None:
        """ Listens for weather change from the weather app. """
        self.retry_on_weather()

    def retry_on_weather(self) -> None:
        """ The weather changed (WEATHER_CHANGE, or an own lux, rain or wind sensor): opens when the open conditions
            say so. Else a screen that waits for lux (can_close_on_lux, armed by a close attempt below lux_close) tries
            to close again; try_screen_close checks the lux and cloud cover in use now, whatever source they came
            from, so the event itself need not carry a lux value. """
        if (
            not self.check_if_try_screen_open()
            and self.can_close_on_lux
        ):
            self.try_screen_close()

    def check_if_try_screen_open(self) -> bool:
        """ Checks conditions from configured weather sensors before trying to open or screens. """
        if self._check_mediaplayers_off():
            lux_open = self.lux_open_normal
        else:
            lux_open = self.lux_open_when_media_is_on
        if (
            self.weather.rain > 0
            or self.weather.wind > self.anemometer_speed_limit
            or self.weather.lux < lux_open
        ):
           self.try_screen_open()
           return True

        return False

    def try_screen_open(self) -> None:
        """ Checks conditions to open screens. """
        self._adopt_position()
        if (
            self.windowsopened() == 0
            and self.screen_position != 100
        ):
            openme = False
            position = self.ADapi.get_state(self.screen, attribute='current_position', namespace = self.namespace)
            if position != self.screen_position and self.weather.lux <= 400:
                openme = True   # at dusk always open, also after the cover was moved by hand
            elif position == self.screen_position:
                openme = True
            if openme:
                self.ADapi.call_service('cover/open_cover',
                    entity_id= self.screen,
                    namespace = self.namespace
                )
                if self.screen_position is not None or position is not None:
                    self.screen_position = 100
                # owner 2026-12-20: a cover that has not reported a position yet gets the open, but its position stays
                # unknown, so the first number it reports is adopted (_adopt_position); until then it gets the open at
                # every weather event that asks for one

    def _check_mediaplayers_off(self) -> bool:
        for mediaplayer in self.mediaplayers:
            if self.ADapi.get_state(mediaplayer, namespace = self.namespace) == 'on':
                return False
        return True


class Notify_Mobiles:
    """ Class to send notification with 'notify' HA integration """

    def __init__(self, api, namespace = 'default'):
        self.ADapi = api
        self.namespace = namespace

    def send_notification(self, **kwargs) -> None:
        """ Sends notification to recipients via Home Assistant notification, at once: the keys for later delivery
            (deliver, wait_until_home, max_wait_hours) are for a notify app and are ignored here. """
        message:str = kwargs['message']
        message_title:str = kwargs.get('message_title', 'Home Assistant')
        message_recipient:list = kwargs.get('message_recipient') or []
        data = kwargs.get('data')

        for re in message_recipient:
            # The tag and 'clear_notification' are for the Companion app: other notify services would show the text
            companion = str(re).startswith('mobile_app_')
            if message == 'clear_notification' and not companion:
                continue
            self.ADapi.call_service(f'notify/{re}',
                title = message_title,
                message = message,
                namespace = self.namespace,
                **({'data': data} if data and companion else {})
            )
