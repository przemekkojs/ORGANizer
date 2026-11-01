#pragma once

#include "organizer_midi/backend.hpp"
#include "organizer_midi/message_queue.hpp"

#include <alsa/asoundlib.h>

#include <atomic>
#include <mutex>
#include <string>
#include <thread>

namespace organizer::midi {

class AlsaBackend final : public MidiBackend {
public:
    AlsaBackend();
    ~AlsaBackend() override;

    void start() override;
    void stop() override;
    void send(const MidiMessage& message) override;
    std::vector<MidiMessage> receive() override;
    BackendStatus status() const override;

private:
    void receive_loop();
    void record_error(std::string error);

    snd_seq_t* sequence_{};
    snd_midi_event_t* decoder_{};
    snd_midi_event_t* encoder_{};
    int input_port_{-1};
    int output_port_{-1};
    std::atomic<bool> stop_requested_{false};
    std::thread receive_thread_;
    mutable std::mutex state_mutex_;
    std::mutex sequence_mutex_;
    BackendStatus status_;
    MessageQueue messages_;
};

}  // namespace organizer::midi
