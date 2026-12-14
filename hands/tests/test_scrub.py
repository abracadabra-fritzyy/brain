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


    def test_a_bruneian_postal_code_is_taken_out(self):
        self.assertEqual(scrub('addr BS8811 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr BT2328 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code éBS8811 ok'), 'code éBS8811 ok')
        self.assertEqual(scrub('code BS8811٢ ok'), 'code BS8811٢ ok')
        self.assertEqual(scrub('code _BS8811_ ok'), 'code _[address]_ ok')
        self.assertEqual(scrub('AAAAAAAAAAAAAAAA_BS8811_BBBBBBBBBBBBBBBB'), '[redacted]')
        self.assertEqual(scrub('code bs8811 ok'), 'code bs8811 ok')
        self.assertEqual(scrub('code 8811 ok'), 'code 8811 ok')
        self.assertEqual(scrub('code AS8811 ok'), 'code AS8811 ok')
        self.assertEqual(scrub('code BS881 ok'), 'code BS881 ok')
        self.assertEqual(scrub('code BS88110 ok'), 'code BS88110 ok')
        self.assertEqual(scrub('code BS 8811 ok'), 'code BS 8811 ok')
        self.assertEqual(scrub('code XBS8811 ok'), 'code XBS8811 ok')
        self.assertEqual(scrub('code BS8811A ok'), 'code BS8811A ok')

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
