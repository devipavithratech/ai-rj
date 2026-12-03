"""Pick the script writer and wrap it so each program speaks with its own persona.

LLM=auto       Claude if ANTHROPIC_API_KEY is set, else templates
LLM=anthropic  Claude (fails fast without a key)
LLM=ollama     self-hosted model via Ollama (ENG-104)
LLM=adk        Google ADK multi-agent path (orchestrator/adk)
LLM=template   offline templates
"""
from __future__ import annotations

import logging

import rj_poc as rj
from llm.template import StationTemplateLLM

log = logging.getLogger("llm")


class PersonaLLM:
    """Gives the inner adapter the active program's persona system prompt (ENG-027/ENG-102).
    ctx["program"]["id"] selects the program; adapters without a `system` kwarg are called as-is."""

    def __init__(self, inner, registry=None):
        self.inner, self.registry = inner, registry
        self.name = inner.name

    @property
    def model(self) -> str | None:
        """Model id behind the adapter (segments.llm_model, ENG-045); None for the offline template."""
        return getattr(self.inner, "model", None)

    def generate(self, ctx, max_words, feedback=None) -> dict:
        system = None
        prog_id = (ctx.get("program") or {}).get("id")
        if self.registry is not None and prog_id:
            program = self.registry.program(prog_id)
            if program is not None:
                ver = (ctx.get("program") or {}).get("persona_version")   # A/B persona version (ENG-061)
                system = self.registry.system_prompt(program, ver) if ver else self.registry.system_prompt(program)
        if system is not None and self.inner.name in ("anthropic", "ollama"):
            return self.inner.generate(ctx, max_words, feedback, system=system)
        return self.inner.generate(ctx, max_words, feedback)

    def close(self):
        close = getattr(self.inner, "close", None)
        if close:
            close()


def make_script_llm(kind: str, language: str = "English", registry=None):
    if kind == "adk":
        from adk.adk_llm import AdkLLM  # pulls in google-adk/mcp only when used
        inner = AdkLLM()
    elif kind == "ollama":
        from llm.ollama import OllamaLLM
        inner = OllamaLLM(language)
    elif kind == "template":
        inner = StationTemplateLLM()
    else:
        inner = rj.make_llm(kind, language)
        if inner.name == "template":
            inner = StationTemplateLLM()
    log.info("script writer: %s", inner.name)
    return PersonaLLM(inner, registry)
