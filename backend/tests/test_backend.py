"""
Sentinel Vault - backend unit tests (module level, no HTTP).

Covers: the window-hash contract (vault_hash), behaviour scoring, the audit
trail and API key storage. HTTP-level tests live in test_api_*.py.

All files are written under the per-test tmp folder set up in conftest.py;
nothing is ever written into the repository.
"""
import json
import os

import pytest

import api_auth
import audit_trail
import behavior_scoring
import config
from vault_hash import GENESIS_HASH, window_hash


# ==========================================================================
# 1. Window hash contract (vault_hash.window_hash, used by every verifier)
# ==========================================================================

class TestWindowHashContract:

    def test_deterministic(self):
        lines = ["line one\n", "line two\n"]
        assert window_hash(GENESIS_HASH, lines) == window_hash(GENESIS_HASH, lines)

    def test_different_content_different_hash(self):
        assert window_hash(GENESIS_HASH, ["alpha"]) != window_hash(GENESIS_HASH, ["beta"])

    def test_previous_hash_is_chained(self):
        assert window_hash(GENESIS_HASH, ["x"]) != window_hash("a" * 64, ["x"])

    def test_trailing_newline_ignored_but_inner_whitespace_kept(self):
        assert window_hash(GENESIS_HASH, ["hello\r\n"]) == window_hash(GENESIS_HASH, ["hello"])
        assert window_hash(GENESIS_HASH, ["hello  "]) != window_hash(GENESIS_HASH, ["hello"])

    def test_moving_text_between_lines_is_detected(self):
        # v1 hashed "ab"+"c" and "a"+"bc" identically; v2 must not.
        assert window_hash(GENESIS_HASH, ["ab", "c"]) != window_hash(GENESIS_HASH, ["a", "bc"])

    def test_tamper_in_chain_is_detected(self):
        windows = [["event A", "event B"], ["event C"], ["event D", "event E"]]
        chain, prev = [], GENESIS_HASH
        for lines in windows:
            prev = window_hash(prev, lines)
            chain.append(prev)
        tampered = [["event A", "event X"], ["event C"], ["event D", "event E"]]
        prev, statuses = GENESIS_HASH, []
        for lines, sealed in zip(tampered, chain):
            recomputed = window_hash(prev, lines)
            statuses.append("INTACT" if recomputed == sealed else "TAMPERED")
            prev = sealed            # verifiers chain on the sealed hash
        assert statuses == ["TAMPERED", "INTACT", "INTACT"]


# ==========================================================================
# 2. Behaviour scoring (rule part)
# ==========================================================================

SAMPLE_LOGS = """\
[2026-10-27 14:00:00] [INFO] FILE_MODIFIED user=alice ip=10.0.0.1
[2026-10-27 14:01:00] [INFO] PERMISSION_CHANGE user=alice ip=10.0.0.1
[2026-10-27 14:02:00] [INFO] PRIVILEGE_ESCALATION user=alice ip=10.0.0.1
[2026-10-27 14:03:00] [INFO] FILE_MODIFIED user=bob ip=10.0.0.2
[2026-10-27 14:04:00] [INFO] AUTH_FAILURE user=bob ip=10.0.0.2
[2026-10-27 02:00:00] FILE_MODIFIED user=charlie ip=10.0.0.3
not a log line
"""


