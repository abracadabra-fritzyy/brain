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

    def test_a_new_caledonia_postal_code_is_taken_out(self):
        self.assertEqual(scrub('addr NC-98800 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NC-98810 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NC–98800 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code _NC-98800_ ok'), 'code _[address]_ ok')
        self.assertEqual(scrub('code éNC-98800 ok'), 'code éNC-98800 ok')
        self.assertEqual(scrub('code NC-98800٢ ok'), 'code NC-98800٢ ok')
        self.assertEqual(scrub('code nc-98800 ok'), 'code nc-98800 ok')
        self.assertEqual(scrub('code 98800 ok'), 'code 98800 ok')
        self.assertEqual(scrub('code NC-9880 ok'), 'code NC-9880 ok')
        self.assertEqual(scrub('code NC-988000 ok'), 'code NC-988000 ok')
        self.assertEqual(scrub('code NC 98800 ok'), 'code [address] ok')
        self.assertEqual(scrub('addr NC\u201598800 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NC\ufe6398800 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NC\ufe5898800 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NC\u00ad98800 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NC\u200b-98800 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NC-\u200b98800 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr NC-９８８００ ok'), 'addr [address] ok')
        self.assertEqual(scrub('code XNC-98800 ok'), 'code XNC-98800 ok')
        self.assertEqual(scrub('code NC-98800A ok'), 'code NC-98800A ok')
        self.assertEqual(scrub('code NC-98700 ok'), 'code NC-98700 ok')
        self.assertEqual(scrub('AAAAAAAAAAAAAAAA_NC-98800_BBBBBBBBBBBBBBBB'), '[redacted]')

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
