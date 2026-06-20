"""
exceptions.py — Custom exceptions for story generation, including safety guardrails.
"""

class SafetyViolationError(ValueError):
    """Raised when an LLM or Image Generator blocks a request due to safety/content moderation."""
    pass
