#pragma once

#include "organizer_midi/backend.hpp"

#include <deque>
#include <mutex>
#include <utility>
#include <vector>

namespace organizer::midi {

class MessageQueue {
public:
    void push(MidiMessage message) {
        std::lock_guard lock(mutex_);
        messages_.push_back(std::move(message));
    }

    std::vector<MidiMessage> drain() {
        std::vector<MidiMessage> result;
        std::lock_guard lock(mutex_);
        result.reserve(messages_.size());
        while (!messages_.empty()) {
            result.push_back(std::move(messages_.front()));
            messages_.pop_front();
        }
        return result;
    }

    void clear() {
        std::lock_guard lock(mutex_);
        messages_.clear();
    }

private:
    std::mutex mutex_;
    std::deque<MidiMessage> messages_;
};

}  // namespace organizer::midi
