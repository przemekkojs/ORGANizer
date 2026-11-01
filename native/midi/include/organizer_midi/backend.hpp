#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace organizer::midi {

struct MidiMessage {
    std::vector<std::uint8_t> data;
    std::uint64_t timestamp{};
};

struct BackendStatus {
    std::string backend;
    bool initialized{};
    bool running{};
    bool input_available{};
    bool output_available{};
    std::vector<std::string> errors;
    std::vector<std::string> limitations;
};

class MidiBackend {
public:
    virtual ~MidiBackend() = default;

    virtual void start() = 0;
    virtual void stop() = 0;
    virtual void send(const MidiMessage& message) = 0;
    virtual std::vector<MidiMessage> receive() = 0;
    virtual BackendStatus status() const = 0;
};

std::unique_ptr<MidiBackend> create_backend();

}  // namespace organizer::midi
