"""Reward 任务选项与采购免费礼包重试上限的回归保护。"""

from pathlib import Path

from tools.validation.lib.refs.jsonc import load_jsonc

ROOT = Path(__file__).resolve().parents[1]


def _load(path: str):
    return load_jsonc(ROOT / path)


def test_shop_branch_requires_reward_option() -> None:
    pipeline = _load("assets/resource/pipeline/reward/reward_shop.json")
    option = _load("assets/resource/tasks/option/reward.json")["option"]["reward"]

    assert pipeline["ShopBranchReward"]["enabled"] is False
    cases = {case["name"]: case for case in option["cases"]}
    assert "ShopBranchReward" not in option.get("pipeline_override", {})
    overrides = cases["shop"]["pipeline_override"]
    assert overrides["ShopBranchReward"]["enabled"] is True
    assert overrides["ShopEnterHome"]["enabled"] is True
    assert pipeline["ShopEnterHome"]["enabled"] is False


def test_shop_free_gift_retry_nodes_are_bounded() -> None:
    pipeline = _load("assets/resource/pipeline/reward/reward_shop.json")

    for name in ("ShopEnterBattleFree", "ShopClickBattleFree"):
        node = pipeline[name]
        assert node["max_hit"] == 10
        assert "[max]" in node["desc"]
