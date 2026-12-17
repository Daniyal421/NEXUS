
from enum import StrEnum


class ModelTier(StrEnum):
    FAST = "fast"
    NORMAL = "normal"
    HEAVY = "heavy"


class ModelRouter:
    def __init__(self) -> None:
        self.models = {
            ModelTier.FAST: "qwen3:0.6b",
            ModelTier.NORMAL: "qwen3:1.7b",
            ModelTier.HEAVY: "llama3.2:3b",
        }

    def select(self, tier: ModelTier = ModelTier.NORMAL) -> str:
        return self.models[tier]
