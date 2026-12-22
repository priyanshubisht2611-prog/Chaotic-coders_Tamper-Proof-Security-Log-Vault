"""
Rule-based behavioural risk scoring and authentication-attack detection.

Two independent parts, both computed from config.LOG_FILE:

1. Per-user risk score (simple, explainable rules - no machine learning):
   each event adds the points in SCORING_RULES, events between 23:00 and
   06:00 add OFF_HOURS_POINTS. 0-24 LOW, 25-49 MEDIUM, 50+ HIGH.

2. Sliding-window detectors over a DETECTION_WINDOW_SECONDS window:
   BRUTE_FORCE          >= BRUTE_FORCE_MIN_FAILURES failures against ONE user
   PASSWORD_SPRAY       failures against >= SPRAY_MIN_USERS different users from ONE IP
   CREDENTIAL_STUFFING  >= STUFFING_MIN_FAILURES failures from an IP, then a
                        success from the same IP (a guess probably worked)
   Overlapping windows are merged into one alert, so a long attack is one
   alert with a large count rather than hundreds of alerts. A detected attack
   also raises the score of the targeted / compromised user.

Log lines understood (written by log_generator.py and live_demo.py):
    [2026-12-22 10:00:00] [WARN] AUTH_FAILURE user=alice ip=203.0.113.7
    [2026-12-22 10:00:00] AUTH_FAILURE user=alice ip=203.0.113.7
ISO timestamps ("2026-12-22T10:00:00Z") and extra trailing text are accepted.
Lines that do not match, or carry an impossible date, are ignored.
"""
import re
from collections import Counter, defaultdict, namedtuple
from datetime import datetime

import config

# ---- tunable thresholds -----------------------------------------------------------
DETECTION_WINDOW_SECONDS = 300          # 5 minutes
BRUTE_FORCE_MIN_FAILURES = 5
SPRAY_MIN_USERS = 5
STUFFING_MIN_FAILURES = 3

FAILURE_EVENTS = {"AUTH_FAILURE"}
SUCCESS_EVENTS = {"AUTH_SUCCESS"}

# ---- per-user scoring rules (event name -> points) ------------------------------------
SCORING_RULES = {
    "DB_BULK_DELETE": 30,
    "FILE_DELETE": 15,
    "DB_DELETE": 15,
    "AUTH_FAILURE": 5,
    "AUTH_LOCKOUT": 20,
    "PRIVILEGE_ESCALATION": 35,
    "PERMISSION_CHANGE": 10,
    "SECURITY_ALERT": 25,
    "MALWARE_DETECTED": 40,
    "INTRUSION_ATTEMPT": 40,
    "PORT_SCAN_DETECTED": 25,
    "SERVICE_CRASH": 15,
    "FILE_MODIFIED": 5,
}
OFF_HOURS_POINTS = 20
OFF_HOURS_START, OFF_HOURS_END = 23, 6          # 23:00 - 05:59
DETECTION_POINTS = {"BRUTE_FORCE": 40, "CREDENTIAL_STUFFING": 50}
MEDIUM_SCORE, HIGH_SCORE = 25, 50

LINE_RE = re.compile(
    r"^\[(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})[^\]]*\]"   # [timestamp]
    r"\s+(?:\[[A-Z]+\]\s+)?"                                          # optional [SEVERITY]
    r"(?P<event>[A-Z][A-Z0-9_]*)"                                     # EVENT_NAME
    r"(?P<rest>.*)$"
)
FIELD_RE = re.compile(r"\b(user|ip)=(\S+)")

Event = namedtuple("Event", "ts event user ip")


