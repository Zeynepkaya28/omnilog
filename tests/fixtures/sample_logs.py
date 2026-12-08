"""Testlerde kullanılan örnek log kayıtları."""

JSON_OK = '{"timestamp":"2026-01-01T10:00:00Z","level":"ERROR","message":"db down","service":"payment-api"}'
CSV_OK = "2026-01-01T10:00:00Z,WARN,billing,invoice late"
SYSLOG_5424 = "<165>1 2026-01-01T10:00:00Z router1 bgpd - - - neighbor down"
SYSLOG_3164 = "<34>Oct 11 22:14:15 mymachine su: 'su root' failed for lonvick on /dev/pts/8"
STACK_TRACE = (
    "Traceback (most recent call last):\n"
    '  File "pay.py", line 3, in charge\n'
    "    gateway.charge(card='4111111111111111', password='hunter2')\n"
    "RuntimeError: declined"
)
