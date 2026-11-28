"""
Single source of truth for who sees what. Change the matrix, not code
scattered across routes or templates.

Three roles:
  admin      - you and Justin. Everything, plus user management and settings.
  technician - Kelvin, Robert, Alex, Francis. Everything operational,
               not settings/user management.
  client     - GTL themselves. Restricted: fleet health and feedback
               tracking, not tampering, not internal investigation
               notes, not raw exports.

PANEL_ACCESS controls which dashboard panels a role can see at all.
DATA_KEYS_BLOCKED controls which keys are stripped out of the JSON
payload before it ever reaches the browser, for panels a client CAN
see but with a reduced version (e.g. Critical Assets minus internal
investigation reasoning).
"""

import json
import os

ROLES = ("admin", "technician", "client")

# Human-readable names for the Roles & Visibility editor, so the UI
# never has to show raw panel ids like "p-tquality" to a person.
PANEL_LABELS = {
    "p-exec": "Executive Dashboard",
    "p-full": "Full Data",
    "p-critical": "Critical Assets",
    "p-offline": "Offline Assets",
    "p-pending": "Pending Feedback",
    "p-border": "Border Risk",
    "p-recovered": "Recovered / New",
    "p-healthy": "Healthy Fleet",
    "p-known": "Known Issues",
    "p-activity": "Recent Activity",
    "p-settings": "Settings",
    "p-users": "Manage Users",
    "p-priority": "Priority Overlap",
    "p-tsummary": "Tampering Summary",
    "p-tconfirmed": "Confirmed Cases",
    "p-tunconfirmed": "Unconfirmed Cases",
    "p-tquality": "Data Quality Log",
    "p-tchecked": "Checked Assets",
    "p-asset-install": "Asset Install Dates",
    "p-activitylog": "Activity & Audit Log",
    "p-ddr": "DDR Reports",
}

# Which data sections each panel needs to render. This is what makes
# the Roles & Visibility matrix the single source of truth: a section is
# stripped from a role's response only when that role can't open any
# panel that needs it. Before this, panel access and data filtering were
# two separate hardcoded lists, so granting a role a panel in the editor
# produced a visible-but-empty panel - the nav said yes, the payload
# still said no.
PANEL_SECTIONS = {
    "p-full":         {"full"},
    "p-border":       {"border"},
    "p-settings":     {"settingsRows"},
    "p-priority":     {"doubleFlagged"},
    "p-tsummary":     {"severityBands", "topVehicles", "tamperCards"},
    "p-tconfirmed":   {"tamperConfirmed"},
    "p-tunconfirmed": {"tamperUnconfirmed"},
    "p-tquality":     {"qualityLog"},
    "p-tchecked":     {"tamperChecked"},
}

# Same idea for the KPI counters that belong to a specific panel: shown
# only if the role can open the panel those numbers come from.
PANEL_KPI_KEYS = {
    "p-border":       {"border"},
    "p-priority":     {"doubleFlagged"},
    "p-tsummary":     {"tamperGapsChecked", "nullGpsExcluded"},
    "p-tconfirmed":   {"tamperConfirmed"},
    "p-tunconfirmed": {"tamperUnconfirmed"},
}

# The raw xlsx blobs are never sent to anyone in the JSON payload,
# regardless of role or panel - /api/export/<name> serves them from disk
# on demand, gated separately by EXPORT_ACCESS.
NEVER_SENT_SECTIONS = {"xlsxB64", "tamperB64"}

