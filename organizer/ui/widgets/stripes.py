"""Alternating row colours for the register matrices (QSS ``[stripe="odd"]``)."""
from PySide6.QtWidgets import QWidget


def stripe_name(ordinal: int) -> str:
    """``ordinal`` counts route rows from 0: the 1st, 3rd, ... are ``odd``."""
    return "odd" if ordinal % 2 == 0 else "even"


def apply_stripe(widget: QWidget, ordinal: int) -> None:
    widget.setProperty("stripe", stripe_name(ordinal))
