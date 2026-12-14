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

    def test_a_guinea_bissau_postal_code_is_taken_out(self):
        self.assertEqual(scrub('addr GW-1000 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr GW-2410 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr GW–1000 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code _GW-1000_ ok'), 'code _[address]_ ok')
        self.assertEqual(scrub('code éGW-1000 ok'), 'code éGW-1000 ok')
        self.assertEqual(scrub('code GW-1000٢ ok'), 'code GW-1000٢ ok')
        self.assertEqual(scrub('code gw-1000 ok'), 'code gw-1000 ok')
        self.assertEqual(scrub('code 1000 ok'), 'code 1000 ok')
        self.assertEqual(scrub('code GW-100 ok'), 'code GW-100 ok')
        self.assertEqual(scrub('code GW-10000 ok'), 'code GW-10000 ok')
        self.assertEqual(scrub('code GW 1000 ok'), 'code [address] ok')
        self.assertEqual(scrub('addr GW\u20151000 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr GW\ufe631000 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr GW\ufe581000 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr GW\u00ad1000 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr GW\u200b-1000 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr GW-\u200b1000 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code XGW-1000 ok'), 'code XGW-1000 ok')
        self.assertEqual(scrub('code GW-1000A ok'), 'code GW-1000A ok')
        self.assertEqual(scrub('AAAAAAAAAAAAAAAA_GW-1000_BBBBBBBBBBBBBBBB'), '[redacted]')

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

    def test_format_characters_do_not_expose_or_split_redactions(self):
        # A format character after a complete value is its boundary:
        # removing it must not glue the value onto the next word
        # character and leave it standing.
        self.assertEqual(scrub("addr GW-1000\u200bX ok"),
                         "addr [address] X ok")
        self.assertEqual(scrub("host 192.0.2.1\u200bX ok"),
                         "host [host] X ok")
        self.assertEqual(scrub("mail jane@example.com\u200b1 ok"),
                         "mail [address] 1 ok")
        self.assertEqual(scrub("host 192.0.2.\u200b1\u200bX ok"),
                         "host [host] X ok")
        # Format characters beyond U+200B-U+200D/U+FEFF split a
        # postal code the same way.
        for split in ("\u180e", "\u200e", "\u202e", "\u2060"):
            self.assertEqual(scrub("addr GW" + split + "-1000 ok"),
                             "addr [address] ok")
        # Joiners in text that needs no redaction are preserved.
        self.assertEqual(scrub("word a\u200db c\u200cd ok"),
                         "word a\u200db c\u200cd ok")


if __name__ == "__main__":
    unittest.main()
