"""Catch the documentation page falling behind the bot."""

import re
import unittest
from pathlib import Path

from ogsbot.admin import AdminCog
from ogsbot.commands import OGSCog
from ogsbot.settings import CHALLENGE_COOLDOWN, RULE_LABELS, TIME_CONTROLS, describe_time_control
from ogsbot.time_control import parse_custom_time

PAGE = (Path(__file__).parent.parent / "web" / "index.html").read_text(encoding="utf-8")


class DocsPageTests(unittest.TestCase):
    def test_every_command_and_option_is_listed(self):
        for group, cog in (("ogs", OGSCog), ("ogs-admin", AdminCog)):
            for command in cog.__cog_app_commands__:
                self.assertIn(f"<code>/{group} {command.name}</code>", PAGE)
                for option in command.parameters:
                    self.assertIn(f"<code>{option.name}</code>", PAGE)

    def test_presets_and_rules_match(self):
        for name in TIME_CONTROLS:
            self.assertIn(f"<td>{name.title()}</td><td>{describe_time_control(name)}</td>", PAGE)
        for label in RULE_LABELS.values():
            self.assertIn(label, PAGE)
        self.assertIn(f"{CHALLENGE_COOLDOWN}-second wait", PAGE)

    def test_custom_time_examples_work(self):
        examples = re.findall(r"<td><code>(\d[^<]*)</code></td>", PAGE)
        self.assertEqual(len(examples), 4)
        for example in examples:
            parse_custom_time(example)


if __name__ == "__main__":
    unittest.main()
