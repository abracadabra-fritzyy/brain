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

    def test_palestinian_postal_is_taken_out(self):
        self.assertEqual(scrub('addr P1262315 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr P126 2315 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr P6100154 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr P8500200 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code éP1262315 ok'), 'code éP1262315 ok')
        self.assertEqual(scrub('code P1262315٢ ok'), 'code P1262315٢ ok')
        self.assertEqual(scrub('code _P1262315_ ok'), 'code _[address]_ ok')
        self.assertEqual(scrub('code p1262315 ok'), 'code p1262315 ok')
        self.assertEqual(scrub('code 1262315 ok'), 'code 1262315 ok')
        self.assertEqual(scrub('code P126231 ok'), 'code P126231 ok')
        self.assertEqual(scrub('code P12623155 ok'), 'code P12623155 ok')
        self.assertEqual(scrub('code XP1262315 ok'), 'code XP1262315 ok')
        self.assertEqual(scrub('code P1262315A ok'), 'code P1262315A ok')
        self.assertEqual(scrub('code P126 ok'), 'code P126 ok')
        self.assertEqual(scrub('code P126-2315 ok'), 'code P126-2315 ok')
        self.assertEqual(scrub('code P0123456 ok'), 'code P0123456 ok')
        self.assertEqual(scrub('code P012 3456 ok'), 'code P012 3456 ok')
        self.assertEqual(scrub('A' * 16 + '_' + 'P1262315' + '_' + 'B' * 16), '[redacted]')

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