_DEFAULT_PANEL_ACCESS = {
    "p-exec":          ("admin", "technician", "client"),
    "p-full":          ("admin", "technician"),
    "p-critical":      ("admin", "technician", "client"),   # client sees a reduced version, see below
    # Same rows as critical/pending/healthy/known (no new data section -
    # see PANEL_SECTIONS above, nothing added there on purpose), just a
    # user-adjustable "how long silent" cut instead of the system's own
    # fixed offline_threshold_days. Every role gets it for the same
    # reason p-critical does: it's a VIEW of data already theirs.
    "p-offline":       ("admin", "technician", "client"),
    "p-pending":       ("admin", "technician", "client"),
    "p-border":        ("admin", "technician"),
    "p-recovered":     ("admin", "technician", "client"),
    "p-healthy":       ("admin", "technician", "client"),
    "p-known":         ("admin", "technician", "client"),   # explained-offline, no follow-up needed - client-facing by design
    "p-activity":      ("admin", "technician", "client"),   # global feedback feed - everyone should be able to see what's been reported and by whom
    "p-settings":      ("admin",),
    "p-users":         ("admin",),
    "p-priority":      ("admin", "technician"),
    "p-tsummary":      ("admin", "technician"),
    "p-tconfirmed":    ("admin", "technician"),
    "p-tunconfirmed":  ("admin", "technician"),
    "p-tquality":      ("admin", "technician"),
    "p-tchecked":      ("admin", "technician"),
    # Billing tool: pulls every asset across every org straight from the
    # MiX API on demand. Admin-only, deliberately not technician - unlike
    # every other panel above, which is operational.
    "p-asset-install": ("admin",),
    # Shows every account's activity across every client, unscoped - a
    # technician restricted to specific clients could otherwise use this
    # to see who's doing what on clients they have no access to
    # themselves. Admin-only, same reasoning as p-asset-install above.
    "p-activitylog": ("admin",),
    # Generates/emails a per-client device report - an operational
    # export like Full Data's own export button, not something a client
    # role needs a dashboard panel for (they receive the result by
    # email, same as the Fleet Integrity/Tampering exports).
    "p-ddr": ("admin", "technician"),
}

# Overrides saved from the Roles & Visibility editor live in their own
# file, never by rewriting this module - so the shipped defaults above
# stay readable and a bad save can always be undone by deleting the
# file. PANEL_ACCESS is rebuilt from defaults + overrides on import and
# again whenever the editor saves.
# Who can create/edit/delete user accounts and clients, and edit which
# role sees which panel. Admin only: a technician who could do this
# could give themselves (or a new account) any access they liked.
ACCOUNT_ADMIN_ROLES = ("admin",)

# Never assignable to any role outside ACCOUNT_ADMIN_ROLES, whatever the
# Roles & Visibility editor (or an old role_panels.json) says.
_ADMIN_ONLY_PANELS = ("p-users",)

_OVERRIDES_PATH = os.path.join(os.path.dirname(__file__), "database", "role_panels.json")


def _load_overrides():
    if not os.path.exists(_OVERRIDES_PATH):
        return {}
    try:
        with open(_OVERRIDES_PATH) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}  # unreadable/corrupt override file falls back to shipped defaults, never crashes login


def _build_panel_access():
    overrides = _load_overrides()
    access = {}
    for panel, default_roles in _DEFAULT_PANEL_ACCESS.items():
        roles = overrides.get(panel, list(default_roles))
        clean = [r for r in ROLES if r in roles]
        if panel in _ADMIN_ONLY_PANELS:
            clean = [r for r in clean if r in ACCOUNT_ADMIN_ROLES] or list(ACCOUNT_ADMIN_ROLES)
        access[panel] = tuple(clean)
    return access


PANEL_ACCESS = _build_panel_access()


class LockoutError(ValueError):
    """Raised when a save would leave nobody able to reach this editor."""


def save_panel_access(new_access: dict):
    """
    Persists a full panel->roles map from the Roles & Visibility editor
    and reloads PANEL_ACCESS in place. Every panel is freely assignable
    to every role - the one refusal is stripping p-users from all three
    roles at once, which would make the editor permanently unreachable
    with no way back short of editing JSON on the server (and on Render's
    free tier there's no shell to do it from). Leaving it with at least
    one role keeps every other combination available.
    """
    cleaned = {
        panel: [r for r in ROLES if r in new_access.get(panel, [])]
        for panel in _DEFAULT_PANEL_ACCESS
    }
    if "admin" not in cleaned.get("p-users", []):
        raise LockoutError(
            "Admin must keep Manage Users, otherwise nobody "
            "can reach this editor again to undo the change."
        )
    for panel in _ADMIN_ONLY_PANELS:
        cleaned[panel] = [r for r in cleaned[panel] if r in ACCOUNT_ADMIN_ROLES]
    os.makedirs(os.path.dirname(_OVERRIDES_PATH), exist_ok=True)
    with open(_OVERRIDES_PATH, "w") as f:
        json.dump(cleaned, f, indent=2)
    PANEL_ACCESS.clear()
    PANEL_ACCESS.update(_build_panel_access())
    return PANEL_ACCESS


