"""
Generates realistic-looking security events into logs.txt for demos.

Each line is appended in one locked write (state_io.append_line), so the
sealer (hash_windows.py) and the verifier never see half a line and two
writers can never interleave inside a line.

Run:  python backend/log_generator.py             (forever, 1-3 s apart)
      python backend/log_generator.py --count 20  (20 lines, then exit)
"""
import argparse
import random
import time
from datetime import datetime

from faker import Faker

import config
import state_io

fake = Faker()

LOG_FILE = config.LOG_FILE

EVENT_TYPES = [
    "AUTH_SUCCESS",
    "AUTH_FAILURE",
    "AUTH_MFA_VERIFY",
    "AUTH_LOCKOUT",
    "FILE_ACCESS",
    "FILE_MODIFIED",
    "FILE_DELETE",
    "FILE_DOWNLOAD",
    "PERMISSION_CHANGE",
    "PRIVILEGE_ESCALATION",
    "NETWORK_ALLOWED",
    "NETWORK_BLOCKED",
    "PORT_SCAN_DETECTED",
    "DB_QUERY",
    "DB_DELETE",
    "DB_BULK_DELETE",
    "SYSTEM_STARTUP",
    "SYSTEM_SHUTDOWN",
    "SERVICE_CRASH",
    "SECURITY_ALERT",
    "MALWARE_DETECTED",
    "INTRUSION_ATTEMPT",
]

SEVERITY = {
    "AUTH_SUCCESS": "INFO",
    "AUTH_FAILURE": "WARN",
    "AUTH_MFA_VERIFY": "INFO",
    "AUTH_LOCKOUT": "HIGH",
    "FILE_ACCESS": "INFO",
    "FILE_MODIFIED": "WARN",
    "FILE_DELETE": "WARN",
    "FILE_DOWNLOAD": "INFO",
    "PERMISSION_CHANGE": "WARN",
    "PRIVILEGE_ESCALATION": "HIGH",
    "NETWORK_ALLOWED": "INFO",
    "NETWORK_BLOCKED": "WARN",
    "PORT_SCAN_DETECTED": "HIGH",
    "DB_QUERY": "INFO",
    "DB_DELETE": "WARN",
    "DB_BULK_DELETE": "HIGH",
    "SYSTEM_STARTUP": "INFO",
    "SYSTEM_SHUTDOWN": "INFO",
    "SERVICE_CRASH": "HIGH",
    "SECURITY_ALERT": "HIGH",
    "MALWARE_DETECTED": "CRITICAL",
    "INTRUSION_ATTEMPT": "CRITICAL",
}


def generate_log_line():
    event = random.choice(EVENT_TYPES)
    ip = fake.ipv4()
    user = fake.user_name()
    severity = SEVERITY.get(event, "INFO")
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] [{severity}] {event} user={user} ip={ip}"
    return line


def write_lines(count, min_delay=1.0, max_delay=3.0):
    """Append `count` log lines (None = forever), pausing between them."""
    written = 0
    while count is None or written < count:
        line = generate_log_line()
        state_io.append_line(LOG_FILE, line)
        print(line)
        written += 1
        if count is None or written < count:
            time.sleep(random.uniform(min_delay, max_delay))
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(description="Write demo security events to logs.txt.")
    parser.add_argument("--count", type=int, default=None, help="number of lines (default: forever)")
    parser.add_argument("--delay", type=float, nargs=2, default=(1.0, 3.0), metavar=("MIN", "MAX"),
                        help="seconds between lines (default: 1 3)")
    args = parser.parse_args(argv)
    config.ensure_data_dir()
    print(f"Log generator started (22 event types), writing to {LOG_FILE}. Press Ctrl+C to stop.")
    try:
        write_lines(args.count, *args.delay)
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
