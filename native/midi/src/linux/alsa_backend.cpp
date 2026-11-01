#include "alsa_backend.hpp"

#include <poll.h>

#include <cerrno>
#include <cstring>
#include <stdexcept>
#include <utility>
#include <vector>

namespace organizer::midi {
namespace {

std::string alsa_error(const char* operation, int error) {
    return std::string(operation) + ": " + snd_strerror(error);
}

}  // namespace

AlsaBackend::AlsaBackend() {
    status_.backend = "ALSA Sequencer";
}

AlsaBackend::~AlsaBackend() {
    try {
        stop();
    } catch (...) {
    }
}

void AlsaBackend::start() {
    std::lock_guard state_lock(state_mutex_);
    if (status_.running) {
        return;
    }

    status_.errors.clear();
    status_.input_available = false;
    status_.output_available = false;
    stop_requested_ = false;

    int result = snd_seq_open(&sequence_, "default", SND_SEQ_OPEN_DUPLEX,
                              SND_SEQ_NONBLOCK);
    if (result < 0) {
        status_.initialized = false;
        status_.errors.push_back(alsa_error("Could not open ALSA Sequencer", result));
        throw std::runtime_error(status_.errors.back());
    }

    snd_seq_set_client_name(sequence_, "ORGANizer");
    if (snd_midi_event_new(1024, &decoder_) < 0 ||
        snd_midi_event_new(1024, &encoder_) < 0) {
        status_.errors.emplace_back("Could not allocate ALSA MIDI event codecs");
        if (decoder_ != nullptr) {
            snd_midi_event_free(decoder_);
        }
        if (encoder_ != nullptr) {
            snd_midi_event_free(encoder_);
        }
        decoder_ = nullptr;
        encoder_ = nullptr;
        snd_seq_close(sequence_);
        sequence_ = nullptr;
        status_.initialized = false;
        throw std::runtime_error(status_.errors.back());
    }

    input_port_ = snd_seq_create_simple_port(
        sequence_, "ORGANizer Input",
        SND_SEQ_PORT_CAP_WRITE | SND_SEQ_PORT_CAP_SUBS_WRITE,
        SND_SEQ_PORT_TYPE_APPLICATION);
    if (input_port_ < 0) {
        status_.errors.push_back(
            alsa_error("Could not create ORGANizer Input", input_port_));
    }

    output_port_ = snd_seq_create_simple_port(
        sequence_, "ORGANizer Output",
        SND_SEQ_PORT_CAP_READ | SND_SEQ_PORT_CAP_SUBS_READ,
        SND_SEQ_PORT_TYPE_APPLICATION);
    if (output_port_ < 0) {
        status_.errors.push_back(
            alsa_error("Could not create ORGANizer Output", output_port_));
    }

    status_.initialized = true;
    status_.input_available = input_port_ >= 0;
    status_.output_available = output_port_ >= 0;
    status_.running = status_.input_available || status_.output_available;
    if (!status_.running) {
        snd_midi_event_free(decoder_);
        snd_midi_event_free(encoder_);
        decoder_ = nullptr;
        encoder_ = nullptr;
        snd_seq_close(sequence_);
        sequence_ = nullptr;
        status_.initialized = false;
        throw std::runtime_error(
            "ALSA Sequencer initialized but neither virtual MIDI endpoint could "
            "be created");
    }

    if (status_.input_available) {
        try {
            receive_thread_ = std::thread(&AlsaBackend::receive_loop, this);
        } catch (const std::exception& error) {
            status_.errors.push_back(
                std::string("Could not start ALSA receive thread: ") + error.what());
            snd_seq_delete_port(sequence_, input_port_);
            input_port_ = -1;
            status_.input_available = false;
            status_.running = status_.output_available;
            if (!status_.running) {
                snd_midi_event_free(decoder_);
                snd_midi_event_free(encoder_);
                decoder_ = nullptr;
                encoder_ = nullptr;
                snd_seq_close(sequence_);
                sequence_ = nullptr;
                status_.initialized = false;
                throw std::runtime_error(status_.errors.back());
            }
        }
    }
}

void AlsaBackend::stop() {
    stop_requested_ = true;
    if (receive_thread_.joinable()) {
        receive_thread_.join();
    }

    std::lock_guard state_lock(state_mutex_);
    if (sequence_ == nullptr) {
        status_.running = false;
        status_.input_available = false;
        status_.output_available = false;
        status_.initialized = false;
        return;
    }

    std::lock_guard sequence_lock(sequence_mutex_);
    if (input_port_ >= 0) {
        const int result = snd_seq_delete_port(sequence_, input_port_);
        if (result < 0) {
            status_.errors.push_back(
                alsa_error("Could not remove ORGANizer Input", result));
        }
        input_port_ = -1;
    }
    if (output_port_ >= 0) {
        const int result = snd_seq_delete_port(sequence_, output_port_);
        if (result < 0) {
            status_.errors.push_back(
                alsa_error("Could not remove ORGANizer Output", result));
        }
        output_port_ = -1;
    }

    snd_midi_event_free(decoder_);
    snd_midi_event_free(encoder_);
    decoder_ = nullptr;
    encoder_ = nullptr;
    const int close_result = snd_seq_close(sequence_);
    sequence_ = nullptr;
    if (close_result < 0) {
        status_.errors.push_back(
            alsa_error("Could not close ALSA Sequencer", close_result));
    }
    messages_.clear();
    status_.running = false;
    status_.input_available = false;
    status_.output_available = false;
    status_.initialized = false;
}

void AlsaBackend::send(const MidiMessage& message) {
    if (message.data.empty()) {
        throw std::invalid_argument("A MIDI message cannot be empty");
    }

    std::lock_guard state_lock(state_mutex_);
    if (sequence_ == nullptr || output_port_ < 0 || !status_.running) {
        throw std::runtime_error("ORGANizer Output is unavailable");
    }
    std::lock_guard sequence_lock(sequence_mutex_);

    std::size_t offset = 0;
    while (offset < message.data.size()) {
        snd_seq_event_t event{};
        snd_seq_ev_clear(&event);
        const long consumed = snd_midi_event_encode(
            encoder_, message.data.data() + offset,
            static_cast<long>(message.data.size() - offset), &event);
        if (consumed < 0) {
            throw std::runtime_error(alsa_error("Could not encode MIDI message",
                                                static_cast<int>(consumed)));
        }
        if (consumed == 0) {
            throw std::runtime_error(
                "ALSA could not encode the supplied MIDI message");
        }
        offset += static_cast<std::size_t>(consumed);
        if (event.type == SND_SEQ_EVENT_NONE) {
            continue;
        }

        snd_seq_ev_set_source(&event, output_port_);
        snd_seq_ev_set_subs(&event);
        snd_seq_ev_set_direct(&event);
        const int result = snd_seq_event_output_direct(sequence_, &event);
        if (result < 0) {
            throw std::runtime_error(
                alsa_error("Could not transmit MIDI message", result));
        }
    }
}

std::vector<MidiMessage> AlsaBackend::receive() {
    return messages_.drain();
}

BackendStatus AlsaBackend::status() const {
    std::lock_guard lock(state_mutex_);
    return status_;
}

void AlsaBackend::receive_loop() {
    const int descriptor_count = snd_seq_poll_descriptors_count(
        sequence_, POLLIN);
    if (descriptor_count <= 0) {
        record_error("ALSA Sequencer did not provide input poll descriptors");
        return;
    }
    std::vector<pollfd> descriptors(static_cast<std::size_t>(descriptor_count));
    snd_seq_poll_descriptors(sequence_, descriptors.data(), descriptor_count,
                             POLLIN);
    std::vector<unsigned char> decoded(1024);

    while (!stop_requested_) {
        const int poll_result =
            poll(descriptors.data(), descriptors.size(), 20);
        if (poll_result < 0) {
            if (errno == EINTR) {
                continue;
            }
            record_error(std::string("ALSA input polling failed: ") +
                         std::strerror(errno));
            return;
        }
        if (poll_result == 0) {
            continue;
        }

        for (;;) {
            snd_seq_event_t* event = nullptr;
            long decoded_size = 0;
            int input_error = 0;
            {
                std::lock_guard sequence_lock(sequence_mutex_);
                const int result = snd_seq_event_input(sequence_, &event);
                if (result == -EAGAIN) {
                    break;
                }
                if (result < 0) {
                    input_error = result;
                } else {
                    decoded_size = snd_midi_event_decode(
                        decoder_, decoded.data(),
                        static_cast<long>(decoded.size()), event);
                }
            }
            if (input_error < 0) {
                record_error(alsa_error("ALSA MIDI receive failed", input_error));
                break;
            }

            if (decoded_size > 0) {
                MidiMessage message;
                message.data.assign(decoded.begin(),
                                    decoded.begin() + decoded_size);
                if ((event->flags & SND_SEQ_TIME_STAMP_MASK) ==
                    SND_SEQ_TIME_STAMP_REAL) {
                    message.timestamp =
                        static_cast<std::uint64_t>(event->time.time.tv_sec) *
                            1'000'000'000ULL +
                        static_cast<std::uint64_t>(event->time.time.tv_nsec);
                }
                messages_.push(std::move(message));
            }
            snd_seq_free_event(event);
        }
    }
}

void AlsaBackend::record_error(std::string error) {
    std::lock_guard lock(state_mutex_);
    status_.errors.push_back(std::move(error));
    status_.input_available = false;
    status_.running = status_.output_available;
}

std::unique_ptr<MidiBackend> create_backend() {
    return std::make_unique<AlsaBackend>();
}

}  // namespace organizer::midi