# Fields stripped from each row of "critical" and "full" data before
# a client-role response is built, even on panels they're allowed to
# open. Internal reasoning and cross-referenced tampering evidence
# never reaches a client response, full stop.
CLIENT_ROW_FIELD_BLOCKLIST = {"reasons", "borderDetail"}

EXPORT_ACCESS = {
    "integrity_xlsx": ("admin", "technician"),
    "tampering_xlsx": ("admin", "technician"),
}

# Staff-only actions (DDR, tamper checks, check-ins, polling...). Client
# role is external (GTL themselves) and never gets these. Despite the
# name, this is NOT who manages accounts - see ACCOUNT_ADMIN_ROLES.
MANAGE_USERS_ROLES = ("admin", "technician")


# ---- Per-client data access ---------------------------------------------
# Admin is the highest level of account and sees every client, including
# ones added after their account was created - so admin is deliberately
# NOT expressed as "assigned to every client", which would silently go
# stale the moment a new client is registered.
#
# Everyone else sees only the clients explicitly assigned to their
# account (the Clients column on the Users sheet). An empty assignment
# therefore means NO data, not all data: defaulting the other way would
# mean any account created without clients silently gets the whole
# estate, which is exactly the wrong direction for a mistake to fail in.
ALL_CLIENTS_ROLES = ("admin",)

# Row lists in the dashboard payload that carry a per-asset "client"
# field and must therefore be scoped. Anything asset-shaped belongs
# here; sections without a client field are handled separately below.
CLIENT_SCOPED_SECTIONS = (
    "full", "critical", "criticalCards", "pending", "healthy", "knownIssues",
    "border", "recoveredList", "newlyOfflineList", "doubleFlagged",
)

# Sections that identify vehicles by plate but carry no client field of
# their own - the tampering analysis and its quality log are built from
# the raw report files, which have no concept of a client. They leak
# just as badly if left unscoped (an unassigned technician was seeing 73
# GTL plates through these four before they were handled), so they're
# scoped by resolving each plate back to its owning client.
PLATE_SCOPED_SECTIONS = (
    "tamperConfirmed", "tamperUnconfirmed", "tamperCards", "tamperChecked",
    "qualityLog", "topVehicles", "recentActivity",
)

# Plain lists of plate strings, same reasoning as above.
PLATE_LIST_SECTIONS = ("_skipped_plates", "recovered", "newlyOffline")


def sees_all_clients(role):
    return role in ALL_CLIENTS_ROLES


def visible_clients(role, assigned_clients):
    """
    Which clients this session may see. None means "no restriction"
    (admin); a set means exactly those. Kept separate from the empty
    set, which means "restricted, and entitled to nothing".
    """
    if sees_all_clients(role):
        return None
    return {str(c).strip() for c in (assigned_clients or []) if str(c).strip()}


def can_grant_clients(granter_role, granter_clients, requested_clients):
    """
    Whether a user may assign this set of clients to someone else.
    Nobody can hand out access they don't themselves hold - only admin,
    who holds everything. Returns (ok, disallowed_list) so the caller
    can name exactly what was refused instead of a blanket "denied".
    """
    requested = [str(c).strip() for c in (requested_clients or []) if str(c).strip()]
    allowed = visible_clients(granter_role, granter_clients)
    if allowed is None:
        return True, []
    disallowed = sorted({c for c in requested if c not in allowed})
    return (not disallowed), disallowed


