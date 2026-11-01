#include "windows_backend.hpp"

#include <stdexcept>

namespace organizer::midi {

void WindowsBackend::start() {
    if (!status_.errors.empty()) {
        throw std::runtime_error(status_.errors.back());
    }
    status_.limitations.emplace_back(
        "Windows MIDI Services Virtual Device App integration is not yet "
        "implemented in this build; no virtual endpoints were created.");
    status_.limitations.emplace_back(
        "The eventual implementation requires the Windows MIDI Services SDK "
        "and its app runtime.");
    status_.errors.emplace_back(
        "Windows MIDI Services virtual MIDI endpoints are unavailable in this "
        "build.");
    throw std::runtime_error(status_.errors.back());
}

void WindowsBackend::stop() {
    status_.running = false;
    status_.input_available = false;
    status_.output_available = false;
    status_.initialized = false;
}

void WindowsBackend::send(const MidiMessage&) {
    throw std::runtime_error("Windows MIDI Services backend is unavailable");
}

std::vector<MidiMessage> WindowsBackend::receive() {
    return {};
}

BackendStatus WindowsBackend::status() const {
    return status_;
}

std::unique_ptr<MidiBackend> create_backend() {
    return std::make_unique<WindowsBackend>();
}

}  // namespace organizer::midi
