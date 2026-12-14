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

    def test_a_costa_rican_postal_postal_code_is_taken_out(self):
        self.assertEqual(scrub('addr CR-10101 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr CR-20101 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr CR–10101 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr CR\u201510101 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr CR\ufe5810101 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr CR\ufe6310101 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr CR\u00ad10101 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code _CR-10101_ ok'), 'code _[address]_ ok')
        self.assertEqual(scrub('code éCR-10101 ok'), 'code éCR-10101 ok')
        self.assertEqual(scrub('code CR-10101٢ ok'), 'code CR-10101٢ ok')
        self.assertEqual(scrub('code cr-10101 ok'), 'code cr-10101 ok')
        self.assertEqual(scrub('code 10101 ok'), 'code 10101 ok')
        self.assertEqual(scrub('code CR-1010 ok'), 'code CR-1010 ok')
        self.assertEqual(scrub('code CR-101010 ok'), 'code CR-101010 ok')
        self.assertEqual(scrub('code CR 10101 ok'), 'code CR 10101 ok')
        self.assertEqual(scrub('code XCR-10101 ok'), 'code XCR-10101 ok')
        self.assertEqual(scrub('code CR-10101A ok'), 'code CR-10101A ok')
        self.assertEqual(scrub('AAAAAAAAAAAAAAAA_CR-10101_BBBBBBBBBBBBBBBB'), '[redacted]')
        self.assertEqual(scrub('addr CR-10101-2121 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code CR-10101-212 ok'), 'code CR-10101-212 ok')
        self.assertEqual(scrub('code CR-10101-21211 ok'), 'code CR-10101-21211 ok')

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
