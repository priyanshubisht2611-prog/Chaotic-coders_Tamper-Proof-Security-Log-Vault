"""Behaviour scoring and sliding-window attack detection."""
from datetime import datetime, timedelta

import behavior_scoring as bs
import config
from conftest import auth

T0 = datetime(2026, 12, 22, 10, 0, 0)


def line(seconds, event, user, ip, severity=True):
    ts = (T0 + timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S")
    sev = "[WARN] " if severity else ""
    return f"[{ts}] {sev}{event} user={user} ip={ip}"


def types(result):
    return [a["type"] for a in result["alerts"]]


def test_parses_both_log_formats_and_iso_timestamps():
    a = bs.parse_line("[2026-12-22 10:00:00] [WARN] AUTH_FAILURE user=alice ip=1.2.3.4")
    b = bs.parse_line("[2026-12-22 10:00:00] AUTH_FAILURE user=alice ip=1.2.3.4\n")
    c = bs.parse_line("[2026-12-22T10:00:00Z] AUTH_FAILURE user=alice ip=1.2.3.4 [TAMPERED_BY_DEMO]")
    assert a == b == c
    assert a.event == "AUTH_FAILURE" and a.user == "alice" and a.ip == "1.2.3.4"
    assert bs.parse_line("garbage") is None
    assert bs.parse_line("") is None


def test_brute_force_burst_is_one_alert():
    lines = [line(i * 10, "AUTH_FAILURE", "admin", "203.0.113.7") for i in range(12)]
    result = bs.analyze_lines(lines)
    assert types(result) == ["BRUTE_FORCE"]
    alert = result["alerts"][0]
    assert alert["user"] == "admin" and alert["source_ip"] == "203.0.113.7"
    assert alert["count"] == 12
    assert alert["window_start"] == "2026-12-22T10:00:00"
    admin = next(s for s in result["scores"] if s["user"] == "admin")
    assert "BRUTE_FORCE" in admin["reasons"] and admin["level"] == "HIGH"


def test_scattered_failures_are_not_brute_force():
    # 5 failures, but 2 minutes apart: never 5 inside one 5-minute window
    lines = [line(i * 120, "AUTH_FAILURE", "admin", "203.0.113.7") for i in range(5)]
    assert types(bs.analyze_lines(lines)) == []


def test_brute_force_threshold_is_exact():
    four = [line(i, "AUTH_FAILURE", "bob", "10.0.0.1") for i in range(bs.BRUTE_FORCE_MIN_FAILURES - 1)]
    assert types(bs.analyze_lines(four)) == []
    five = four + [line(10, "AUTH_FAILURE", "bob", "10.0.0.2")]
    alert = bs.analyze_lines(five)["alerts"][0]
    assert alert["type"] == "BRUTE_FORCE" and alert["source_ip"] is None    # 2 different IPs


def test_two_separate_bursts_are_two_alerts():
    first = [line(i, "AUTH_FAILURE", "bob", "10.0.0.1") for i in range(5)]
    second = [line(3600 + i, "AUTH_FAILURE", "bob", "10.0.0.1") for i in range(5)]
    assert types(bs.analyze_lines(first + second)) == ["BRUTE_FORCE", "BRUTE_FORCE"]


def test_password_spray():
    users = ["alice", "bob", "carol", "dave", "eve", "frank"]
    lines = [line(i * 20, "AUTH_FAILURE", u, "6.6.6.6") for i, u in enumerate(users)]
    result = bs.analyze_lines(lines)
    assert types(result) == ["PASSWORD_SPRAY"]
    alert = result["alerts"][0]
    assert alert["source_ip"] == "6.6.6.6" and alert["user"] is None and alert["count"] == 6
    assert "6 users" in alert["detail"]


def test_spray_from_different_ips_is_not_spray():
    users = ["alice", "bob", "carol", "dave", "eve"]
    lines = [line(i, "AUTH_FAILURE", u, f"10.0.0.{i}") for i, u in enumerate(users)]
    assert types(bs.analyze_lines(lines)) == []


def test_credential_stuffing():
    lines = [line(i * 5, "AUTH_FAILURE", u, "9.9.9.9") for i, u in enumerate(["a", "b", "c"])]
    lines.append(line(30, "AUTH_SUCCESS", "carol", "9.9.9.9"))
    result = bs.analyze_lines(lines)
    assert types(result) == ["CREDENTIAL_STUFFING"]
    alert = result["alerts"][0]
    assert alert["user"] == "carol" and alert["count"] == 3
    assert alert["window_end"] == "2026-12-22T10:00:30"
    carol = next(s for s in result["scores"] if s["user"] == "carol")
    assert carol["level"] == "HIGH" and "CREDENTIAL_STUFFING" in carol["reasons"]


def test_success_long_after_failures_is_not_stuffing():
    lines = [line(i, "AUTH_FAILURE", "a", "9.9.9.9") for i in range(3)]
    lines.append(line(301 + 3, "AUTH_SUCCESS", "a", "9.9.9.9"))
    assert types(bs.analyze_lines(lines)) == []


def test_success_from_other_ip_is_not_stuffing():
    lines = [line(i, "AUTH_FAILURE", "a", "9.9.9.9") for i in range(3)]
    lines.append(line(10, "AUTH_SUCCESS", "a", "1.1.1.1"))
    assert types(bs.analyze_lines(lines)) == []


def test_rule_scores_reasons_and_levels():
    lines = [line(0, "AUTH_FAILURE", "alice", "1.1.1.1"),
             line(1, "AUTH_FAILURE", "alice", "1.1.1.1"),
             line(2, "DB_BULK_DELETE", "alice", "1.1.1.1"),
             line(3, "FILE_ACCESS", "bob", "1.1.1.2", severity=False)]
    result = bs.analyze_lines(lines)
    alice, bob = result["scores"]
    assert alice == {"user": "alice", "score": 40, "level": "MEDIUM",
                     "reasons": ["2 AUTH_FAILURE", "1 DB_BULK_DELETE"]}
    assert bob == {"user": "bob", "score": 0, "level": "LOW", "reasons": []}


def test_off_hours_bonus():
    night = "[2026-12-22 02:00:00] FILE_MODIFIED user=nina ip=1.1.1.1"
    score = bs.analyze_lines([night])["scores"][0]
    assert score["score"] == 5 + bs.OFF_HOURS_POINTS and "off-hours" in score["reasons"]


def test_level_thresholds():
    assert bs.level_for(0) == "LOW" and bs.level_for(24) == "LOW"
    assert bs.level_for(25) == "MEDIUM" and bs.level_for(49) == "MEDIUM"
    assert bs.level_for(50) == "HIGH"


def test_missing_log_file_gives_empty_result():
    assert bs.calculate_all_scores() == {"scores": [], "alerts": []}


def test_api_user_scores_reads_config_log_file(client, keys):
    with open(config.LOG_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(line(i, "AUTH_FAILURE", "admin", "203.0.113.7") for i in range(6)) + "\n")
    body = client.get("/api/user-scores", headers=auth(keys["viewer"])).get_json()
    assert body["success"] is True
    assert body["scores"][0]["user"] == "admin"
    assert [a["type"] for a in body["alerts"]] == ["BRUTE_FORCE"]


def test_impossible_date_is_skipped_not_a_crash():
    """An injected line with month 13 must not disable detection for the rest."""
    bad = "[2026-13-45 10:00:00] AUTH_FAILURE user=admin ip=203.0.113.7"
    assert bs.parse_line(bad) is None
    lines = [bad] + [line(i * 10, "AUTH_FAILURE", "admin", "203.0.113.7") for i in range(6)]
    assert types(bs.analyze_lines(lines)) == ["BRUTE_FORCE"]


def test_api_survives_a_malformed_date_in_the_log(client, keys):
    lines = ["[2026-13-45 10:00:00] AUTH_FAILURE user=a ip=1.1.1.1",
             line(0, "AUTH_FAILURE", "bob", "1.1.1.1")]
    with open(config.LOG_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    resp = client.get("/api/user-scores", headers=auth(keys["viewer"]))
    assert resp.status_code == 200
    assert [s["user"] for s in resp.get_json()["scores"]] == ["bob"]
    resp = client.post("/api/risk-alerts", headers=auth(keys["operator"]))
    assert resp.status_code == 200