def filter_payload_for_clients(data: dict, allowed):
    """
    Drops every asset row belonging to a client this session may not
    see. Returns a NEW dict; never mutates the original.

    This is a SECURITY boundary, not a display preference: the rows are
    removed from the HTTP response itself, so a restricted session
    cannot recover another client's data from the payload no matter what
    the frontend does with it.

    allowed=None (admin) short-circuits and returns the data untouched.

    Rows with no client at all are treated as restricted and dropped.
    That is the safe direction: an unmapped platform account is a
    configuration gap, and showing its vehicles to someone scoped to a
    specific client would be a real leak, whereas hiding them is merely
    incomplete - and visibly so to the admin, who still sees them.
    """
    if allowed is None:
        return data

    filtered = dict(data)
    for section in CLIENT_SCOPED_SECTIONS:
        rows = filtered.get(section)
        if isinstance(rows, list):
            filtered[section] = [r for r in rows
                                 if isinstance(r, dict) and str(r.get("client", "")).strip() in allowed]

    # Built from the ORIGINAL rows, before the filtering above - the
    # whole point is to recognise plates belonging to clients this
    # session cannot see, and those rows are gone from `filtered`.
    plate_owner = {
        str(r.get("plate", "")).strip(): str(r.get("client", "")).strip()
        for r in (data.get("full") or []) if isinstance(r, dict) and r.get("plate")
    }

    def plate_visible(plate):
        # Unknown plate -> not visible. Fail closed, same reasoning as
        # an unmapped client above.
        return plate_owner.get(str(plate).strip(), "") in allowed

    for section in PLATE_SCOPED_SECTIONS:
        rows = filtered.get(section)
        if isinstance(rows, list):
            filtered[section] = [r for r in rows
                                 if isinstance(r, dict) and plate_visible(r.get("plate", ""))]
    for section in PLATE_LIST_SECTIONS:
        rows = filtered.get(section)
        if isinstance(rows, list):
            filtered[section] = [p for p in rows if isinstance(p, str) and plate_visible(p)]

    # severityBands has no rows and no plates of its own - it's a
    # per-band tally over the tampering cases - so the row filters above
    # leave it whole. ADT was shown "276 flagged gaps" from it while
    # every table on the page was correctly empty. Recomputed from the
    # cases that actually survived.
    if isinstance(filtered.get("severityBands"), list):
        filtered["severityBands"] = _recount_severity_bands(filtered)

    # Same for sevCounts (the Fleet Status Breakdown donut and Escalation
    # Severity chart): a fleet-wide tally of every escalation's severity,
    # so a scoped technician or client saw every client's Elevated/High/
    # Critical counts. Re-tallied from the surviving rows, the same way
    # control_room._build_data() and the browser's applyClientView() do.
    if isinstance(filtered.get("sevCounts"), dict):
        sev = {k: 0 for k in filtered["sevCounts"]}
        for r in filtered.get("full") or []:
            if isinstance(r, dict) and r.get("status") == "Technical Escalation" and r.get("severity"):
                sev[r["severity"]] = sev.get(r["severity"], 0) + 1
        filtered["sevCounts"] = sev

    # KPIs are counts derived from those same rows, so leaving them
    # untouched would tell a restricted viewer exactly how many assets
    # exist outside their scope - the numbers must be recomputed from
    # what actually survived the filter, not merely re-sent.
    if isinstance(filtered.get("kpi"), dict):
        filtered["kpi"] = _recount_kpis(filtered)
    return filtered


def _recount_severity_bands(filtered):
    """Re-tallies each severity band over the surviving tampering cases,
    keeping the band definitions (name/rule) so the table still renders
    every band - including ones that are now legitimately zero."""
    def tally(rows, name):
        return sum(1 for r in rows
                   if isinstance(r, dict) and (r.get("severity") or r.get("Severity")) == name)

    confirmed = filtered.get("tamperConfirmed") or []
    unconfirmed = filtered.get("tamperUnconfirmed") or []
    bands = []
    for band in filtered.get("severityBands") or []:
        if not isinstance(band, dict):
            continue
        name = band.get("severity")
        bands.append({**band, "confirmed": tally(confirmed, name), "unconfirmed": tally(unconfirmed, name)})
    return bands


