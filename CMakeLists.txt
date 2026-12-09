cmake_minimum_required(VERSION 3.16)

project(segmented_cumulative_scan LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(SEGMENTED_SCAN_NATIVE "Optimize for the build machine architecture" ON)

find_package(Threads REQUIRED)
find_package(OpenMP QUIET)

add_library(segmented_scan SHARED src/c_api.cpp)
target_include_directories(segmented_scan PUBLIC
    $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
    $<INSTALL_INTERFACE:include>)
target_compile_options(segmented_scan PRIVATE
    -Wall -Wextra -Wpedantic -fno-fast-math)
if(SEGMENTED_SCAN_NATIVE)
    target_compile_options(segmented_scan PRIVATE -march=native)
endif()
target_link_libraries(segmented_scan PUBLIC Threads::Threads)

add_executable(test_segmented_scan tests/test_segmented_scan.cpp)
target_link_libraries(test_segmented_scan PRIVATE segmented_scan Threads::Threads)
target_compile_options(test_segmented_scan PRIVATE
    -Wall -Wextra -Wpedantic -fno-fast-math)
if(SEGMENTED_SCAN_NATIVE)
    target_compile_options(test_segmented_scan PRIVATE -march=native)
endif()
if(OpenMP_CXX_FOUND)
    target_link_libraries(test_segmented_scan PRIVATE OpenMP::OpenMP_CXX)
endif()

add_executable(bench_segmented_scan benchmarks/bench_segmented_scan.cpp)
target_link_libraries(bench_segmented_scan PRIVATE Threads::Threads)
target_compile_options(bench_segmented_scan PRIVATE
    -O3 -Wall -Wextra -Wpedantic -fno-fast-math)
if(SEGMENTED_SCAN_NATIVE)
    target_compile_options(bench_segmented_scan PRIVATE -march=native)
endif()
if(OpenMP_CXX_FOUND)
    target_link_libraries(bench_segmented_scan PRIVATE OpenMP::OpenMP_CXX)
endif()

enable_testing()
add_test(NAME segmented_scan_correctness COMMAND test_segmented_scan)
