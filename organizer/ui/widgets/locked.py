"""How an edition's voice limit is explained."""

import edition


def locked_voice_reason() -> str:
    return f"This edition plays {edition.MAX_VOICES} voices; this one is over the limit"