def _recount_kpis(filtered):
    """Recomputes the headline counts from the already-client-filtered
    rows. Only the asset-derived figures are touched; tampering totals
    are left alone because their sections aren't asset-shaped and are
    already gated by the panel matrix."""
    kpi = dict(filtered.get("kpi") or {})
    rows = [r for r in filtered.get("full", []) if isinstance(r, dict)]
    if not rows:
        # No visible assets at all - report honest zeros rather than
        # leaving the previous fleet-wide numbers standing.
        for key in ("total", "online", "escalations", "pending", "border", "knownIssues"):
            if key in kpi:
                kpi[key] = 0
        if "healthPct" in kpi:
            kpi["healthPct"] = 0
        return kpi

    def count(pred):
        return sum(1 for r in rows if pred(r))

    kpi["total"] = len(rows)
    kpi["online"] = count(lambda r: r.get("status") == "Online")
    kpi["escalations"] = count(lambda r: r.get("status") == "Technical Escalation")
    kpi["pending"] = count(lambda r: r.get("status") == "Pending Customer Confirmation")
    kpi["knownIssues"] = count(lambda r: r.get("status") == "Known Issue")
    kpi["border"] = count(lambda r: r.get("border") == "Yes")
    kpi["healthPct"] = round(kpi["online"] / len(rows) * 100) if rows else 0
    # Every KPI derived from a scoped SECTION rather than from `full`
    # needs its own recount. Missing these showed ADT a summary of "8
    # confirmed, 268 unconfirmed" tampering cases above a correctly
    # empty table - all of them GTL's, and none of them ADT's business.
    # A count is data: it tells a viewer how much exists outside their
    # scope even when every row has been removed.
    section_counts = {
        "doubleFlagged": "doubleFlagged",
        "tamperConfirmed": "tamperConfirmed",
        "tamperUnconfirmed": "tamperUnconfirmed",
        "nullGpsExcluded": "qualityLog",
        # Same reasoning as the others: recoveredList/newlyOfflineList are
        # already filtered above, but kpi.recovered/newlyOffline back the
        # "Online" card's footer and the day-over-day tiles directly - left
        # alone they reported the whole fleet's counts above a correctly
        # empty Recovered/New table for a scoped client.
        "recovered": "recoveredList",
        "newlyOffline": "newlyOfflineList",
    }
    for kpi_key, section in section_counts.items():
        if kpi_key in kpi:
            kpi[kpi_key] = len([r for r in filtered.get(section, []) if isinstance(r, dict)])

    # gaps_checked counts every movement gap the tampering engine
    # examined across the whole import. It's a processing statistic with
    # no per-vehicle rows behind it, so it cannot be attributed to a
    # client at all - and leaving it whole would report another client's
    # analysis volume. Zero is the honest answer for a scoped viewer:
    # we cannot say how much of it was theirs.
    if "tamperGapsChecked" in kpi:
        kpi["tamperGapsChecked"] = 0
    return kpi


def allowed_panels(role):
    return [p for p, roles in PANEL_ACCESS.items() if role in roles]


def blocked_sections_for(role):
    """Sections this role can't reach, derived from the panel matrix:
    a section is blocked only when no panel needing it is open to them."""
    open_panels = set(allowed_panels(role))
    blocked = set()
    for panel, sections in PANEL_SECTIONS.items():
        if panel not in open_panels:
            blocked |= sections
    # A section stays visible if ANY open panel needs it, so re-allow
    # anything another granted panel legitimately requires.
    for panel in open_panels:
        blocked -= PANEL_SECTIONS.get(panel, set())
    return blocked | NEVER_SENT_SECTIONS


def blocked_kpi_keys_for(role):
    open_panels = set(allowed_panels(role))
    blocked = set()
    for panel, keys in PANEL_KPI_KEYS.items():
        if panel not in open_panels:
            blocked |= keys
    for panel in open_panels:
        blocked -= PANEL_KPI_KEYS.get(panel, set())
    return blocked


def filter_payload_for_role(data: dict, role: str) -> dict:
    """Returns a NEW dict safe to serialize and send to this role.
    Never mutates the original. This is the one function every route
    must call before jsonify()-ing dashboard data.

    What gets stripped now follows the Roles & Visibility matrix rather
    than a separate hardcoded client list, so ticking a panel in the
    editor actually delivers that panel's data instead of rendering it
    empty. The raw xlsx blobs are the one unconditional exclusion."""
    filtered = {k: v for k, v in data.items() if k not in blocked_sections_for(role)}

    blocked_kpis = blocked_kpi_keys_for(role)
    if blocked_kpis and "kpi" in filtered:
        filtered["kpi"] = {k: v for k, v in filtered["kpi"].items() if k not in blocked_kpis}

    # Internal investigation reasoning stays out of client responses
    # regardless of panel grants - these are free-text notes your team
    # writes for itself, not a panel that can be handed over.
    if role == "client":
        for section_key in ("critical", "healthy", "pending", "criticalCards", "knownIssues", "full"):
            if section_key in filtered and isinstance(filtered[section_key], list):
                filtered[section_key] = [
                    {k: v for k, v in row.items() if k not in CLIENT_ROW_FIELD_BLOCKLIST}
                    for row in filtered[section_key]
                ]
    return filtered
