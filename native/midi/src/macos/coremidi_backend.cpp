#include "coremidi_backend.hpp"

#include <CoreFoundation/CoreFoundation.h>

#include <cstddef>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace organizer::midi {

CoreMidiBackend::CoreMidiBackend() {
    status_.backend = "CoreMIDI";
}

CoreMidiBackend::~CoreMidiBackend() {
    try {
        stop();
    } catch (...) {
    }
}

void CoreMidiBackend::start() {
    std::lock_guard lock(mutex_);
    if (status_.running) {
        return;
    }

    status_.errors.clear();
    status_.input_available = false;
    status_.output_available = false;
    const OSStatus client_result =
        MIDIClientCreate(CFSTR("ORGANizer MIDI"), nullptr, nullptr, &client_);
    if (client_result != noErr) {
        record_error("Could not create CoreMIDI client", client_result);
        throw std::runtime_error(status_.errors.back());
    }
    status_.initialized = true;

    const OSStatus input_result = MIDIDestinationCreate(
        client_, CFSTR("ORGANizer Input"), receive_callback, this, &input_);
    if (input_result != noErr) {
        record_error("Could not create ORGANizer Input", input_result);
    } else {
        status_.input_available = true;
    }

    const OSStatus output_result =
        MIDISourceCreate(client_, CFSTR("ORGANizer Output"), &output_);
    if (output_result != noErr) {
        record_error("Could not create ORGANizer Output", output_result);
    } else {
        status_.output_available = true;
    }

    status_.running = status_.input_available || status_.output_available;
    if (!status_.running) {
        MIDIClientDispose(client_);
        client_ = 0;
        status_.initialized = false;
        throw std::runtime_error(
            "CoreMIDI initialized but neither virtual MIDI endpoint could be "
            "created");
    }
}

void CoreMidiBackend::stop() {
    std::lock_guard lock(mutex_);
    if (input_ != 0) {
        const OSStatus result = MIDIEndpointDispose(input_);
        if (result != noErr) {
            record_error("Could not remove ORGANizer Input", result);
        }
        input_ = 0;
    }
    if (output_ != 0) {
        const OSStatus result = MIDIEndpointDispose(output_);
        if (result != noErr) {
            record_error("Could not remove ORGANizer Output", result);
        }
        output_ = 0;
    }
    if (client_ != 0) {
        const OSStatus result = MIDIClientDispose(client_);
        if (result != noErr) {
            record_error("Could not dispose CoreMIDI client", result);
        }
        client_ = 0;
    }
    messages_.clear();
    status_.running = false;
    status_.input_available = false;
    status_.output_available = false;
    status_.initialized = false;
}

void CoreMidiBackend::send(const MidiMessage& message) {
    if (message.data.empty()) {
        throw std::invalid_argument("A MIDI message cannot be empty");
    }

    std::lock_guard lock(mutex_);
    if (output_ == 0 || !status_.running) {
        throw std::runtime_error("ORGANizer Output is unavailable");
    }

    const std::size_t storage_size =
        sizeof(MIDIPacketList) + message.data.size() + sizeof(MIDIPacket);
    std::vector<std::max_align_t> storage(
        (storage_size + sizeof(std::max_align_t) - 1) /
        sizeof(std::max_align_t));
    auto* packet_list =
        reinterpret_cast<MIDIPacketList*>(storage.data());
    MIDIPacket* packet = MIDIPacketListInit(packet_list);
    packet = MIDIPacketListAdd(
        packet_list, storage.size() * sizeof(std::max_align_t), packet,
        static_cast<MIDITimeStamp>(message.timestamp), message.data.size(),
        message.data.data());
    if (packet == nullptr) {
        throw std::runtime_error("Could not construct CoreMIDI packet");
    }

    const OSStatus result = MIDIReceived(output_, packet_list);
    if (result != noErr) {
        record_error("Could not transmit MIDI message", result);
        throw std::runtime_error(status_.errors.back());
    }
}

std::vector<MidiMessage> CoreMidiBackend::receive() {
    return messages_.drain();
}

BackendStatus CoreMidiBackend::status() const {
    std::lock_guard lock(mutex_);
    return status_;
}

void CoreMidiBackend::receive_callback(const MIDIPacketList* packets,
                                       void* context, void*) {
    auto* backend = static_cast<CoreMidiBackend*>(context);
    if (backend == nullptr || packets == nullptr) {
        return;
    }
    const MIDIPacket* packet = &packets->packet[0];
    for (UInt32 index = 0; index < packets->numPackets; ++index) {
        MidiMessage message;
        message.timestamp = packet->timeStamp;
        message.data.assign(packet->data, packet->data + packet->length);
        backend->messages_.push(std::move(message));
        packet = MIDIPacketNext(packet);
    }
}

void CoreMidiBackend::record_error(std::string operation, OSStatus error) {
    status_.errors.push_back(std::move(operation) + " (CoreMIDI status " +
                             std::to_string(error) + ")");
}

std::unique_ptr<MidiBackend> create_backend() {
    return std::make_unique<CoreMidiBackend>();
}

}  // namespace organizer::midi
