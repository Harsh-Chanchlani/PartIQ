"""Helpers for the project tests: a fixture-choosing mock LLM and a service on a temp SQLite file."""

from pathlib import Path

from Backend.app.config import Settings
from Backend.app.llm import LLMClient, LLMError
from Backend.app.project.db import make_engine, session_factory
from Backend.app.project.service import ProjectService
from Backend.tests.modeb_catalogue import modeb_catalogue

CATALOGUE = modeb_catalogue()


class FixtureLLM(LLMClient):
    """Mock LLM that answers decomposition / change requests with the chosen fixtures and counts explanations."""

    def __init__(self, decompose: str = "decompose_plant_monitor", modify: str = "modify_replace_controller",
                 down: bool = False):
        super().__init__(Settings(llm_mode="mock"))
        self.decompose, self.modify, self.down = decompose, modify, down
        self.explanations = 0

    def chat_json(self, system, user, schema, fixture, structured=False):
        if self.down:
            raise LLMError("connect to http://127.0.0.1:8000/v1 failed")
        if fixture.startswith("decompose_"):
            fixture = self.decompose
        elif fixture.startswith("modify_"):
            fixture = self.modify
        return super().chat_json(system, user, schema, fixture, structured)

    def chat_text(self, system, user, fixture):
        self.explanations += 1
        return super().chat_text(system, user, fixture)


def make_service(directory: Path, catalogue=CATALOGUE) -> ProjectService:
    """A service on <directory>/protopilot.db with artifact files under <directory>/runtime."""
    engine = make_engine(f"sqlite:///{directory / 'protopilot.db'}")
    return ProjectService(session_factory(engine), directory / "runtime", catalogue, cite=False)
