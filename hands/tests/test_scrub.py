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

    def test_a_jordanian_postal_code_is_taken_out(self):
        self.assertEqual(scrub('addr JO-11110 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr JO-11953 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr JO–11110 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr JO\u201511110 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr JO\ufe5811110 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr JO\ufe6311110 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr JO\u00ad11110 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code _JO-11110_ ok'), 'code _[address]_ ok')
        self.assertEqual(scrub('code éJO-11110 ok'), 'code éJO-11110 ok')
        self.assertEqual(scrub('code JO-11110٢ ok'), 'code JO-11110٢ ok')
        self.assertEqual(scrub('code jo-11110 ok'), 'code jo-11110 ok')
        self.assertEqual(scrub('code 11110 ok'), 'code 11110 ok')
        self.assertEqual(scrub('code JO-1111 ok'), 'code JO-1111 ok')
        self.assertEqual(scrub('code JO-111100 ok'), 'code JO-111100 ok')
        self.assertEqual(scrub('code JO 11110 ok'), 'code JO 11110 ok')
        self.assertEqual(scrub('code XJO-11110 ok'), 'code XJO-11110 ok')
        self.assertEqual(scrub('code JO-11110A ok'), 'code JO-11110A ok')
        self.assertEqual(scrub('AAAAAAAAAAAAAAAA_JO-11110_BBBBBBBBBBBBBBBB'), '[redacted]')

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
