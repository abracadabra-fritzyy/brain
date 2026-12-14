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

    def test_a_martinique_postal_code_is_taken_out(self):
        self.assertEqual(scrub('addr MQ-97200 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr MQ-97210 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr MQ–97200 ok'), 'addr [address] ok')
        self.assertEqual(scrub('code _MQ-97200_ ok'), 'code _[address]_ ok')
        self.assertEqual(scrub('code éMQ-97200 ok'), 'code éMQ-97200 ok')
        self.assertEqual(scrub('code MQ-97200٢ ok'), 'code MQ-97200٢ ok')
        self.assertEqual(scrub('code mq-97200 ok'), 'code mq-97200 ok')
        self.assertEqual(scrub('code 97200 ok'), 'code 97200 ok')
        self.assertEqual(scrub('code MQ-9720 ok'), 'code MQ-9720 ok')
        self.assertEqual(scrub('code MQ-972000 ok'), 'code MQ-972000 ok')
        self.assertEqual(scrub('code MQ 97200 ok'), 'code [address] ok')
        self.assertEqual(scrub('addr MQ\u201597200 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr MQ\ufe6397200 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr MQ\ufe5897200 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr MQ\u00ad97200 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr MQ\u200b-97200 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr MQ-\u200b97200 ok'), 'addr [address] ok')
        self.assertEqual(scrub('addr MQ-９７２００ ok'), 'addr [address] ok')
        self.assertEqual(scrub('code XMQ-97200 ok'), 'code XMQ-97200 ok')
        self.assertEqual(scrub('code MQ-97200A ok'), 'code MQ-97200A ok')
        self.assertEqual(scrub('code MQ-97100 ok'), 'code MQ-97100 ok')
        self.assertEqual(scrub('AAAAAAAAAAAAAAAA_MQ-97200_BBBBBBBBBBBBBBBB'), '[redacted]')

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