class TestBehaviorScoring:

    @pytest.fixture(autouse=True)
    def sample_log(self):
        with open(config.LOG_FILE, "w", encoding="utf-8") as f:
            f.write(SAMPLE_LOGS)

    def _scores(self):
        return {s["user"]: s for s in behavior_scoring.calculate_all_scores()["scores"]}

    def test_scores_for_all_users(self):
        assert set(self._scores()) == {"alice", "bob", "charlie"}

    def test_alice_high(self):
        """FILE_MODIFIED 5 + PERMISSION_CHANGE 10 + PRIVILEGE_ESCALATION 35 = 50 -> HIGH."""
        alice = self._scores()["alice"]
        assert (alice["score"], alice["level"]) == (50, "HIGH")
        assert alice["reasons"][0] in ("1 FILE_MODIFIED", "1 PERMISSION_CHANGE", "1 PRIVILEGE_ESCALATION")

    def test_bob_low(self):
        bob = self._scores()["bob"]
        assert (bob["score"], bob["level"]) == (10, "LOW")

    def test_charlie_off_hours(self):
        charlie = self._scores()["charlie"]
        assert (charlie["score"], charlie["level"]) == (25, "MEDIUM")
        assert "off-hours" in charlie["reasons"]

    def test_sorted_highest_first(self):
        result = behavior_scoring.calculate_all_scores()["scores"]
        assert [s["user"] for s in result] == ["alice", "charlie", "bob"]

    def test_no_attacks_in_normal_traffic(self):
        assert behavior_scoring.calculate_all_scores()["alerts"] == []

    def test_empty_and_missing_log(self):
        open(config.LOG_FILE, "w").close()
        assert behavior_scoring.calculate_all_scores() == {"scores": [], "alerts": []}
        os.remove(config.LOG_FILE)
        assert behavior_scoring.calculate_all_scores() == {"scores": [], "alerts": []}


# ==========================================================================
# 3. Audit trail
# ==========================================================================

class TestAuditTrail:

    def test_creates_file_in_data_dir(self, data_dir):
        audit_trail.log_action("tester", "TEST_ACTION")
        assert os.path.exists(os.path.join(str(data_dir), "audit_log.jsonl"))

    def test_entry_fields(self):
        audit_trail.log_action("alice", "LOGIN", details={"ip": "1.2.3.4"}, role="admin",
                               source_ip="192.168.1.1")
        e = audit_trail.read_audit()[0]
        assert (e["actor"], e["role"], e["action"]) == ("alice", "admin", "LOGIN")
        assert e["details"] == {"ip": "1.2.3.4"}
        assert e["source_ip"] == "192.168.1.1"
        assert e["timestamp"].endswith("Z")

    def test_defaults(self):
        audit_trail.log_action("system", "STARTUP")
        e = audit_trail.read_audit()[0]
        assert e["details"] == {} and e["source_ip"] is None and e["role"] is None

    def test_newest_first_and_limit(self):
        for i in range(10):
            audit_trail.log_action("sys", f"EVENT_{i}")
        entries = audit_trail.read_audit(limit=3)
        assert [e["action"] for e in entries] == ["EVENT_9", "EVENT_8", "EVENT_7"]
        assert audit_trail.count_entries() == 10

    def test_empty(self):
        assert audit_trail.read_audit() == []
        assert audit_trail.count_entries() == 0

    def test_append_only(self):
        audit_trail.log_action("x", "FIRST")
        first = open(config.AUDIT_FILE, encoding="utf-8").read()
        audit_trail.log_action("x", "SECOND")
        assert open(config.AUDIT_FILE, encoding="utf-8").read().startswith(first)


# ==========================================================================
# 4. API key storage (no keys in source code)
# ==========================================================================

class TestApiKeys:

    def test_no_keys_by_default(self):
        assert api_auth.load_principals() == []
        assert api_auth.authenticate("sk_demo_sec_999") is None     # old hardcoded key is gone

    def test_add_and_authenticate(self):
        key = api_auth.add_principal("alice", "admin")
        assert api_auth.authenticate(key) == {"name": "alice", "role": "admin"}
        assert api_auth.authenticate(key + "x") is None
        assert api_auth.authenticate("") is None

    def test_file_holds_only_hashes(self):
        key = api_auth.add_principal("bob", "operator")
        data = json.loads(open(config.API_KEYS_FILE, encoding="utf-8").read())
        assert data == {"principals": [{"name": "bob", "role": "operator",
                                        "key_sha256": api_auth.hash_key(key)}]}

    def test_role_order(self):
        assert api_auth.has_role({"role": "admin"}, "operator")
        assert api_auth.has_role({"role": "operator"}, "operator")
        assert not api_auth.has_role({"role": "viewer"}, "operator")

    def test_invalid_role_rejected(self):
        with pytest.raises(ValueError):
            api_auth.add_principal("eve", "ADMIN")

    def test_source_has_no_hardcoded_keys(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for name in ("api_auth.py", "dashboard_app.py"):
            text = open(os.path.join(here, name), encoding="utf-8").read()
            assert "sk_demo_sec_999" not in text and "sk_operator_111" not in text
