"""场景加载：读取 scenarios/scenarios.json，构建 ScenarioCard。"""
from __future__ import annotations

import json
from typing import Optional

from ..core.config import ROOT_DIR
from ..models.schemas import (
    EnvironmentState,
    Mode,
    RideState,
    ScenarioCard,
    VehicleState,
    WorldState,
)

SCENARIOS_PATH = ROOT_DIR / "scenarios" / "scenarios.json"
_SCENARIOS: list[ScenarioCard] = []


def _load_scenarios() -> list[ScenarioCard]:
    with open(SCENARIOS_PATH, encoding="utf-8") as f:
        data = json.load(f)
    cards: list[ScenarioCard] = []
    for item in data["scenarios"]:
        vehicle = VehicleState(**item["initial_state"].get("vehicle", {}))
        env = EnvironmentState(**item["initial_state"].get("env", {}))
        ride_raw = item["initial_state"].get("ride")
        ride = RideState(**ride_raw) if ride_raw else None
        cards.append(
            ScenarioCard(
                id=item["id"],
                title=item["title"],
                mode=Mode(item["mode"]),
                description=item["description"],
                sample_utterance=item["sample_utterance"],
                world=WorldState(
                    mode=Mode(item["mode"]), vehicle=vehicle, ride=ride, env=env
                ),
            )
        )
    return cards


def all_scenarios() -> list[ScenarioCard]:
    global _SCENARIOS
    if not _SCENARIOS:
        _SCENARIOS = _load_scenarios()
    return _SCENARIOS


def get_scenario(scenario_id: str) -> Optional[ScenarioCard]:
    for s in all_scenarios():
        if s.id == scenario_id:
            return s
    return None
