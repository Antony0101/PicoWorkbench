cmake_minimum_required(VERSION 3.25)
project(rp2040_sim VERSION 0.1.0 LANGUAGES C)
set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
find_package(Python3 REQUIRED COMPONENTS Interpreter)
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
    bindings/backend.py bindings/unicorn/mclass_state.c
    bindings/unicorn/fp_permission.c bindings/unicorn/ppb_permission.c
    bindings/unicorn/security_lookup.c
    bindings/unicorn/bus_permission.c engine/include/rp2350_access.h
    engine/include/mclass_backend.h)
execute_process(COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/bindings/backend.py"
    --cmake-output "${CMAKE_CURRENT_BINARY_DIR}/private-backend.cmake"
    COMMAND_ERROR_IS_FATAL ANY)
include("${CMAKE_CURRENT_BINARY_DIR}/private-backend.cmake")
add_library(picoworkbench_unicorn STATIC IMPORTED)
set_target_properties(picoworkbench_unicorn PROPERTIES
    IMPORTED_LOCATION "${PICOWORKBENCH_BACKEND_ARCHIVE}"
    INTERFACE_INCLUDE_DIRECTORIES "${PICOWORKBENCH_BACKEND_INCLUDE}")
add_library(rp2040_sim SHARED
    engine/src/sim.c
    engine/src/target.c
    engine/src/backend.c
    engine/src/m33.c
    engine/src/rp2350.c
    engine/src/rp2350_image.c
    engine/src/sha256.c
    engine/src/rp2350_pwm.c
    engine/src/rp2350_adc.c
    engine/src/coproc.c
    engine/src/cpu.c
    engine/src/bus.c
    engine/src/scheduler.c
    engine/src/gpio.c
    engine/src/peripherals.c
    engine/src/pio.c
    engine/src/dma.c
    engine/src/multicore.c
    engine/src/system.c
    engine/src/bootrom.c)
target_sources(rp2040_sim PRIVATE engine/src/image.c engine/src/flash.c engine/src/rtc.c)
target_include_directories(rp2040_sim PUBLIC engine/include)
target_link_libraries(rp2040_sim PRIVATE picoworkbench_unicorn m pthread)
target_compile_definitions(rp2040_sim PRIVATE "PICOWORKBENCH_BACKEND_ID=\"${PICOWORKBENCH_BACKEND_IDENTITY}\"")
target_link_options(rp2040_sim PRIVATE -Wl,--exclude-libs,ALL -Wl,-Bsymbolic)
target_compile_options(rp2040_sim PRIVATE -Wall -Wextra -Werror)
option(SIM_SANITIZE "Enable address and undefined behavior sanitizers" OFF)
if(SIM_SANITIZE)
    target_compile_options(rp2040_sim PRIVATE -fsanitize=address,undefined -fno-omit-frame-pointer)
    target_link_options(rp2040_sim PUBLIC -fsanitize=address,undefined)
endif()
enable_testing()
add_executable(engine_test engine/tests/test_engine.c)
target_link_libraries(engine_test PRIVATE rp2040_sim)
target_compile_options(engine_test PRIVATE -Wall -Wextra -Werror -UNDEBUG)
add_test(NAME engine_contract COMMAND engine_test)
