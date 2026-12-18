"""Probe boundary tests, without network or Telegram side effects."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).with_name('uptime-check.sh')


class UptimeCheckTest(unittest.TestCase):
    def run_probe(self, mode='ok', *args, dry=True):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            commands = {
                'curl': '''#!/bin/bash
if [[ "$MODE" == curl-* ]]; then exit "${MODE#curl-}"; fi
if [[ "$*" == *'%{certs}'* ]]; then echo certificate; exit 0; fi
if [[ "$MODE" == down ]]; then exit 6; fi
while (($#)); do
  if [[ "$1" == --dump-header ]]; then
    if [[ "$MODE" == wrong-route ]]; then
      printf 'X-Anvost-Reference-Route: node\\r\\n' > "$2"
    else
      printf 'x-anvost-reference-route: go\\r\\n' > "$2"
    fi
  fi
  shift
done
if [[ "$MODE" == http-error ]]; then printf 503; else printf 200; fi
''',
                'openssl': '#!/bin/bash\n[[ "$MODE" != expiring ]]\n',
                'sleep': '#!/bin/bash\necho "sleep $*"\n',
                'date': '#!/bin/bash\necho 10000\n',
            }
            for name, body in commands.items():
                path = directory / name
                path.write_text(body)
                path.chmod(0o755)
            env = {**os.environ, 'PATH': f'{root}:{os.environ["PATH"]}', 'MODE': mode}
            env.pop('TELEGRAM_BOT_TOKEN', None)
            env.pop('TELEGRAM_CHAT_ID', None)
            return subprocess.run(['bash', str(SCRIPT), *(['--dry-run'] if dry else []), *args],
                                  env=env, text=True, capture_output=True)

    def test_outage_retries_and_alerts(self):
        result = self.run_probe('down')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout.count('sleep 30'), 1)
        self.assertIn('🔴 Внешняя доступность', result.stdout)

    def test_transport_failures_are_distinct_from_invalid_certificate(self):
        for code, reason in [(6, "DNS"), (7, "TCP"), (28, "таймаут"),
                             (35, "TLS handshake"), (60, "проверка сертификата")]:
            with self.subTest(code=code):
                result = self.run_probe(f'curl-{code}')
                self.assertEqual(result.returncode, 1)
                alert = result.stdout.partition("Telegram message:")[2]
                self.assertIn("GitHub", alert)
                self.assertIn(f"{reason} (curl {code})", alert)
                if code != 60:
                    self.assertNotIn("сертификат", alert)

    def test_failure_transition_and_hourly_reminder(self):
        for previous, timestamp, sends in [
            ('ok', '9999', True), ('unknown', '9999', True),
            ('failed', '6401', False), ('failed', '6400', True),
            ('failed', '9999', False), ('failed', '10001', False),
        ]:
            with self.subTest(previous=previous, timestamp=timestamp):
                result = self.run_probe('down', '--previous-state', previous,
                                        '--last-alert-at', timestamp)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual('Telegram message' in result.stdout, sends)

    def test_go_route_header_required(self):
        result = self.run_probe('wrong-route')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('отсутствует X-Anvost-Reference-Route: go', result.stdout)

    def test_http_200_required(self):
        result = self.run_probe('http-error')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('HTTP 503, ожидался 200', result.stdout)

    def test_tls_more_than_seven_days_required(self):
        result = self.run_probe('expiring')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('сертификат истекает через 7 дней', result.stdout)

    def test_recovery_only_after_failure(self):
        result = self.run_probe('ok', '--previous-state', 'failed')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('✅ Внешняя доступность: восстановлено', result.stdout)
        result = self.run_probe('ok', '--previous-state', 'ok')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('Telegram message', result.stdout)

    def test_missing_secrets_fail_before_probe(self):
        result = self.run_probe(dry=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Missing repo secret TELEGRAM_BOT_TOKEN', result.stderr)
        self.assertNotIn('OK HTTPS', result.stdout)


if __name__ == '__main__':
    unittest.main()
