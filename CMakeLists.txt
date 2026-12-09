cmake_minimum_required(VERSION 3.16)
project(conv2d_kernel LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()

set(CONV2D_CORE_SOURCES
    src/conv2d.cpp
    src/kernel_avx2.cpp
    src/kernel_avx512.cpp)

set_source_files_properties(src/kernel_avx2.cpp PROPERTIES
    COMPILE_OPTIONS "-mavx2;-mfma")
set_source_files_properties(src/kernel_avx512.cpp PROPERTIES
    COMPILE_OPTIONS "-mavx512f;-mavx512dq;-mfma")

add_library(conv2d SHARED ${CONV2D_CORE_SOURCES})
target_include_directories(conv2d PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
    ${CMAKE_CURRENT_SOURCE_DIR}/src)
find_package(Threads REQUIRED)
target_link_libraries(conv2d PUBLIC Threads::Threads)

add_library(conv2d_static STATIC ${CONV2D_CORE_SOURCES})
target_include_directories(conv2d_static PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
    ${CMAKE_CURRENT_SOURCE_DIR}/src)
target_compile_options(conv2d_static PRIVATE -O3 -Wall -Wextra
    -Wno-unused-parameter)
target_link_libraries(conv2d_static PUBLIC Threads::Threads)

add_executable(conv2d_acceptance tests/acceptance.cpp)
target_link_libraries(conv2d_acceptance PRIVATE conv2d_static Threads::Threads)

add_executable(conv2d_bench tests/bench.cpp)
target_link_libraries(conv2d_bench PRIVATE conv2d_static Threads::Threads)

enable_testing()
add_test(NAME acceptance COMMAND conv2d_acceptance)
add_test(NAME bench_gate COMMAND conv2d_bench)
