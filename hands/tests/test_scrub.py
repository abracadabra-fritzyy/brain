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

    def test_a_mayotte_postal_code_is_taken_out(self):
        self.assertEqual(scrub('addr YT-97600 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr YT-97610 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr YT–97600 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code _YT-97600_ ok'), 'code _[address]_ ok')
        self.assertEqual(scrub('code éYT-97600 ok'), 'code éYT-97600 ok')
        self.assertEqual(scrub('code YT-97600٢ ok'), 'code YT-97600٢ ok')
        self.assertEqual(scrub('code yt-97600 ok'), 'code yt-97600 ok')
        self.assertEqual(scrub('code 97600 ok'), 'code 97600 ok')
        self.assertEqual(scrub('code YT-9760 ok'), 'code YT-9760 ok')
        self.assertEqual(scrub('code YT-976000 ok'), 'code YT-976000 ok')
        self.assertEqual(scrub('code YT 97600 ok'), 'code [address] ok')
        self.assertEqual(scrub('addr YT\u201597600 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr YT\ufe6397600 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr YT\ufe5897600 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr YT\u00ad97600 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr YT\u200b-97600 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr YT-\u200b97600 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr YT-９７６００ ok'), 'addr [address] ok')
        self.assertEqual(scrub('code XYT-97600 ok'), 'code XYT-97600 ok')
        self.assertEqual(scrub('code YT-97600A ok'), 'code YT-97600A ok')
        self.assertEqual(scrub('code YT-97500 ok'), 'code YT-97500 ok')
        self.assertEqual(scrub('AAAAAAAAAAAAAAAA_YT-97600_BBBBBBBBBBBBBBBB'), '[redacted]')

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
