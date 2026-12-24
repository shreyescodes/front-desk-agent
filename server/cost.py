"""What a call costs, in US dollars. From the providers' price pages on 23 December 2026."""

from typing import Any

# For a million tokens: read, read from the provider's cache, written.
MODELS = {
    "gpt-6-luna": (0.10, 0.01, 0.50),
    "gpt-6-sol": (2.00, 0.20, 10.00),
    "gemini-3.5-flash-lite": (0.30, 0.03, 2.50),  # on 25 December. On Google's free tier it costs nothing
    "careful": (0.0, 0.0, 0.0),  # the stand-ins cost nothing
    "hostile": (0.0, 0.0, 0.0),
}
HEARING = 0.0077  # a minute of Deepgram Nova-3, streaming. It is $0.0048 while their promotion lasts
SPEAKING = 0.030  # a thousand letters of Deepgram Aura-2
# The most one call can use: six minutes of listening, six of talking without a breath, and a model that is asked
# something every three seconds. Counted against the daily limit for every call whose real cost is not known yet.
AT_WORST = {"seconds": 390, "letters": 5_400, "tokens_in": 300_000, "tokens_cached": 0, "tokens_out": 7_500}


def dollars(model: str, used: dict[str, Any], hosted_speech: bool) -> float | None:
    """None: we do not know this model's price, and will not guess."""
    if model not in MODELS:
        return None
    read, cached, written = MODELS[model]
    tokens = (
        (used["tokens_in"] - used["tokens_cached"]) * read
        + used["tokens_cached"] * cached
        + used["tokens_out"] * written
    ) / 1_000_000
    speech = used["seconds"] / 60 * HEARING + used["letters"] / 1000 * SPEAKING if hosted_speech else 0.0
    return round(tokens + speech, 5)
