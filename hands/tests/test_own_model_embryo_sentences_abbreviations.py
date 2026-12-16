"""Embryo sentence cutting: an abbreviation's full stop is not a sentence end."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EMBRYO = REPO / "brain" / "skills" / "own-model" / "embryo"
sys.path.insert(0, str(EMBRYO))

import clean  # noqa: E402


class Abbreviations(unittest.TestCase):
    def test_a_title_is_not_a_sentence(self):
        self.assertEqual(clean.first_sentence("Dr. Smith went home. He slept."),
                         "Dr. Smith went home.")
        self.assertEqual(clean.sentences("Mr. Jones met Mrs. Lee. They talked. Later.", 2),
                         "Mr. Jones met Mrs. Lee. They talked.")

    def test_an_initial_and_the_latin_pair_are_not_sentences(self):
        self.assertEqual(clean.first_sentence("J. R. Smith went home. He slept."),
                         "J. R. Smith went home.")
        self.assertEqual(clean.first_sentence("Use a small one, e.g. this. Then that."),
                         "Use a small one, e.g. this.")

    def test_ordinary_sentence_ends_still_cut(self):
        text = "two days ago, it died on its own. i just wanted to watch. then the funeral home came."
        self.assertEqual(clean.first_sentence(text), "two days ago, it died on its own.")
        self.assertEqual(clean.sentences(text, 2),
                         "two days ago, it died on its own. i just wanted to watch.")
        self.assertEqual(clean.first_sentence("It was plan a. Then we left."), "It was plan a.")


    def test_a_capital_ending_a_sentence_still_cuts(self):
        # CodeRabbit: a pronoun or label capital is not a name initial.
        self.assertEqual(clean.first_sentence("So did I. Then we left."),
                         "So did I.")
        self.assertEqual(clean.first_sentence("It was plan A. Then we left."),
                         "It was plan A.")
        self.assertEqual(clean.first_sentence("I met J. Smith. He left."),
                         "I met J. Smith.")


    def test_initials_before_internal_capital_and_hyphen_names(self):
        # CodeRabbit: McDonald/Smith-Jones and punctuated middle
        # initials stay part of the name, Then still cuts.
        self.assertEqual(clean.first_sentence("I met J. McDonald. He left."),
                         "I met J. McDonald.")
        self.assertEqual(
            clean.first_sentence("I met J. Smith-Jones. He left."),
            "I met J. Smith-Jones.")
        self.assertEqual(
            clean.first_sentence("J. A. Smith went home. He slept."),
            "J. A. Smith went home.")
        self.assertEqual(
            clean.first_sentence("J. I. Smith went home. He slept."),
            "J. I. Smith went home.")
        self.assertEqual(clean.first_sentence("So did I. Then we left."),
                         "So did I.")


    def test_name_suffix_jr_sr_ends_the_sentence(self):
        # CodeRabbit: Jr./Sr. are suffixes, not titles before a name.
        self.assertEqual(
            clean.first_sentence(
                "I spoke to Martin Luther King Jr. He left."),
            "I spoke to Martin Luther King Jr.")
        self.assertEqual(
            clean.first_sentence("I spoke to John Smith Sr. He left."),
            "I spoke to John Smith Sr.")
        self.assertEqual(clean.first_sentence("Dr. Smith went home. He slept."),
                         "Dr. Smith went home.")


    def test_street_st_ends_the_sentence_saint_st_does_not(self):
        # CodeRabbit: Main St. at a sentence end vs St. Louis.
        self.assertEqual(
            clean.first_sentence(
                "I live on Main St. My neighbor waved."),
            "I live on Main St.")
        self.assertEqual(
            clean.first_sentence(
                "I moved to St. Louis last year. He left."),
            "I moved to St. Louis last year.")
        self.assertEqual(clean.first_sentence("St. Paul is cold. It snows."),
                         "St. Paul is cold.")
        self.assertEqual(
            clean.first_sentence("He lives on 5th St. He left."),
            "He lives on 5th St.")


if __name__ == "__main__":
    unittest.main()
