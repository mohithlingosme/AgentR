"""Prompt templates package."""
from legalresearch.llm.prompts.library import (  # noqa: F401
    COMMON_RULES,
    PROMPTS,
    Prompt,
    catalog,
    get_prompt,
    material_block,
    render,
    system_for,
)

__all__ = ["COMMON_RULES", "PROMPTS", "Prompt", "catalog", "get_prompt",
           "material_block", "render", "system_for"]
