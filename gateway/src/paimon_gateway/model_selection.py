import re

_LEGACY_GROK = re.compile(r"^((?:custom:[^:\s]+:)?)grok-4\.6(?=\s|$)")


def current_model_selection(selection: str) -> str:
    """Upgrade the retired model ID, preserving provider and session flags."""
    return _LEGACY_GROK.sub(r"\g<1>grok-4.7", selection.strip(), count=1)
