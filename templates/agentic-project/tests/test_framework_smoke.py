from agentic_framework import GenericVectorStore, OutputGuardrail


def test_rag_and_guardrail_smoke():
    store = GenericVectorStore()
    store.add("doc", "Agentic projects should keep tools and prompts separate.")
    assert store.search("tools prompts")

    OutputGuardrail(max_words=4).validate("short safe answer")
