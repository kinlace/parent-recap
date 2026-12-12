"""The sign-up's counts from its environment, such as HOSTED_CAP (#1176): a whole number of at
least 0, the default when unset, anything else refused; and admin's copy of their defaults."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from family_brief.signup.invites import ALERT, CAP, setting

ADMIN = Path(__file__).parents[3] / "ops" / "gateway" / "admin"


@pytest.mark.parametrize("given, expected", [(None, 25), ("", 25), (" 40 ", 40), ("0", 0)])
def test_the_cap_is_read_from_the_environment(given, expected):
    environ = {} if given is None else {"HOSTED_CAP": given}
    assert setting(environ, "HOSTED_CAP", 25) == expected


@pytest.mark.parametrize("given", ["-1", "twenty", "2.5"])
def test_a_cap_that_isn_t_a_count_is_refused(given):
    with pytest.raises(ValueError, match="HOSTED_CAP"):
        setting({"HOSTED_CAP": given}, "HOSTED_CAP", 25)


def test_admin_s_defaults_are_the_sign_up_s():
    # ops/gateway/admin can't import the program, so it keeps its own copy.
    found = re.search(r"^CAP, ALERT = (\d+), (\d+)$", ADMIN.read_text(encoding="utf-8"), re.M)
    assert found and (int(found[1]), int(found[2])) == (CAP, ALERT)
