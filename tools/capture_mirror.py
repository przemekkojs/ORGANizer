"""Spike: send test messages to ORGANizer-Output and print what comes back.

Listens on both ORGANizer-Input and ORGANizer-Output so the report shows
which port Hauptwerk's mirror really arrives on. Messages seen on the port we
send to are loopMIDI self-echo and are labelled as such.
"""
import argparse
import time

import rtmidi

from midi.traffic import format_hex

INPUT_NAME = "ORGANizer-Input"
OUTPUT_NAME = "ORGANizer-Output"


def find(ports: list[str], name: str) -> int:
    for index, port in enumerate(ports):
        if port.rsplit(" ", 1)[0] == name:
            return index
    raise SystemExit(f"loopMIDI port '{name}' not found in {ports}")


def open_listener(name: str, label: str, events: list, t0: list):
    midi_in = rtmidi.MidiIn()
    midi_in.ignore_types(sysex=False, timing=False)
    midi_in.open_port(find(midi_in.get_ports(), name))

    def callback(event, _data=None):
        events.append((time.perf_counter() - t0[0], label, list(event[0])))

    midi_in.set_callback(callback)
    return midi_in


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", type=int, default=15, help="logical 1-16")
    parser.add_argument("--note", type=int, default=60)
    parser.add_argument("--cc-channel", type=int, default=None)
    parser.add_argument("--cc", type=int, default=7)
    parser.add_argument("--wait", type=float, default=1.5)
    parser.add_argument(
        "--note-test", action="append", default=[], metavar="WIRE_CH:NOTE",
        help="Note On+Off probe on a 0-based wire channel; repeatable",
    )
    parser.add_argument(
        "--cc-test", action="append", default=[], metavar="WIRE_CH:CC[:V,V..]",
        help="CC probe on a 0-based wire channel, values default 64,100; repeatable",
    )
    args = parser.parse_args()

    events: list = []
    t0 = [time.perf_counter()]
    listeners = [
        open_listener(INPUT_NAME, "on Input", events, t0),
        open_listener(OUTPUT_NAME, "on Output (self-echo)", events, t0),
    ]
    out = rtmidi.MidiOut()
    out.open_port(find(out.get_ports(), OUTPUT_NAME))

    sends = []
    for spec in args.note_test:
        channel, note = (int(part) for part in spec.split(":"))
        sends.append((f"Note On  (wire ch {channel})", [0x90 | channel, note, 100]))
        sends.append((f"Note Off (wire ch {channel})", [0x80 | channel, note, 0]))
    for spec in args.cc_test:
        parts = spec.split(":")
        channel, cc = int(parts[0]), int(parts[1])
        values = [int(v) for v in parts[2].split(",")] if len(parts) > 2 else [64, 100]
        for value in values:
            sends.append((f"CC {cc}={value} (wire ch {channel})", [0xB0 | channel, cc, value]))
    if not sends:
        sends = [
            ("Note On", [0x90 | (args.channel - 1), args.note, 100]),
            ("Note Off", [0x80 | (args.channel - 1), args.note, 0]),
        ]
        if args.cc_channel is not None:
            sends.append(("CC", [0xB0 | (args.cc_channel - 1), args.cc, 64]))
    for label, message in sends:
        t0[0] = time.perf_counter()
        events.clear()
        out.send_message(message)
        print(f"SENT {label}: {format_hex(message)}")
        time.sleep(args.wait)
        if not events:
            print("  (nothing received)")
        for elapsed, where, got in list(events):
            print(f"  {elapsed * 1000:7.1f} ms  {where}: {format_hex(got)}")

    for listener in listeners:
        listener.cancel_callback()
        listener.close_port()
    out.close_port()


if __name__ == "__main__":
    main()
