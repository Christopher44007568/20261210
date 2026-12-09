cmake_minimum_required(VERSION 3.16)
project(orderstat CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

find_package(Threads REQUIRED)

add_library(orderstat INTERFACE)
target_include_directories(orderstat INTERFACE
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>)
target_link_libraries(orderstat INTERFACE Threads::Threads)

add_executable(test_correctness tests/test_correctness.cpp)
target_link_libraries(test_correctness PRIVATE orderstat)

add_executable(benchmark bench/benchmark.cpp)
target_link_libraries(benchmark PRIVATE orderstat)

if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  foreach(t test_correctness benchmark)
    target_compile_options(${t} PRIVATE -Wall -Wextra)
  endforeach()
endif()

enable_testing()
add_test(NAME correctness COMMAND test_correctness)
