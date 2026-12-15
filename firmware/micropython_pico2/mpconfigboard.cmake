# Pinned RP2350 Arm Secure profile; UART REPL with USB disabled.
set(PICO_BOARD pico2)
set(PICO_PLATFORM rp2350-arm-s)
set(MICROPY_FROZEN_MANIFEST ${CMAKE_CURRENT_LIST_DIR}/manifest.py)
add_compile_definitions(PICO_CXX_DISABLE_ALLOCATION_OVERRIDES=1)
cmake_language(DEFER CALL set_target_properties firmware PROPERTIES LINKER_LANGUAGE C)
cmake_language(DEFER CALL set_property TARGET firmware APPEND PROPERTY LINK_LIBRARIES m)
