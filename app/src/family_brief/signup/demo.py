"""`parent-recap signup demo`: makes the Demo Household (#1155, ADR 0058), as `sudo admin demo`
runs it, as the sign-up service's user: a Household's user, through the household host as a
family's is made, then `signup household` run as it with `{"demo": true}`, which writes its fixed
config, its fixture archive and its job (demo/hosted.py). No Gateway Key is minted and no Brief
is sent. households.json marks it `demo`, so `signup status` names it without checking or
counting it, and `admin` leaves it out of the nightly check and the deploy check. There is only
one: once it is made, this says which it is and makes no other.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Callable

from .host import PROGRAM, HostError, HouseholdHost, user_name
from .invites import HouseholdRecord, Store
from .server import HOUSEHOLD_SECONDS, _last_json

NOTE = "Demo Household"


def make(store: Store, host: HouseholdHost,
         now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> int:
    """Makes the Demo Household unless there is one, and prints its label."""
    from ..demo.hosted import JOB_AT
    made = [h.user for h in store.households() if h.demo]
    if made:
        print(made[0])
        print(f"The Demo Household is {made[0]} already; set its password with sudo admin demo password.",
              file=sys.stderr)
        return 0
    name = user_name()
    try:
        host.create_user(name)
        code, out = host.run_as(name, [PROGRAM, "signup", "household"], json.dumps({"demo": True}),
                                HOUSEHOLD_SECONDS)
        said = _last_json(out)
        if code != 0 or said.get("result") != "created":
            raise HostError(f"signup household said {said.get('result', code)}"
                            + (f": {said['reason']}" if said.get("reason") else ""))
    except Exception as e:  # noqa: BLE001 - said, and its user taken back
        print(f"❌ The Demo Household wasn't made: {e}", file=sys.stderr)
        try:
            host.remove_user(name)
        except Exception as undo:  # noqa: BLE001
            print(f"⚠️ Its user {name} couldn't be removed: {undo}", file=sys.stderr)
        return 1
    store.add_household(HouseholdRecord(name, JOB_AT, now().isoformat(), NOTE, demo=True))
    print(name)
    print(f"Made the Demo Household {name}. Set its password with sudo admin demo password.", file=sys.stderr)
    return 0
