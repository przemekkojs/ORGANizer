"""A spatial width for every voice: low stops near the centre, high ones far
out, strings wider than flutes."""
from math import log2

from organizer.models.voice_types import VoiceType, footage_value, voice_sort_key
from sound.spatial import MAX_WIDTH

OCTAVE_STEP = 20        # 8' = 0
FAMILY = {VoiceType.FLUTE: -10, VoiceType.PRINCIPAL: 0, VoiceType.STRING: 10,
          VoiceType.REED: 0, VoiceType.MIXTURE: 10}
APART = 4               # between voices of a keyboard that would be equal


def auto_widths(state) -> dict[int, int]:
    """By voice id; noise voices keep theirs. A voice on several keyboards is
    placed with the first."""
    widths: dict[int, int] = {}
    groups = [keyboard.voice_ids or [] for keyboard in state.keyboards]
    groups.append(list(state.voices))       # voices on no keyboard
    for group in groups:
        members = sorted((state.voices[i] for i in group if i in state.voices),
                         key=voice_sort_key)
        taken: dict[int, int] = {}
        for voice in members:
            if voice.voice_id in widths or voice.noise_role:
                continue
            base = _base(voice)
            index = taken.get(base, 0)
            taken[base] = index + 1
            offset = APART * ((index + 1) // 2) * (1 if index % 2 else -1)
            widths[voice.voice_id] = max(-MAX_WIDTH, min(MAX_WIDTH, base + offset))
    return widths


def _base(voice) -> int:
    footage = footage_value(voice.footage)
    octaves = log2(8 / footage) if footage else 0.0
    return round(OCTAVE_STEP * octaves) + FAMILY[voice.voice_type]
