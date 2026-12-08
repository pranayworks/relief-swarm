import asyncio
import json
from types import SimpleNamespace

from app.agents.commander import CommanderAgent
from tests.conftest import make_settings


class FakeModels:
    def __init__(self, text=None, error=None):
        self.text, self.error, self.prompts = text, error, []

    async def generate_content(self, *, model, contents, config):
        self.prompts.append(contents)
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.text)


def commander_with(world, models):
    agent = CommanderAgent(world, make_settings())
    agent._client = SimpleNamespace(aio=SimpleNamespace(models=models))
    return agent


def test_rule_parser_extracts_items_zone_and_priority(world):
    agent = CommanderAgent(world, make_settings())
    draft = agent.rule_based_parse("URGENT: 300 water bottles, 50 medical kits and 20 blankets to Tolichowki")
    assert draft["destination"] == "tolichowki"
    assert draft["items"] == {"water": 300, "medical": 50, "blankets": 20}
    assert draft["priority"] == "high"


def test_rule_parser_handles_multiword_zone_and_critical(world):
    agent = CommanderAgent(world, make_settings())
    draft = agent.rule_based_parse("emergency at LB Nagar, need 100 food packets")
    assert draft["destination"] == "lb_nagar"
    assert draft["items"] == {"food": 100}
    assert draft["priority"] == "critical"


def test_without_ai_parse_uses_rules(world):
    agent = CommanderAgent(world, make_settings())
    assert not agent.ai_online
    draft = asyncio.run(agent.parse_request("200 water to Koti"))
    assert draft["source"] == "rules" and draft["destination"] == "koti"


def test_gemini_structured_output_is_used_and_normalised(world):
    payload = {
        "destination": "Falaknuma",
        "priority": "critical",
        "water": 250,
        "food": 0,
        "medical": 99999,
        "blankets": 0,
        "notes": "Families on rooftops",
    }
    models = FakeModels(text=json.dumps(payload))
    draft = asyncio.run(commander_with(world, models).parse_request("help falaknuma"))
    assert draft["source"] == "gemini"
    assert draft["destination"] == "falaknuma"  # name mapped to id
    assert draft["items"] == {"water": 250, "medical": 5000}  # clamped, zeros dropped
    assert "<request>help falaknuma</request>" in models.prompts[0]  # untrusted text is fenced


def test_gemini_bad_zone_falls_back_to_rules(world):
    payload = {
        "destination": "atlantis",
        "priority": "high",
        "water": 5,
        "food": 0,
        "medical": 0,
        "blankets": 0,
        "notes": "",
    }
    agent = commander_with(world, FakeModels(text=json.dumps(payload)))
    draft = asyncio.run(agent.parse_request("10 water to Uppal"))
    assert draft["source"] == "rules" and draft["destination"] == "uppal"


def test_gemini_failure_falls_back(world):
    agent = commander_with(world, FakeModels(error=RuntimeError("quota")))
    report = asyncio.run(agent.situation_report())
    assert report["source"] == "rules"
    assert report["text"].startswith("- Minute")


def test_gemini_sitrep(world):
    agent = commander_with(world, FakeModels(text="- All calm."))
    report = asyncio.run(agent.situation_report())
    assert report == {"source": "gemini", "text": "- All calm."}
