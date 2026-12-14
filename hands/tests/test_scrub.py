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


    def test_a_slovak_postal_code_is_taken_out(self):
        self.assertEqual(scrub('addr SK-810 00 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SK-987 01 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SK–810 00 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SK‐810 00 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SK−810 00 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SK－810 00 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SK―810 00 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SK﹘810 00 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SK﹣810 00 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SK\xad810 00 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code éSK-810 00 ok'), 'code éSK-810 00 ok')
        self.assertEqual(scrub('code SK-810 00٢ ok'), 'code SK-810 00٢ ok')
        self.assertEqual(scrub('code _SK-810 00_ ok'), 'code _[address]_ ok')
        self.assertEqual(scrub('AAAAAAAAAAAAAAAA_SK-810 00_BBBBBBBBBBBBBBBB'), 'AAAAAAAAAAAAAAAA_[address]_BBBBBBBBBBBBBBBB')
        self.assertEqual(scrub('addr sk-810 00 ok'), 'addr sk-810 00 ok')
        self.assertEqual(scrub('code 810 00 ok'), 'code 810 00 ok')
        self.assertEqual(scrub('code SK-810 0 ok'), 'code SK-810 0 ok')
        self.assertEqual(scrub('code SK-810 000 ok'), 'code SK-810 000 ok')
        self.assertEqual(scrub('code SK810 00 ok'), 'code SK810 00 ok')
        self.assertEqual(scrub('code XSK-810 00 ok'), 'code XSK-810 00 ok')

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
