"""Unit tests for the reusable AI Multi-Agent Boilerplate Core modules."""
import unittest
from pydantic import BaseModel, Field

from orchestrator.adk.core import (
    AgentSpec,
    create_agent,
    as_agent_tool,
    create_mcp_server,
    GenericVectorStore,
    OutputGuardrail,
    ValidationError,
    run_with_retry,
)
from orchestrator.agentic_framework import AgenticAppSettings, env_bool


class TestBoilerplateCore(unittest.TestCase):
    def test_agent_builder(self):
        class SampleSchema(BaseModel):
            summary: str = Field(description="Summary text")

        agent = create_agent(
            name="test_worker",
            instruction="You are a test worker.",
            output_schema=SampleSchema,
        )
        self.assertEqual(agent.name, "test_worker")
        self.assertEqual(agent.output_schema, SampleSchema)

        # Test agent-as-tool
        tool = as_agent_tool(agent)
        self.assertIsNotNone(tool)

    def test_agent_spec_builder(self):
        agent = create_agent(spec=AgentSpec(name="spec_worker", instruction="You are a worker."))
        self.assertEqual(agent.name, "spec_worker")

    def test_mcp_builder(self):
        server = create_mcp_server("test-service")
        self.assertEqual(server.name, "test-service")

        @server.tool()
        def sample_add(a: int, b: int) -> int:
            return a + b

        self.assertIsNotNone(sample_add)

    def test_rag_engine(self):
        store = GenericVectorStore()
        store.add("pol_1", "Engineering team has 24 annual leave days.", category="HR")
        store.add("pol_2", "Sick leave requires medical certificate after 2 days.", category="HR")
        store.add("fin_1", "Travel reimbursement requires VAT invoice.", category="Finance")

        results = store.search("annual leave", k=2)
        self.assertTrue(len(results) > 0)
        self.assertEqual(results[0]["id"], "pol_1")
        self.assertGreater(results[0]["score"], 0.1)

    def test_guardrails_validation(self):
        guard = OutputGuardrail(
            max_words=5,
            banned_words=["secret", "confidential"],
            required_substrings=["hello"],
        )

        # Valid text
        guard.validate("hello world from test")

        # Exceeds words
        with self.assertRaises(ValidationError):
            guard.validate("hello world this is way too long")

        # Contains banned word
        with self.assertRaises(ValidationError):
            guard.validate("hello this is secret")

        # Missing required substring
        with self.assertRaises(ValidationError):
            guard.validate("hi world")

    def test_run_with_retry_and_fallback(self):
        guard = OutputGuardrail(max_words=3)

        calls = [0]
        def faulty_generator():
            calls[0] += 1
            return "this text has way too many words to pass"

        def fallback():
            return "safe fallback"

        res = run_with_retry(
            generate_fn=faulty_generator,
            validator=guard,
            max_retries=2,
            fallback_fn=fallback,
        )
        self.assertEqual(res, "safe fallback")
        self.assertEqual(calls[0], 2)

    def test_settings_helpers(self):
        self.assertFalse(env_bool("AIRJ_TEST_BOOL_MISSING", default=False))
        settings = AgenticAppSettings.from_env(app_name="unit-app")
        self.assertEqual(settings.app_name, "unit-app")


if __name__ == "__main__":
    unittest.main()
