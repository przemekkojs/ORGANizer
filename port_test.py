import rtmidi

if __name__ == "__main__":
    print(rtmidi.MidiIn().get_ports())
    
    ports = rtmidi.MidiOut().get_ports()
    print(ports)    
    port_id = -1
    name = "Arduino Leonardo"

    for i, port in enumerate(ports):
        if name in port:
            port_id = i
            break

    rtmidi_out = rtmidi.MidiOut()
    
    if port_id != -1:
        rtmidi_out.open_port(port_id)
        print(f"Opened MIDI output port: {ports[port_id]}")
        
        rtmidi_out.send_message([0x90, 3, 127])
    else:
        print(f"No {name} MIDI output port found.")       
