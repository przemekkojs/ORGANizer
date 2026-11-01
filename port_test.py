import rtmidi

if __name__ == "__main__":
    ports = rtmidi.MidiOut().get_ports()
    port_id = -1
    
    for i, port in enumerate(ports):
        if "ORGANizer" in port:
            port_id = i
            break

    rtmidi_out = rtmidi.MidiOut()
    
    if port_id != -1:
        rtmidi_out.open_port(port_id)
        print(f"Opened MIDI output port: {ports[port_id]}")
    else:
        print("No ORGANizer MIDI output port found.")
