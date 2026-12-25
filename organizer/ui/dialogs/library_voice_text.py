"""How a library voice is named in a list. On its own: the sample dialog and the
Fit dialog use it, and an edition may ship only one of them."""


def library_voice_text(ref) -> str:
    footage = f" {ref.footage}'" if ref.footage else ""
    return f"{ref.name}{footage} - {ref.import_name}"
