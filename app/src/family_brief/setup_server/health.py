"""The health check the check page runs once it's confirmed, and doctor's checks as the page shows
them, at Check and at Finish: by the key doctor gives each, never its words."""
from __future__ import annotations

from http import HTTPStatus
from typing import Any

from .. import failure, ops, setup_save
from .context import Action, Context, Phase, Reply, nothing_to_give

# Check: the health check, and how it ended. Warnings alone don't hold setup up.
HEALTH_RESULTS = ("checking", "ok", "not-ok", "no-check")
# Doctor's checks as the check page names them. Any other is `other`.
HEALTH_CHECKS = {"config": "config", "recipients": "recipients", "language": "language",
                 "gmail": "gmail", "claude": "ai", "codex": "ai", "gateway": "gateway",
                 "gateway-key": "gateway", "gateway-sends": "gateway", "gmail-sends": "gmail-sends",
                 "wilma": "wilma", "whatsapp": "whatsapp",
                 "whatsapp-library": "whatsapp-library",
                 "myclub": "myclub", "calendar_link": "calendar_link", "eepos": "eepos", "evaka": "evaka", "local_files": "local_files",
                 "socialschools": "socialschools", "konnect": "konnect",
                 "calendar": "calendar",
                 "weekend": "weekend"}
# A language's, a Kid's MyClub, a calendar link's, an Eepos school's, an eVaka city's and a Konnect
# portal's checks carry the language, the Kid, the link's name, the school, the city or the portal
# too, from their subject.
HEALTH_SUBJECTS = {"language": "language", "myclub": "kid", "calendar_link": "link",
                   "eepos": "school", "evaka": "city",
                   "konnect": "portal"}
# The scheduled job's checks, which aren't run before Finish installs it; Windows adds the last two.
SCHEDULE_CHECKS = frozenset({"schedule", "last-run", "wake", "sign-in-after-update"})
# Doctor's checks as Finish names them, with the scheduled job's. Windows' Wake check says what the
# wake outcome does, so Finish leaves it out.
FINISH_CHECKS = {**HEALTH_CHECKS, "schedule": "schedule", "last-run": "last-run",
                 "sign-in-after-update": "sign-in-after-update"}
# Doctor's check of the Settings and Check entries, which the install made before the page opened,
# its line on the program's own update, which Finish shows with its switch, and its line on the
# Run Report (ADR 0048), its count of the Agent Connector's calls, and its Agent Relay lines (ADR
# 0062), which setup never turns on: not the health check's to show.
DOCTOR_ONLY = frozenset({"entries", "updates", "run-report", "agent-connector", "relay",
                         "relay-connection", "relay-certificate", "relay-agents"})
FINISH_LEAVES_OUT = frozenset({"wake", *DOCTOR_ONLY})
HEALTH_STATUSES = {ops.OK: "ok", ops.WARN: "warn", ops.FAIL: "fail"}


class Health(Phase):
    def routes(self) -> dict[str, Action]:
        return {"api/check/health": self.check_health}

    def check_health(self, raw: Any) -> Reply:
        """How the health check went: `checking` while it runs. Each check by its name and status,
        and one that isn't OK with what doctor says about it, for the family to copy to us."""
        if raw != {}:
            return HTTPStatus.BAD_REQUEST, nothing_to_give()
        return HTTPStatus.OK, self.context.runs.get("health") or {"result": "no-check"}


def run(context: Context) -> None:
    """Runs the health check, without the scheduled job's checks, and moves setup on to the first
    Brief unless a check fails. How it went is the context's `health` run."""
    try:
        results = ops.health_checks(str(context.config), schedule=False)
        checks = [health_check(c) for c in results if c.key not in SCHEDULE_CHECKS | DOCTOR_ONLY]
        if any(c["status"] == "fail" for c in checks):
            done = {"result": "not-ok", "checks": checks}
        else:
            with context.connect.lock:
                out = setup_save.save(context.config, {"progress": {"phase": "first-brief"}})
            done = {"result": "ok", "checks": checks, "progress": out["progress"]} \
                if out["result"] == "saved" else {"result": "not-ok", "checks": checks}
    except Exception as e:  # never leave the page checking
        done = {"result": "not-ok", "checks": [{"check": "other", "status": "fail",
                                                "detail": failure.of(e, "The health check")}]}
    context.runs["health"] = done


def health_check(check: ops.Check, names: dict[str, str] = HEALTH_CHECKS) -> dict[str, Any]:
    """One of doctor's checks as the check page shows it, or Finish with its own `names`: with why
    it isn't OK, where doctor says, and the groups that's about, whose names the check page shows
    anyway. One that isn't OK also carries doctor's detail, which the page folds under "Details
    for the Parent Recap team" with a Copy button (#500). An OK check's detail stays out: it can
    quote an address and says nothing that needs fixing."""
    out: dict[str, Any] = {"check": names.get(check.key, "other"),
                           "status": HEALTH_STATUSES.get(check.status, "warn")}
    if check.key in HEALTH_SUBJECTS and check.subject is not None:
        out[HEALTH_SUBJECTS[check.key]] = check.subject
    if check.reason:
        out["reason"] = check.reason
    if check.groups:
        out["groups"] = list(check.groups)
    if out["status"] != "ok" and check.detail:
        out["detail"] = check.detail
    return out
