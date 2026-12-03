"""Self-hosted script writer via Ollama (ENG-104). Same JSON schema as the Claude adapter; Ollama's
`format` field constrains the reply to it. OLLAMA_URL (default http://localhost:11434), OLLAMA_MODEL."""
from __future__ import annotations

import json
import os
import urllib.request

import rj_poc as rj


class OllamaLLM:
    name = "ollama"

    def __init__(self, language="English", model=None, url=None, system: str | None = None, timeout: float = 60):
        self.model = model or os.environ.get("OLLAMA_MODEL", "llama3.1:8b")
        self.url = (url or os.environ.get("OLLAMA_URL", "http://localhost:11434")).rstrip("/")
        self.system = system or rj.SYSTEM_TMPL.format(persona=rj.PERSONA, language=language)
        self.timeout = timeout

    def generate(self, ctx, max_words, feedback=None, system: str | None = None) -> dict:
        body = {"model": self.model, "stream": False, "format": rj.SCRIPT_SCHEMA, "options": {"temperature": 0.8},
                "messages": [{"role": "system", "content": system or self.system},
                             {"role": "user", "content": rj.build_user_prompt(ctx, max_words, feedback)}]}
        req = urllib.request.Request(f"{self.url}/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            reply = json.load(r)
        rj.count_tokens(self, reply.get("prompt_eval_count") or 0, reply.get("eval_count") or 0)
        return rj.parse_json(reply["message"]["content"])
