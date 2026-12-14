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

    def test_a_saudi_postal_postal_code_is_taken_out(self):
        self.assertEqual(scrub('addr SA-11564 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SA-21442 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SA–11564 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SA\u201511564 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SA\ufe5811564 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SA\ufe6311564 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr SA\u00ad11564 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code _SA-11564_ ok'), 'code _[address]_ ok')
        self.assertEqual(scrub('code éSA-11564 ok'), 'code éSA-11564 ok')
        self.assertEqual(scrub('code SA-11564٢ ok'), 'code SA-11564٢ ok')
        self.assertEqual(scrub('code sa-11564 ok'), 'code sa-11564 ok')
        self.assertEqual(scrub('code 11564 ok'), 'code 11564 ok')
        self.assertEqual(scrub('code SA-1156 ok'), 'code SA-1156 ok')
        self.assertEqual(scrub('code SA-115640 ok'), 'code SA-115640 ok')
        self.assertEqual(scrub('code SA 11564 ok'), 'code SA 11564 ok')
        self.assertEqual(scrub('code XSA-11564 ok'), 'code XSA-11564 ok')
        self.assertEqual(scrub('code SA-11564A ok'), 'code SA-11564A ok')
        self.assertEqual(scrub('AAAAAAAAAAAAAAAA_SA-11564_BBBBBBBBBBBBBBBB'), '[redacted]')
        self.assertEqual(scrub('addr SA-11564-2121 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code SA-11564-212 ok'), 'code SA-11564-212 ok')
        self.assertEqual(scrub('code SA-11564-21211 ok'), 'code SA-11564-21211 ok')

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
