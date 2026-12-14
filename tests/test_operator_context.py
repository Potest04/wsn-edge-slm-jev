from io import StringIO
from itertools import product
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from edge import Reading, window_features
from live_gateway import LiveGateway, Window
from operator_context import NUMBER_WORDS, Profile, assisted_profile, keyword_profile, parse_profile


class ProfileTests(unittest.TestCase):
    def test_request_polarity_across_supported_scopes(self):
        requests = ("{}.", "Could you {}?", "Please {}.")
        declines = ("Maybe {}.", "Do not {}.", "If approved, {}.", "Did you {}?",
                    "We used to {}.", "Cancel the request to {}.")
        scopes = product(("hall", "lab"), ("raw", "summary"), NUMBER_WORDS.items())
        with patch("operator_context.slm_profile") as model:
            for zone, action, (word, seconds) in scopes:
                for duration in (f"{word} seconds", f"{seconds}s", f"{seconds} sec"):
                    command = f"Send {zone} {action} data for {duration}"
                    for template in requests + declines:
                        expected = Profile(zone, action, seconds) if template in requests else None
                        sentence = template.format(command)
                        for note in (sentence, sentence.upper(), sentence.replace(" ", "  ")):
                            self.assertEqual(keyword_profile(note), expected, note)
                            self.assertEqual(assisted_profile(note, 8091)[0], expected, note)
            model.assert_not_called()

    def test_only_immediate_requests_use_the_next_window_api(self):
        path = Path(__file__).with_name("operator-challenge.json")
        with patch("operator_context.slm_profile") as model:
            for case in json.loads(path.read_text(encoding="utf-8")):
                with self.subTest(case=case["id"]):
                    expected = parse_profile(case["expected"])
                    self.assertEqual(keyword_profile(case["text"]), expected)
                    self.assertEqual(assisted_profile(case["text"], 1)[0], expected)
            model.assert_not_called()

    def test_past_commands_ranges_and_negated_lists(self):
        with patch("operator_context.slm_profile") as model:
            for text in (
                "They were instructed to send hall averages for 6 seconds.",
                "The lab had to keep raw samples for 4 seconds.",
                "An earlier message asked us to give a hall summary for two seconds.",
                "Show raw hall readings for the most recent four seconds.",
                "Give us individual data from the prior two seconds in the lab.",
                "We used to send raw lab data for six seconds.",
                "The hall was configured to send summaries for four seconds.",
                "Send raw lab data for 2 to 6 seconds.",
                "Send lab averages for one hundred and six seconds.",
                "Please don’t send raw lab data and summaries for four seconds.",
                "Don't send lab summaries and raw data for four seconds.",
                "Please send raw lab data for 4 seconds or 6.",
            ):
                with self.subTest(text=text):
                    self.assertIsNone(keyword_profile(text))
                    self.assertIsNone(assisted_profile(text, 8091)[0])
            model.assert_not_called()

    def test_model_failure_or_mismatched_scope_cannot_propose_a_profile(self):
        note = "Please send original hall values for four seconds."
        for reply, source in ((Profile("lab", "raw", 4), "scope_mismatch"),
                              (Profile("hall", "raw", 6), "scope_mismatch")):
            with patch("operator_context.slm_profile", return_value=(reply, {})):
                proposal, detail = assisted_profile(note, 8091)
                self.assertIsNone(proposal)
                self.assertEqual(detail["source"], source)
        with patch("operator_context.urlopen", side_effect=TimeoutError):
            proposal, detail = assisted_profile(note, 8091)
            self.assertIsNone(proposal)
            self.assertEqual(detail["error"], "TimeoutError")

    def test_instruction_and_status_wording(self):
        with patch("operator_context.slm_profile") as model:
            for text, action in (
                ("The raw lab data log went offline for six seconds.", None),
                ("Avoid raw lab data for six seconds. A summary is sufficient.", "summary"),
                ("Send lab readings separately for six seconds instead of a rollup.", "raw"),
                ("Send a lab average rather than each sample for six seconds.", "summary"),
                ("Do not send raw lab readings or summaries for six seconds.", None),
                ("Keep lab samples one by one for six seconds.", "raw"),
                ("Do not send a lab summary. Send a summary for six seconds.", None),
            ):
                with self.subTest(text=text):
                    expected = Profile("lab", action, 6) if action else None
                    self.assertEqual(keyword_profile(text), expected)
                    self.assertEqual(assisted_profile(text, 8091)[0], expected)
            model.assert_not_called()

    def test_rejects_unsupported_or_mixed_profile(self):
        for data in (
            {"zone": "lab", "action": "raw", "seconds": 60},
            {"zone": "none", "action": "raw", "seconds": 0},
            {"zone": "lab", "action": "raw", "seconds": 6.0},
            {"zone": "lab", "action": "raw", "seconds": 6, "extra": True},
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse_profile(data)
        self.assertIsNone(parse_profile({"zone": "none", "action": "none", "seconds": 0}))
        self.assertIsNone(keyword_profile("Please keep the hall's individual readings."))

    def test_profile_applies_only_to_its_zone_and_before_expiry(self):
        with patch("live_gateway.socket.socket"):
            gateway = LiveGateway("structured-context", 9001, StringIO(),
                                  profile=Profile("lab", "raw", 6), effective_ms=80_000)
        for start, zone, source in (
            (78_000, "lab", "heuristic"), (80_000, "hall", "heuristic"),
            (80_000, "lab", "structured-context"), (84_000, "lab", "structured-context"),
            (86_000, "lab", "heuristic"),
        ):
            with self.subTest(start=start, zone=zone):
                readings = [Reading(2, 4, start / 1000, start / 1000, 27, 56, zone)]
                window = Window(start, zone, 0, 0, readings)
                result = gateway.decide(window, window_features(readings, zone), gateway.policy)
                self.assertEqual(result.source, source)
                if source == "structured-context":
                    self.assertEqual(result.action, "forward")
