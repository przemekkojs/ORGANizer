# ORGANizer

**Your organ console, on your own terms.** ORGANizer turns MIDI keyboards, a
pedalboard, pistons and expression pedals into an organ console:
stops, couplers, Generals, combinations and Crescendo, on screen and on your
hardware. Use it with Hauptwerk or GrandOrgue, or let its own engine make the
sound.

![The ORGANizer console](docs/manual/images/console.png)

## Build your own composite organ

Every sample set you import goes into one voice library. Take a principal chorus
from one instrument, a flute from another and a reed from a third, put them on
your own keyboards, couple them, tune them together and place them in one room.
All of it inside the application.

## Highlights

- Up to six keyboards and 256 voices, unison, super and sub couplers
- Generals, a Crescendo with a stage matrix, swells and tremolo
- 10,000 combination slots per set
- A touch-friendly console and a full-screen concert mode
- Assign physical controls by pressing them, with feedback to lamps
- A built-in synthesizer (no samples needed) and a sampler for Hauptwerk sample sets

## Documentation

**[User manual (PDF, English)](docs/manual/ORGANizer-Manual.pdf)**: installation,
every part of the application, limitations and future plans.

Download the application from the
[releases page](https://github.com/przemekkojs/ORGANizer/releases). Developers:
see [docs/guides/development.md](docs/guides/development.md).

## Testing on other systems

Windows on x64 is the main system. The macOS and Linux packages are new and play
the built-in engine only; connecting Hauptwerk or another program is not supported
there yet. Reports of what works and what does not are welcome in
[issues](https://github.com/przemekkojs/ORGANizer/issues).

- **macOS (Apple Silicon only):** unpack the `macos-arm64.tar.gz` file and open
  `ORGANizer.app`. The app is not signed by Apple, so the first start is
  refused: go to System Settings > Privacy & Security and press "Open Anyway".
- **Linux (x86_64):** unpack with `tar -xzf` and run `ORGANizer/ORGANizer`.
  Debian 12 or newer and distributions of that age work.
- **Raspberry Pi 4 or 5:** the `linux-aarch64` file, on the 64-bit Raspberry Pi
  OS (Bookworm or newer). Whether the Pi is fast enough is not known yet.
- **Windows on ARM:** the `win-arm64.zip` file.

If the program does not start on Debian or Raspberry Pi OS:
`sudo apt install libasound2 libegl1 libgl1 libfontconfig1 libdbus-1-3 libglib2.0-0 libxkbcommon0 libwayland-client0 libwayland-cursor0 libwayland-egl1`

## Credits and licence

Designed and developed by Przemysław Kojs, with the assistance of Claude Code,
ChatGPT and Google Gemini.

GNU GPL v3, see [LICENSE](LICENSE).
