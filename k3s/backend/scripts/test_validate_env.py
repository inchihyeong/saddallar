"""Offline validation tests; no env files, kubectl calls or real credentials."""

import base64
import unittest

from validate_env import validate


KEY_V1 = base64.b64encode(b"1" * 32)
KEY_V2 = base64.b64encode(b"2" * 32)

CONFIG = (
    b"SPRING_PROFILES_ACTIVE=prod\n"
    b"SECURE=true\n"
    b"SPRING_DATASOURCE_URL=jdbc:postgresql://db/test\n"
    b"KAFKA_BOOTSTRAP_SERVERS=kafka-1:9092,kafka-2:9092\n"
    b"SPRING_DATA_REDIS_HOST=redis\n"
    b"SPRING_DATA_REDIS_PORT=6379\n"
    b"SPRING_DATA_REDIS_USERNAME=default\n"
    b"APP_CORS_ALLOWED_ORIGINS=https://app.example.invalid,https://admin.example.invalid\n"
    b"GOOGLE_CLIENT_ID=test-client\n"
    b"GOOGLE_REDIRECT_URI=https://example.invalid/callback\n"
    b"KIS_URL=https://kis.example.invalid\n"
    b"APPKEY_ENC_CURRENT_KEY_ID=v1\n"
    b"AI_OUTBOX_RELAY_ENABLED=true\n"
    b"AI_CHAT_EVENTS_CONSUMER_ENABLED=true\n"
    b"AI_NOTIFICATIONS_ENABLED=true\n"
    b"AI_JOB_WATCHDOG_ENABLED=true\n"
)
SECRET = (
    b"JWT_SECRET=" + b"x" * 32 + b"\n"
    b"GOOGLE_CLIENT_SECRET=test-only\n"
    b"APPKEY_ENC_KEY_V1=" + KEY_V1 + b"\n"
)


class ValidationTests(unittest.TestCase):
    def test_valid_prod_contract_and_key_rotation(self):
        validate(CONFIG, SECRET)
        validate(CONFIG, SECRET + b"APPKEY_ENC_KEY_V2=" + KEY_V2 + b"\n")
        validate(
            CONFIG.replace(b"APPKEY_ENC_CURRENT_KEY_ID=v1", b"APPKEY_ENC_CURRENT_KEY_ID=v2"),
            SECRET + b"APPKEY_ENC_KEY_V2=" + KEY_V2 + b"\n",
        )
        validate(CONFIG, SECRET.replace(b"x" * 32, ("가" * 11).encode()))
        # Optional tuning knob: allowed when present, not required when absent.
        validate(CONFIG + b"AI_OUTBOX_RELAY_BATCH_SIZE=10\n", SECRET)
        validate(CONFIG + b"AI_OUTBOX_RELAY_POLL_DELAY_MS=100\n", SECRET)
        validate(
            CONFIG
            + b"ORDER_NOTIFICATION_WRITE_ENABLED=true\n"
            + b"ORDER_NOTIFICATION_PUBLISHER_ENABLED=false\n",
            SECRET,
        )
        with self.assertRaises(ValueError):
            validate(CONFIG, SECRET.replace(b"x" * 32, ("가" * 10).encode()))

    def test_invalid_inputs_without_value_leaks(self):
        cases = {
            "empty": (CONFIG, SECRET.replace(b"test-only", b"")),
            "spaces": (CONFIG, SECRET.replace(b"test-only", b"   ")),
            "placeholder": (CONFIG, SECRET.replace(b"test-only", b"<GOOGLE_CLIENT_SECRET>")),
            "config-placeholder": (CONFIG.replace(b"https://kis.example.invalid", b"<KIS_URL>"), SECRET),
            "quoted-placeholder": (CONFIG, SECRET.replace(b"test-only", b'"<GOOGLE_CLIENT_SECRET>"')),
            "quoted-value": (CONFIG, SECRET.replace(b"test-only", b'"test-only"')),
            "crlf": (CONFIG.replace(b"\n", b"\r\n"), SECRET),
            "bom": (b"\xef\xbb\xbf" + CONFIG, SECRET),
            "invalid-utf8": (CONFIG, SECRET + b"\xff"),
            "short-jwt": (CONFIG, SECRET.replace(b"x" * 32, b"x" * 31)),
            "duplicate": (CONFIG, SECRET + b"JWT_SECRET=do-not-disclose\n"),
            "secret-in-config": (CONFIG + b"JWT_SECRET=do-not-disclose\n", SECRET),
            "config-in-secret": (CONFIG, SECRET + b"SECURE=true\n"),
            "unknown": (CONFIG, SECRET + b"do-not-disclose=value\n"),
            "missing-secret": (CONFIG, SECRET.replace(b"GOOGLE_CLIENT_SECRET=test-only\n", b"")),
            "missing-config": (CONFIG.replace(b"KIS_URL=https://kis.example.invalid\n", b""), SECRET),
            "shell-expression": (CONFIG, SECRET.replace(b"test-only", b"$(do-not-disclose)")),
            "non-prod-profile": (CONFIG.replace(b"SPRING_PROFILES_ACTIVE=prod", b"SPRING_PROFILES_ACTIVE=staging"), SECRET),
            "invalid-boolean": (CONFIG.replace(b"SECURE=true", b"SECURE=yes"), SECRET),
            "invalid-jdbc": (CONFIG.replace(b"jdbc:postgresql://", b"mysql://"), SECRET),
            "invalid-redis-port": (CONFIG.replace(b"SPRING_DATA_REDIS_PORT=6379", b"SPRING_DATA_REDIS_PORT=70000"), SECRET),
            "zero-outbox-batch": (CONFIG + b"AI_OUTBOX_RELAY_BATCH_SIZE=0\n", SECRET),
            "non-integer-outbox-batch": (CONFIG + b"AI_OUTBOX_RELAY_BATCH_SIZE=ten\n", SECRET),
            "zero-outbox-poll-delay": (CONFIG + b"AI_OUTBOX_RELAY_POLL_DELAY_MS=0\n", SECRET),
            "duration-outbox-poll-delay": (CONFIG + b"AI_OUTBOX_RELAY_POLL_DELAY_MS=100ms\n", SECRET),
            "invalid-order-notification-switch": (CONFIG + b"ORDER_NOTIFICATION_WRITE_ENABLED=yes\n", SECRET),
            "missing-current-encryption-key": (
                CONFIG.replace(b"APPKEY_ENC_CURRENT_KEY_ID=v1", b"APPKEY_ENC_CURRENT_KEY_ID=v2"),
                SECRET,
            ),
            "invalid-encryption-key": (CONFIG, SECRET.replace(KEY_V1, b"not-base64")),
            "redis-password-in-backend-secret": (
                CONFIG,
                SECRET + b"SPRING_DATA_REDIS_PASSWORD=redis-test-only\n",
            ),
        }
        for name, (config, secret) in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(ValueError) as caught:
                    validate(config, secret)
                self.assertNotIn("do-not-disclose", str(caught.exception))
                self.assertNotIn("test-only", str(caught.exception))
                self.assertNotIn("redis-test-only", str(caught.exception))
                self.assertNotIn("x" * 31, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