def parse_line(line):
    """One log line -> Event, or None if it is not a recognised event line."""
    m = LINE_RE.match(line.strip())
    if not m:
        return None
    fields = dict(FIELD_RE.findall(m.group("rest")))
    if "user" not in fields:
        return None
    try:
        ts = datetime.strptime(m.group("ts").replace("T", " "), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        # Shaped like a timestamp but impossible (e.g. month 13). The log is
        # untrusted input: one bad line must not stop detection, so skip it.
        return None
    return Event(ts, m.group("event"), fields["user"], fields.get("ip"))


def level_for(score):
    if score >= HIGH_SCORE:
        return "HIGH"
    if score >= MEDIUM_SCORE:
        return "MEDIUM"
    return "LOW"


# ---- sliding-window detection -------------------------------------------------------------

def _bursts(events, key, min_distinct):
    """Find bursts in time-sorted `events`: stretches where some window of
    DETECTION_WINDOW_SECONDS holds >= min_distinct different key(event) values.
    Overlapping windows are merged. Returns [(first_index, last_index)].
    Two pointers + a Counter, so this is O(n)."""
    bursts = []
    in_window = Counter()
    left = 0
    for right, ev in enumerate(events):
        in_window[key(right, ev)] += 1
        while (ev.ts - events[left].ts).total_seconds() > DETECTION_WINDOW_SECONDS:
            old = key(left, events[left])
            in_window[old] -= 1
            if in_window[old] == 0:
                del in_window[old]
            left += 1
        if len(in_window) >= min_distinct:
            if bursts and left <= bursts[-1][1]:
                bursts[-1][1] = right              # same attack continues
            else:
                bursts.append([left, right])
    return [tuple(b) for b in bursts]


def _iso(ts):
    return ts.strftime("%Y-%m-%dT%H:%M:%S")


def _alert(kind, source_ip, user, group, detail):
    return {
        "type": kind,
        "source_ip": source_ip,
        "user": user,
        "count": len(group),
        "window_start": _iso(group[0].ts),
        "window_end": _iso(group[-1].ts),
        "detail": detail,
    }


def detect_brute_force(events):
    """Many failures against one user (from any number of IPs)."""
    failures = defaultdict(list)
    for ev in events:
        if ev.event in FAILURE_EVENTS:
            failures[ev.user].append(ev)
    alerts = []
    for user, evs in failures.items():
        # key = the event's own index: every failure counts once
        for start, end in _bursts(evs, lambda i, e: i, BRUTE_FORCE_MIN_FAILURES):
            group = evs[start:end + 1]
            ips = sorted({e.ip for e in group if e.ip})
            source_ip = ips[0] if len(ips) == 1 else None
            alerts.append(_alert(
                "BRUTE_FORCE", source_ip, user, group,
                f"{len(group)} failed logins for '{user}' from {len(ips)} IP(s) "
                f"within {DETECTION_WINDOW_SECONDS // 60} min"))
    return alerts


def detect_password_spray(events):
    """Failures against many different users from one IP."""
    failures = defaultdict(list)
    for ev in events:
        if ev.event in FAILURE_EVENTS and ev.ip:
            failures[ev.ip].append(ev)
    alerts = []
    for ip, evs in failures.items():
        for start, end in _bursts(evs, lambda i, e: e.user, SPRAY_MIN_USERS):
            group = evs[start:end + 1]
            users = {e.user for e in group}
            alerts.append(_alert(
                "PASSWORD_SPRAY", ip, None, group,
                f"{len(group)} failed logins against {len(users)} users from {ip} "
                f"within {DETECTION_WINDOW_SECONDS // 60} min"))
    return alerts


def detect_credential_stuffing(events):
    """Failures from an IP followed by a success from the same IP within the window."""
    by_ip = defaultdict(list)
    for ev in events:
        if ev.ip and (ev.event in FAILURE_EVENTS or ev.event in SUCCESS_EVENTS):
            by_ip[ev.ip].append(ev)
    alerts = []
    for ip, evs in by_ip.items():
        recent_failures = []          # failures not yet "used" by an alert
        for ev in evs:
            recent_failures = [f for f in recent_failures
                               if (ev.ts - f.ts).total_seconds() <= DETECTION_WINDOW_SECONDS]
            if ev.event in FAILURE_EVENTS:
                recent_failures.append(ev)
            elif len(recent_failures) >= STUFFING_MIN_FAILURES:
                group = recent_failures + [ev]
                alert = _alert(
                    "CREDENTIAL_STUFFING", ip, ev.user, group,
                    f"{len(recent_failures)} failed logins from {ip}, then a successful "
                    f"login as '{ev.user}' - possible compromised account")
                alert["count"] = len(recent_failures)
                alerts.append(alert)
                recent_failures = []      # the next alert needs new failures
    return alerts


# ---- public API ---------------------------------------------------------------------------

def analyze_lines(lines):
    """Score users and detect attacks in an iterable of log lines.
    Returns the /api/user-scores body without "success"."""
    events = [e for e in (parse_line(l) for l in lines) if e is not None]
    events.sort(key=lambda e: e.ts)      # stable: keeps file order for equal times

    points = defaultdict(int)
    event_counts = defaultdict(Counter)
    off_hours = Counter()
    for ev in events:
        rule_points = SCORING_RULES.get(ev.event, 0)
        points[ev.user] += rule_points
        if rule_points:
            event_counts[ev.user][ev.event] += 1
        if ev.ts.hour >= OFF_HOURS_START or ev.ts.hour < OFF_HOURS_END:
            points[ev.user] += OFF_HOURS_POINTS
            off_hours[ev.user] += 1

    alerts = (detect_brute_force(events) + detect_password_spray(events)
              + detect_credential_stuffing(events))
    alerts.sort(key=lambda a: a["window_start"])
    detection_reasons = defaultdict(list)
    for a in alerts:
        if a["user"] and a["type"] in DETECTION_POINTS:
            points[a["user"]] += DETECTION_POINTS[a["type"]]
            detection_reasons[a["user"]].append(a["type"])

    scores = []
    for user in sorted({e.user for e in events}):
        reasons = [f"{n} {name}" for name, n in event_counts[user].most_common()]
        if off_hours[user]:
            reasons.append("off-hours")
        reasons.extend(dict.fromkeys(detection_reasons[user]))     # unique, in order
        scores.append({"user": user, "score": points[user],
                       "level": level_for(points[user]), "reasons": reasons})
    scores.sort(key=lambda s: (-s["score"], s["user"]))
    return {"scores": scores, "alerts": alerts}


def calculate_all_scores(log_file=None):
    """Analyse the vault's log file (config.LOG_FILE by default)."""
    path = log_file or config.LOG_FILE
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return analyze_lines(f)
    except FileNotFoundError:
        return {"scores": [], "alerts": []}
