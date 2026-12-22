house_cxx_add_module_test(pico_bno085 driver
    SOURCES bno085_test.cpp hub_silence_test.cpp
    LIBRARIES sh2::testing
)
