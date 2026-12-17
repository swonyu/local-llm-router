"""Check the routing rules without reading settings or starting workers."""

import unittest

from router import classify_task


class ClassifierTests(unittest.TestCase):
    def test_keywords_inside_other_words_do_not_change_roles(self):
        for task, expected in [
            ("Summarize the latest notes", "long_context"),
            ("Summarize the contest results", "long_context"),
            ("Summarize decoded text", "long_context"),
            ("Notes on the supermarket", "long_context"),
            ("Explain this prefix", "research"),
            ("Read the footnotes", "research"),
            ("Summarize the prebuild checklist", "long_context"),
            ("Read testCaseCount", "research"),
        ]:
            with self.subTest(task=task):
                self.assertEqual(classify_task(task), expected)

    def test_coding_tools_and_compound_words(self):
        for task in [
            "Run pytest",
            "Run unittest",
            "Compare unitTests",
            "Explore this codebase",
            "Compare two codebases",
            "Rebuild it",
            "Schedule nightly rebuilds",
            "Notes on rebuilding",
            "Check the rebuilt binary",
            "Read testCase",
            "Read testCases",
        ]:
            with self.subTest(task=task):
                self.assertEqual(classify_task(task), "coding")

    def test_word_forms_and_role_priority(self):
        for task, expected in [
            ("Summarize the latest tests", "coding"),
            ("Compare notes on TESTING.", "coding"),
            ("Debugging the parser", "coding"),
            ("Refactor parse_input", "coding"),
            ("Read test_parser.py", "coding"),
            ("Explain this VHDL sample", "coding"),
            ("Review src/code/example", "coding"),
            ("Compare my notes", "research"),
            ("Notes on comparing laptops", "research"),
            ("Summarize market history", "research"),
            ("Compressing a transcript", "long_context"),
            ("Classify these topics", "research"),
        ]:
            with self.subTest(task=task):
                self.assertEqual(classify_task(task), expected)

    def test_long_context_requires_adjacent_whole_words(self):
        for phrase, expected in [
            ("long context", "long_context"),
            ("LONG  \tcontext", "long_context"),
            ("long-context", "long_context"),
            ("long_context", "long_context"),
            ("long and detailed context", "research"),
            ("prolong context", "research"),
            ("long contextual hint", "research"),
        ]:
            with self.subTest(phrase=phrase):
                self.assertEqual(classify_task(phrase), expected)
