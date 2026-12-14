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

    def test_a_niger_postal_code_is_taken_out(self):
        self.assertEqual(scrub('addr NE-8001 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NE-4000 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NE–8001 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code _NE-8001_ ok'), 'code _[address]_ ok')
        self.assertEqual(scrub('code éNE-8001 ok'), 'code éNE-8001 ok')
        self.assertEqual(scrub('code NE-8001٢ ok'), 'code NE-8001٢ ok')
        self.assertEqual(scrub('code ne-8001 ok'), 'code ne-8001 ok')
        self.assertEqual(scrub('code 8001 ok'), 'code 8001 ok')
        self.assertEqual(scrub('code NE-800 ok'), 'code NE-800 ok')
        self.assertEqual(scrub('code NE-80010 ok'), 'code NE-80010 ok')
        self.assertEqual(scrub('code NE 8001 ok'), 'code [address] ok')
        self.assertEqual(scrub('addr NE\u20158001 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NE\ufe638001 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NE\ufe588001 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NE\u00ad8001 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NE\u200b-8001 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NE-\u200b8001 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code XNE-8001 ok'), 'code XNE-8001 ok')
        self.assertEqual(scrub('code NE-8001A ok'), 'code NE-8001A ok')
        self.assertEqual(scrub('AAAAAAAAAAAAAAAA_NE-8001_BBBBBBBBBBBBBBBB'), '[redacted]')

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


    def test_zero_width_characters_do_not_split_redactions(self):
        self.assertEqual(scrub("mail jane\u200b.doe@example.com ok"),
                         "mail [address] ok")
        self.assertEqual(scrub("see ht\u200btps://example.com/x ok"),
                         "see [url] ok")
        self.assertEqual(scrub("key sk-\u200babcdefghij ok"),
                         "key [redacted] ok")

if __name__ == "__main__":
    unittest.main()
