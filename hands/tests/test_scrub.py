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

    def test_the_nauru_postcode_is_taken_out(self):
        self.assertEqual(scrub('addr NRU68 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NRU 68 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code éNRU68 ok'), 'code éNRU68 ok')
        self.assertEqual(scrub('code NRU68٢ ok'), 'code NRU68٢ ok')
        self.assertEqual(scrub('code _NRU68_ ok'), 'code _[address]_ ok')
        self.assertEqual(scrub('code nru68 ok'), 'code nru68 ok')
        self.assertEqual(scrub('code 68 ok'), 'code 68 ok')
        self.assertEqual(scrub('code NRU6 ok'), 'code NRU6 ok')
        self.assertEqual(scrub('code NRU688 ok'), 'code NRU688 ok')
        self.assertEqual(scrub('code XNRU68 ok'), 'code XNRU68 ok')
        self.assertEqual(scrub('code NRU68A ok'), 'code NRU68A ok')
        self.assertEqual(scrub('code NRU69 ok'), 'code NRU69 ok')
        self.assertEqual(scrub('code NRU068 ok'), 'code NRU068 ok')
        self.assertEqual(scrub('A' * 16 + '_' + 'NRU68' + '_' + 'B' * 16), '[redacted]')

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
