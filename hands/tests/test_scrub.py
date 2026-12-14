"""scrub: one line safe to keep and publish, addresses included."""

from __future__ import annotations

import unittest

from teeny_hands.scrub import scrub


class ScrubTest(unittest.TestCase):
    def test_an_email_address_is_taken_out(self):
        self.assertEqual(scrub("mail me at jane.doe@example.com please"),
                         "mail me at [address] please")

    def test_an_ipv6_address_is_taken_out(self):
        self.assertEqual(scrub("my server is 2001:db8:85a3::8a2e:370:7334 ok"),
                         "my server is [host] ok")
        self.assertEqual(scrub("loopback ::1 here"), "loopback [host] here")

    def test_an_ipv6_address_ending_in_a_dotted_quad_goes_whole(self):
        # Left to the plain IPv6 pattern, "::ffff:192" went and ".0.2.1"
        # stayed: part of the address leaked.
        self.assertEqual(scrub("host ::ffff:192.0.2.1 here"), "host [host] here")
        self.assertEqual(scrub("host 2001:db8::192.0.2.1 here"), "host [host] here")
        self.assertEqual(scrub("host 2001:db8:0:0:0:0:192.0.2.1 down"), "host [host] down")
        self.assertEqual(scrub("[::ffff:10.0.0.1]:80"), "[[host]]:80")
        self.assertEqual(scrub("plain 192.0.2.1:8080 stays one host"), "plain [host] stays one host")

    def test_a_hungarian_postal_code_is_taken_out(self):
        self.assertEqual(scrub("addr HU-1051 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr H-1011 Budapest ok"), "addr [address] Budapest ok")
        self.assertEqual(scrub("addr h-1011 ok"), "addr h-1011 ok")
        self.assertEqual(scrub("code XH-1011 ok"), "code XH-1011 ok")
        self.assertEqual(scrub("addr HU\u20131051 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr HU\u20101051 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr HU\u22121051 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr HU\uff0d1051 ok"), "addr [address] ok")
        self.assertEqual(scrub("code \u00e9HU-1051 ok"), "code \u00e9HU-1051 ok")
        self.assertEqual(scrub("code HU-1051\u0662 ok"), "code HU-1051\u0662 ok")
        self.assertEqual(scrub("code _HU-1051_ ok"), "code _[address]_ ok")
        self.assertEqual(scrub("A" * 16 + "_HU-1051_" + "B" * 16), "[redacted]")
        self.assertEqual(scrub("addr HU-4024 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr hu-1051 ok"), "addr hu-1051 ok")
        self.assertEqual(scrub("code 1051 ok"), "code 1051 ok")
        self.assertEqual(scrub("code HU-105 ok"), "code HU-105 ok")
        self.assertEqual(scrub("code HU-10510 ok"), "code HU-10510 ok")
        self.assertEqual(scrub("code HU1051 ok"), "code HU1051 ok")
        self.assertEqual(scrub("code XHU-1051 ok"), "code XHU-1051 ok")

    def test_a_host_glued_to_a_key_like_suffix_goes_whole(self):
        # The key pass must not eat a host's last octet/group together
        # with the suffix and leave the rest of the address standing.
        suffix = "-" + "A" * 32
        self.assertEqual(scrub("host 192.0.2.1" + suffix + " here"),
                         "host [host][redacted] here")
        self.assertEqual(scrub("host 2001:db8:0:0:0:0:2:1" + suffix + " here"),
                         "host [host][redacted] here")
        self.assertEqual(scrub("host ::ffff:192.0.2.1" + suffix + " here"),
                         "host [host][redacted] here")
    def test_clock_times_and_scope_separators_survive(self):
        self.assertEqual(scrub("meet at 12:34:56 today"),
                         "meet at 12:34:56 today")
        self.assertEqual(scrub("use std::vector v"), "use std::vector v")


if __name__ == "__main__":
    unittest.main()
