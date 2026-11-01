#include "organizer_midi/backend.hpp"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace py = pybind11;
using organizer::midi::BackendStatus;
using organizer::midi::MidiBackend;
using organizer::midi::MidiMessage;

PYBIND11_MODULE(organizer_midi_native, module) {
    module.doc() = "Native virtual MIDI device backend for ORGANizer";

    py::class_<BackendStatus>(module, "BackendStatus")
        .def_readonly("backend", &BackendStatus::backend)
        .def_readonly("initialized", &BackendStatus::initialized)
        .def_readonly("running", &BackendStatus::running)
        .def_readonly("input_available", &BackendStatus::input_available)
        .def_readonly("output_available", &BackendStatus::output_available)
        .def_readonly("errors", &BackendStatus::errors)
        .def_readonly("limitations", &BackendStatus::limitations);

    py::class_<MidiBackend, std::unique_ptr<MidiBackend>>(module, "MidiBackend")
        .def("start", &MidiBackend::start, py::call_guard<py::gil_scoped_release>())
        .def("stop", &MidiBackend::stop, py::call_guard<py::gil_scoped_release>())
        .def(
            "send",
            [](MidiBackend& backend, py::bytes bytes) {
                const std::string value = bytes;
                if (value.empty()) {
                    throw py::value_error("A MIDI message cannot be empty");
                }
                MidiMessage message;
                message.data.reserve(value.size());
                for (const unsigned char byte : value) {
                    message.data.push_back(byte);
                }
                py::gil_scoped_release release;
                backend.send(message);
            })
        .def(
            "receive",
            [](MidiBackend& backend) {
                std::vector<MidiMessage> messages;
                {
                    py::gil_scoped_release release;
                    messages = backend.receive();
                }
                py::list result;
                for (const auto& message : messages) {
                    const auto* data =
                        reinterpret_cast<const char*>(message.data.data());
                    result.append(py::make_tuple(
                        py::bytes(data, message.data.size()), message.timestamp));
                }
                return result;
            })
        .def_property_readonly("status", &MidiBackend::status)
        .def_property_readonly(
            "is_running",
            [](const MidiBackend& backend) { return backend.status().running; })
        .def_property_readonly(
            "input_available",
            [](const MidiBackend& backend) {
                return backend.status().input_available;
            })
        .def_property_readonly(
            "output_available",
            [](const MidiBackend& backend) {
                return backend.status().output_available;
            });

    module.def("create_backend", &organizer::midi::create_backend);
}
