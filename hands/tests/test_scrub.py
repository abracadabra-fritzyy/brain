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

    def test_a_danish_postal_code_is_taken_out(self):
        self.assertEqual(scrub("addr DK-1050 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr DK\u20131050 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr DK\u20101050 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr DK\u22121050 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr DK\uff0d1050 ok"), "addr [address] ok")
        self.assertEqual(scrub("code \u00e9DK-1050 ok"), "code \u00e9DK-1050 ok")
        self.assertEqual(scrub("code DK-1050\u0662 ok"), "code DK-1050\u0662 ok")
        self.assertEqual(scrub("code _DK-1050_ ok"), "code _[address]_ ok")
        self.assertEqual(scrub("A" * 16 + "_DK-1050_" + "B" * 16), "[redacted]")
        self.assertEqual(scrub("addr DK-8000 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr dk-1050 ok"), "addr dk-1050 ok")
        self.assertEqual(scrub("code 1050 ok"), "code 1050 ok")
        self.assertEqual(scrub("code DK-105 ok"), "code DK-105 ok")
        self.assertEqual(scrub("code DK-10500 ok"), "code DK-10500 ok")
        self.assertEqual(scrub("code DK1050 ok"), "code DK1050 ok")
        self.assertEqual(scrub("code XDK-1050 ok"), "code XDK-1050 ok")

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
