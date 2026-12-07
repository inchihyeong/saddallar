"""Offline Redis secret validator tests; no real runtime files are read."""

import unittest

from validate_secret_env import validate


VALID = b"password=0123456789abcdef\n"


class RedisSecretValidationTests(unittest.TestCase):
    def test_valid_password(self):
        validate(VALID)
        validate(b"password=" + b"x" * 32 + b"\n")

    def test_invalid_input_is_rejected_without_value_leaks(self):
        cases = {
            "missing": b"",
            "unknown": b"password=0123456789abcdef\nother=do-not-disclose\n",
            "duplicate": b"password=0123456789abcdef\npassword=do-not-disclose\n",
            "empty": b"password=\n",
            "placeholder": b"password=<REDIS_PASSWORD>\n",
            "quoted": b'password="do-not-disclose"\n',
            "shell": b"password=$(do-not-disclose)\n",
            "whitespace": b"password=contains space\n",
            "crlf": b"password=0123456789abcdef\r\n",
            "bom": b"\xef\xbb\xbfpassword=0123456789abcdef\n",
            "invalid-utf8": b"password=0123456789abcdef\xff\n",
            "short": b"password=0123456789abcde\n",
        }
        for name, raw in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(ValueError) as caught:
                    validate(raw)
                self.assertNotIn("do-not-disclose", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
