"""Script-writer adapters (Claude, self-hosted Ollama, offline templates) behind one interface:
`.name` and `.generate(ctx, max_words, feedback=None) -> script dict` (see rj_poc.SCRIPT_SCHEMA)."""
