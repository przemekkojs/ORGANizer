#pragma once

#include "organizer_midi/backend.hpp"

namespace organizer::midi {

class WindowsBackend final : public MidiBackend {
public:
    void start() override;
    void stop() override;
    void send(const MidiMessage& message) override;
    std::vector<MidiMessage> receive() override;
    BackendStatus status() const override;

private:
    BackendStatus status_{"Windows MIDI Services"};
};

}  // namespace organizer::midi
