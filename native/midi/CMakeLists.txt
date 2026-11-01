cmake_minimum_required(VERSION 3.21)
project(organizer_midi_native LANGUAGES CXX)

find_package(Python REQUIRED COMPONENTS Interpreter Development.Module)
add_subdirectory(pybind11)

set(ORGANIZER_MIDI_SOURCES
    src/bindings.cpp
)

if(WIN32)
    list(APPEND ORGANIZER_MIDI_SOURCES src/windows/windows_backend.cpp)
elseif(APPLE)
    list(APPEND ORGANIZER_MIDI_SOURCES src/macos/coremidi_backend.cpp)
elseif(UNIX)
    find_package(PkgConfig REQUIRED)
    pkg_check_modules(ALSA REQUIRED IMPORTED_TARGET alsa)
    list(APPEND ORGANIZER_MIDI_SOURCES src/linux/alsa_backend.cpp)
else()
    message(FATAL_ERROR "No native MIDI backend is available for this platform")
endif()

pybind11_add_module(organizer_midi_native MODULE ${ORGANIZER_MIDI_SOURCES})
target_compile_features(organizer_midi_native PRIVATE cxx_std_20)
target_include_directories(organizer_midi_native PRIVATE include)

if(APPLE)
    find_library(COREMIDI_FRAMEWORK CoreMIDI REQUIRED)
    find_library(COREFOUNDATION_FRAMEWORK CoreFoundation REQUIRED)
    target_link_libraries(
        organizer_midi_native
        PRIVATE ${COREMIDI_FRAMEWORK} ${COREFOUNDATION_FRAMEWORK}
    )
elseif(UNIX AND NOT APPLE)
    target_link_libraries(organizer_midi_native PRIVATE PkgConfig::ALSA)
endif()

install(TARGETS organizer_midi_native LIBRARY DESTINATION . RUNTIME DESTINATION .)
