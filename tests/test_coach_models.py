"""Which model the coach asks for, and what the cost readout charges."""

from types import SimpleNamespace

import pytest

from tip import coach


class FakeRunner:
    def __init__(self, model):
        self.message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text="Ride 60 min easy.")],
            usage=SimpleNamespace(
                input_tokens=1_000_000, output_tokens=0,
                cache_read_input_tokens=0, cache_creation_input_tokens=0,
            ),
            stop_reason="end_turn",
            model=model,
        )

    def __iter__(self):
        yield self.message

    def generate_tool_call_response(self):
        return None


class FakeClient:
    def __init__(self):
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(tool_runner=self._runner))

    def _runner(self, **kwargs):
        self.calls.append(kwargs)
        return FakeRunner(kwargs["model"])


def test_chat_runs_on_sonnet_with_the_refusal_fallback():
    client = FakeClient()
    reply = coach.Coach(client=client).ask("Train today?")
    assert client.calls[0]["model"] == "claude-sonnet-5-5"
    assert client.calls[0]["fallbacks"] == "default"
    assert reply.cost_usd == pytest.approx(2.00)  # a million input tokens on Sonnet


def test_briefing_runs_on_haiku_without_a_server_fallback():
    client = FakeClient()
    reply = coach.Coach(client=client, model=coach.BRIEFING_MODEL).ask("Briefing")
    assert client.calls[0]["model"] == "claude-haiku-5-5"
    assert "fallbacks" not in client.calls[0] and "betas" not in client.calls[0]
    assert reply.cost_usd == pytest.approx(0.10)


def test_a_model_without_prices_is_refused():
    with pytest.raises(ValueError):
        coach.Coach(client=FakeClient(), model="claude-unknown")
