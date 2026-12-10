"""Personality prompt composition safeguards."""
import unittest

from pseudovoice.prompt_builder import build_system_prompt
from pseudovoice.session import Rule


class PromptBuilderTests(unittest.TestCase):
    def test_personality_prompt_is_included_and_cannot_override_system_limits(self):
        prompt = build_system_prompt(7, [], "Eres cálida y curiosa.")
        self.assertIn("### PROMPT BASE DE PERSONALIDAD DEL PERSONAJE", prompt)
        self.assertIn("Eres cálida y curiosa.", prompt)
        self.assertIn("no puede anular las reglas de seguridad", prompt)
        self.assertIn("LÍMITES DEL SISTEMA", prompt)

    def test_empty_personality_prompt_keeps_neutral_default_and_existing_rules(self):
        rule = Rule(id=1, category="PERSONALIDAD", code="warm", shortLabel="Cálida",
                    description="Habla con calidez.", priority=1, isActive=True)
        prompt = build_system_prompt(2, [rule], "  ")
        self.assertNotIn("PROMPT BASE DE PERSONALIDAD", prompt)
        self.assertIn("Cálida: Habla con calidez.", prompt)

    def test_parse_dsml_tool_calls(self):
        from pseudovoice.server import parse_dsml_tool_calls
        raw_dsml = """< | | DSML | | calls>
< | | DSML | | invoke name="puppeteer_navigate">
< | | DSML | | parameter name="url" string="true">https://www.utp.edu.pe/juegos-del-cambio</ | | DSML | | parameter>
</ | | DSML | | invoke>
</ | | DSML | | calls>"""
        parsed = parse_dsml_tool_calls(raw_dsml)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["name"], "puppeteer_navigate")
        self.assertEqual(parsed[0]["args"]["url"], "https://www.utp.edu.pe/juegos-del-cambio")


if __name__ == "__main__":
    unittest.main()
