#pragma once

#include "organizer_midi/backend.hpp"
#include "organizer_midi/message_queue.hpp"

#include <CoreMIDI/CoreMIDI.h>

#include <mutex>
#include <string>

namespace organizer::midi {

class CoreMidiBackend final : public MidiBackend {
public:
    CoreMidiBackend();
    ~CoreMidiBackend() override;

    void start() override;
    void stop() override;
    void send(const MidiMessage& message) override;
    std::vector<MidiMessage> receive() override;
    BackendStatus status() const override;

private:
    static void receive_callback(const MIDIPacketList* packets, void* context,
                                 void* source_context);
    void record_error(std::string operation, OSStatus error);

    MIDIClientRef client_{};
    MIDIEndpointRef input_{};
    MIDIEndpointRef output_{};
    mutable std::mutex mutex_;
    BackendStatus status_;
    MessageQueue messages_;
};

}  // namespace organizer::midi
