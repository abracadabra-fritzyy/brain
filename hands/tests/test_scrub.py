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


    def test_a_sammarinese_postal_code_is_taken_out(self):
        self.assertEqual(scrub("addr SM-47890 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr SM\u201347890 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr SM\u201047890 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr SM\u221247890 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr SM\uff0d47890 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr SM\u201547890 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr SM\ufe5847890 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr SM\ufe6347890 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr SM\u00ad47890 ok"), "addr [address] ok")
        self.assertEqual(scrub("code \u00e9SM-47890 ok"), "code \u00e9SM-47890 ok")
        self.assertEqual(scrub("code SM-47890\u0662 ok"), "code SM-47890\u0662 ok")
        self.assertEqual(scrub("code _SM-47890_ ok"), "code _[address]_ ok")
        self.assertEqual(scrub("A" * 16 + "_SM-47890_" + "B" * 16), "[redacted]")
        self.assertEqual(scrub("addr SM-47891 ok"), "addr [address] ok")
        self.assertEqual(scrub("addr sm-47890 ok"), "addr sm-47890 ok")
        self.assertEqual(scrub("code 47890 ok"), "code 47890 ok")
        self.assertEqual(scrub("code SM-4789 ok"), "code SM-4789 ok")
        self.assertEqual(scrub("code SM-478900 ok"), "code SM-478900 ok")
        self.assertEqual(scrub("code SM47890 ok"), "code SM47890 ok")
        self.assertEqual(scrub("code XSM-47890 ok"), "code XSM-47890 ok")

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
