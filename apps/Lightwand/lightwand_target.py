""" What a light decides, as data. Dataclasses only: nothing here talks to AppDaemon.

A request to a light (mode change, motion, timer) is resolved into one Target without changing anything,
and Light._apply(target) is the one place that then sends the commands and stores the result. """

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Tuple


@dataclass(frozen = True)
class Conditions:
    """ What may keep a light from being turned on. As part of a Target: the values to store,
    where None leaves the stored value as it is. """

    on: bool                    # 'conditions' pass (True when there are none)
    keep_on: Optional[bool]     # 'keep_on_conditions' pass (False when there are none)
    lux: Optional[bool]         # the lux constraints allow light


@dataclass(frozen = True)
class DimPlan:
    """ A dim by one brightness step per 'dimrate' minutes that starts with this command. """

    decrease: bool              # dim down (True) or up (False)
    target: int                 # brightness the dim ends at
    dimrate: int                # minutes per step
    now: datetime               # when it was decided. The first step is one dimrate later


@dataclass(frozen = True)
class Target:
    """ What to do with a light, and what to remember about it. None / False: nothing to do for that part.

    action:
      'none'          no command
      'leave'         the light stays as it is ('manual', 'pass' on a light that is on, custom, manual override)
      'off'           turn off
      'on'            turn on with light_data (None: plain on, the light keeps its brightness)
      'max'           turn on at full brightness (fire, wash)
      'adaptive'      turn on and hand the brightness to Adaptive Lighting
      'sleep_on'      turn the Adaptive Lighting sleep switch on (night)
      'adjust_wait'   state 'adjust' on a light that is off: wait until it is turned on by hand
      'reenter_mode'  motion does not steer the light: setLightMode(reenter_lightmode) decides
    """

    action: str = 'none'

    # ---- What to remember. Stored before the command is sent.
    motion: Optional[bool] = None               # new 'motion'
    were_motion: Optional[bool] = None          # new 'wereMotion'
    conditions: Optional[Conditions] = None     # new current_OnCondition / _keep_on_Condition / _LuxCondition
    lightmode: Optional[str] = None             # new 'lightmode'

    # ---- The command
    light_data: Optional[dict] = None           # 'on': final payload, after dim, offset and clamp
    stop_dim: bool = False                      # stop a running dim
    dim: Optional[DimPlan] = None               # dim to start
    adaptive_off: bool = False                  # take the brightness back from Adaptive Lighting
    adaptive_settings: Optional[dict] = None    # 'adaptive': arguments for adaptive_lighting/change_switch_settings
    reenter_lightmode: Optional[str] = None     # 'reenter_mode': the light mode to go through setLightMode with
    warn_once: Optional[Tuple[str, str]] = None # (key, text) of a WARNING that is logged once per key
    warning: Optional[str] = None               # WARNING that is logged every time

    # ---- What to remember about the command
    automation_set: Optional[bool] = None       # the light is where the automation wants it
    adjust_active: Optional[bool] = None        # the active state is 'adjust' (stored once the command is out)
    adjust_args: Optional[tuple] = None         # what to resolve again when an 'adjust' light is turned on by hand
    once_key: Optional[str] = None              # 'on' from a 'set_once' / 'remember' entry: the key of that entry
    once_full: bool = False                     # ... and light_data is its full send of the day

    # The decision failed with this exception. What was decided before it is in the other fields:
    # that part is applied, the light command itself is not sent, and the exception is raised.
    error: Optional[Exception] = None
