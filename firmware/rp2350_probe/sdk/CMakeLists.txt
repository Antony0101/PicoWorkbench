cmake_minimum_required(VERSION 3.25)
include("${PICO_SDK_PATH}/external/pico_sdk_import.cmake")
project(rp2350_startup_probe C CXX ASM)
set(CMAKE_C_STANDARD 11)
pico_sdk_init()
if(NOT PICO_SDK_VERSION_STRING STREQUAL "2.2.0" OR
   NOT PICO_BOARD STREQUAL "pico2" OR NOT PICO_PLATFORM STREQUAL "rp2350-arm-s")
    message(FATAL_ERROR "Probe requires SDK 2.2.0, pico2, rp2350-arm-s")
endif()

# These are ELF/disassembly fixtures, never booted in PicoWorkbench. Picotool
# postprocessing and UF2 generation are intentionally outside this CPU gate.
foreach(name startup_flash startup_ram startup_mmio)
    add_executable(${name} main.c)
    target_link_libraries(${name} pico_stdlib)
    pico_enable_stdio_uart(${name} 0)
    pico_enable_stdio_usb(${name} 0)
    target_link_options(${name} PRIVATE "-Wl,-Map=${CMAKE_CURRENT_BINARY_DIR}/${name}.map")
endforeach()
pico_set_binary_type(startup_ram no_flash)
pico_set_binary_type(startup_mmio no_flash)
target_compile_definitions(startup_mmio PRIVATE PICO_USE_GPIO_COPROCESSOR=0)
pico_set_double_implementation(startup_mmio compiler)
