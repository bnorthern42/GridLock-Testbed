# GridLock Feature Testbed: Top-Level CMake Build Definition
# Builds all core C (c99/c11/c17/optional c23), C++ (11/17/20/23), optional Fortran,
# host-architecture assembly, refactor/diagnostics, and C/C++/Fortran/ASM HPC targets
# with debug symbols forced (-g -O0) and compile_commands.json exported for clangd.
cmake_minimum_required(VERSION 3.20)
project(gridlock_testbed LANGUAGES C CXX ASM)

set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
set(CMAKE_ARCHIVE_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/lib")

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Debug CACHE STRING "Build type" FORCE)
endif()

option(ENABLE_CALIPER "Link Caliper profiling hooks when available" OFF)

include(CheckCCompilerFlag)
include(CheckLanguage)

# Force debug symbols and -O0 across all targets
set(DEBUG_FLAGS -g -O0)

# ---------------------------------------------------------------------------
# Base C Targets (c99, c11, c17, optional c23)
# ---------------------------------------------------------------------------
add_executable(c99_demo c/c99/main.c)
target_compile_options(c99_demo PRIVATE -std=c99 ${DEBUG_FLAGS} -Wall -Wextra)

add_executable(c11_demo c/c11/main.c)
target_compile_options(c11_demo PRIVATE -std=c11 ${DEBUG_FLAGS} -Wall -Wextra)

add_executable(c17_demo c/c17/main.c)
target_compile_options(c17_demo PRIVATE -std=c17 ${DEBUG_FLAGS} -Wall -Wextra)
target_link_libraries(c17_demo PRIVATE m)

add_executable(c17_diagnostics_demo c/c17/diagnostics_demo.c)
target_compile_options(c17_diagnostics_demo PRIVATE -std=c17 ${DEBUG_FLAGS} -Wall -Wextra)

add_executable(c17_conflict_demo c/c17/conflict_demo.c)
target_compile_options(c17_conflict_demo PRIVATE -std=c17 ${DEBUG_FLAGS} -Wall -Wextra)

check_c_compiler_flag("-std=c23" COMPILER_HAS_C23)
check_c_compiler_flag("-std=c2x" COMPILER_HAS_C2X)
if(COMPILER_HAS_C23)
    add_executable(c23_demo c/c23/main.c)
    target_compile_options(c23_demo PRIVATE -std=c23 ${DEBUG_FLAGS} -Wall -Wextra)
elseif(COMPILER_HAS_C2X)
    add_executable(c23_demo c/c23/main.c)
    target_compile_options(c23_demo PRIVATE -std=c2x ${DEBUG_FLAGS} -Wall -Wextra)
else()
    message(STATUS "Skipping c23_demo: C compiler lacks -std=c23 and -std=c2x")
endif()

# ---------------------------------------------------------------------------
# Base C++ Targets (cpp11, cpp17, cpp20, cpp23)
# ---------------------------------------------------------------------------
add_executable(cpp11_demo cpp/cpp11/main.cpp)
target_compile_options(cpp11_demo PRIVATE -std=c++11 ${DEBUG_FLAGS} -Wall -Wextra)

add_executable(cpp17_demo cpp/cpp17/main.cpp)
target_compile_options(cpp17_demo PRIVATE -std=c++17 ${DEBUG_FLAGS} -Wall -Wextra)

add_executable(cpp20_demo cpp/cpp20/main.cpp)
target_compile_options(cpp20_demo PRIVATE -std=c++20 ${DEBUG_FLAGS} -Wall -Wextra)

add_executable(cpp23_demo cpp/cpp23/main.cpp)
target_compile_options(cpp23_demo PRIVATE -std=c++23 ${DEBUG_FLAGS} -Wall -Wextra)
target_link_libraries(cpp23_demo PRIVATE m)

# ---------------------------------------------------------------------------
# Refactor and Diagnostics Fixtures
# ---------------------------------------------------------------------------
add_executable(refactor_demo
    refactor/flux_solver.cpp
    refactor/main.cpp
)
target_compile_options(refactor_demo PRIVATE -std=c++17 ${DEBUG_FLAGS} -Wall -Wextra)

add_executable(refactor_clean_cpp refactor/clean_sample.cpp)
target_compile_options(refactor_clean_cpp PRIVATE -std=c++17 ${DEBUG_FLAGS} -Wall -Wextra)

add_executable(refactor_warnings_cpp refactor/warnings_sample.cpp)
target_compile_options(refactor_warnings_cpp PRIVATE -std=c++17 ${DEBUG_FLAGS} -Wall -Wextra)

# ---------------------------------------------------------------------------
# Host-Architecture Assembly Targets
# ---------------------------------------------------------------------------
if(CMAKE_SYSTEM_PROCESSOR MATCHES "^(x86_64|AMD64|amd64)$")
    add_executable(asm_host_demo asm/x86_64/driver.c asm/x86_64/simd_demo.s)
    target_compile_options(asm_host_demo PRIVATE ${DEBUG_FLAGS})
    set(HPC_ASM_KERNEL hpc/asm/simd_kernel_x86_64.s)
elseif(CMAKE_SYSTEM_PROCESSOR MATCHES "^(aarch64|arm64|ARM64)$")
    add_executable(asm_host_demo asm/aarch64/driver.c asm/aarch64/neon_demo.s)
    target_compile_options(asm_host_demo PRIVATE ${DEBUG_FLAGS})
    set(HPC_ASM_KERNEL hpc/asm/simd_kernel_aarch64.s)
elseif(CMAKE_SYSTEM_PROCESSOR MATCHES "^riscv64$")
    add_library(asm_rv64_stub OBJECT asm/riscv64/rv64_stub.s)
    target_compile_options(asm_rv64_stub PRIVATE ${DEBUG_FLAGS})
else()
    message(STATUS "No host-arch assembly fixture for ${CMAKE_SYSTEM_PROCESSOR}")
endif()

# ---------------------------------------------------------------------------
# Optional Fortran, MPI, OpenMP, Threads, and Caliper Detection
# ---------------------------------------------------------------------------
check_language(Fortran)
if(CMAKE_Fortran_COMPILER)
    enable_language(Fortran)
    set(HAVE_FORTRAN TRUE)
else()
    set(HAVE_FORTRAN FALSE)
    message(STATUS "Fortran compiler not found; skipping Fortran targets")
endif()

find_package(Threads REQUIRED)
find_package(OpenMP QUIET)
find_package(MPI QUIET)

set(HAVE_CALIPER FALSE)
if(ENABLE_CALIPER)
    find_package(PkgConfig QUIET)
    if(PkgConfig_FOUND)
        pkg_check_modules(CALIPER QUIET caliper)
        if(CALIPER_FOUND)
            set(HAVE_CALIPER TRUE)
        endif()
    endif()
    if(NOT HAVE_CALIPER)
        find_path(CALIPER_FALLBACK_INCLUDE_DIR NAMES caliper/cali.h
            PATHS /usr/local/include /usr/include)
        find_library(CALIPER_FALLBACK_LIBRARY NAMES caliper
            PATHS /usr/local/lib64 /usr/local/lib /usr/lib64 /usr/lib)
        if(CALIPER_FALLBACK_INCLUDE_DIR AND CALIPER_FALLBACK_LIBRARY)
            set(CALIPER_INCLUDE_DIRS "${CALIPER_FALLBACK_INCLUDE_DIR}")
            set(CALIPER_LIBRARIES "${CALIPER_FALLBACK_LIBRARY}")
            get_filename_component(CALIPER_LIBRARY_DIRS "${CALIPER_FALLBACK_LIBRARY}" DIRECTORY)
            set(HAVE_CALIPER TRUE)
        endif()
    endif()
    if(HAVE_CALIPER)
        message(STATUS "Caliper enabled: includes=${CALIPER_INCLUDE_DIRS} libs=${CALIPER_LIBRARIES}")
    else()
        message(STATUS "ENABLE_CALIPER=ON requested, but libcaliper was not found; building no-op hooks")
    endif()
endif()

# ---------------------------------------------------------------------------
# Base Fortran and Refactor Fortran Targets
# ---------------------------------------------------------------------------
if(HAVE_FORTRAN)
    add_executable(fortran_demo fortran/stencil_mod.f90 fortran/main.f90)
    target_compile_options(fortran_demo PRIVATE ${DEBUG_FLAGS} -Wall)

    add_executable(refactor_clean_f90 refactor/clean_sample.f90)
    target_compile_options(refactor_clean_f90 PRIVATE ${DEBUG_FLAGS} -Wall)

    add_executable(refactor_warnings_f90 refactor/warnings_sample.f90)
    target_compile_options(refactor_warnings_f90 PRIVATE ${DEBUG_FLAGS} -Wall)
endif()

# ---------------------------------------------------------------------------
# HPC C Targets
# ---------------------------------------------------------------------------
add_executable(hpc_c_pthreads hpc/c/pthreads_demo.c)
target_compile_options(hpc_c_pthreads PRIVATE -std=c17 ${DEBUG_FLAGS} -Wall -Wextra)
target_link_libraries(hpc_c_pthreads PRIVATE Threads::Threads)

add_executable(hpc_c_caliper_matmul hpc/c/caliper_matmul.c)
target_compile_options(hpc_c_caliper_matmul PRIVATE -std=c17 ${DEBUG_FLAGS} -Wall -Wextra)
if(HAVE_CALIPER)
    target_compile_definitions(hpc_c_caliper_matmul PRIVATE USE_CALIPER)
    target_include_directories(hpc_c_caliper_matmul PRIVATE ${CALIPER_INCLUDE_DIRS})
    if(CALIPER_LIBRARY_DIRS)
        target_link_directories(hpc_c_caliper_matmul PRIVATE ${CALIPER_LIBRARY_DIRS})
        set_target_properties(hpc_c_caliper_matmul PROPERTIES
            BUILD_RPATH "${CALIPER_LIBRARY_DIRS}")
    endif()
    target_link_libraries(hpc_c_caliper_matmul PRIVATE ${CALIPER_LIBRARIES})
endif()

if(OpenMP_C_FOUND)
    add_executable(hpc_c_omp_parallel hpc/c/omp_parallel.c)
    target_compile_options(hpc_c_omp_parallel PRIVATE -std=c17 ${DEBUG_FLAGS} -Wall -Wextra)
    target_link_libraries(hpc_c_omp_parallel PRIVATE OpenMP::OpenMP_C)

    if(DEFINED HPC_ASM_KERNEL)
        add_executable(hpc_asm_parallel hpc/asm/parallel_asm_driver.c ${HPC_ASM_KERNEL})
        target_compile_options(hpc_asm_parallel PRIVATE ${DEBUG_FLAGS})
        target_link_libraries(hpc_asm_parallel PRIVATE OpenMP::OpenMP_C)
    endif()
endif()

if(MPI_C_FOUND)
    add_executable(hpc_c_mpi_halo hpc/c/mpi_halo.c)
    target_compile_options(hpc_c_mpi_halo PRIVATE -std=c17 ${DEBUG_FLAGS} -Wall -Wextra)
    target_link_libraries(hpc_c_mpi_halo PRIVATE MPI::MPI_C m)

    if(OpenMP_C_FOUND)
        add_executable(hpc_c_hybrid_stencil hpc/c/hybrid_stencil.c)
        target_compile_options(hpc_c_hybrid_stencil PRIVATE -std=c17 ${DEBUG_FLAGS} -Wall -Wextra)
        target_link_libraries(hpc_c_hybrid_stencil PRIVATE MPI::MPI_C OpenMP::OpenMP_C)
    endif()
endif()

# ---------------------------------------------------------------------------
# HPC C++ Targets
# ---------------------------------------------------------------------------
add_executable(hpc_cpp_threads hpc/cpp/threads_demo.cpp)
target_compile_options(hpc_cpp_threads PRIVATE -std=c++17 ${DEBUG_FLAGS} -Wall -Wextra)
target_link_libraries(hpc_cpp_threads PRIVATE Threads::Threads)

add_executable(hpc_cpp_caliper_matmul hpc/cpp/caliper_matmul.cpp)
target_compile_options(hpc_cpp_caliper_matmul PRIVATE -std=c++17 ${DEBUG_FLAGS} -Wall -Wextra)
if(HAVE_CALIPER)
    target_compile_definitions(hpc_cpp_caliper_matmul PRIVATE USE_CALIPER)
    target_include_directories(hpc_cpp_caliper_matmul PRIVATE ${CALIPER_INCLUDE_DIRS})
    if(CALIPER_LIBRARY_DIRS)
        target_link_directories(hpc_cpp_caliper_matmul PRIVATE ${CALIPER_LIBRARY_DIRS})
        set_target_properties(hpc_cpp_caliper_matmul PROPERTIES
            BUILD_RPATH "${CALIPER_LIBRARY_DIRS}")
    endif()
    target_link_libraries(hpc_cpp_caliper_matmul PRIVATE ${CALIPER_LIBRARIES})
endif()

if(OpenMP_CXX_FOUND)
    add_executable(hpc_cpp_omp_parallel hpc/cpp/omp_parallel.cpp)
    target_compile_options(hpc_cpp_omp_parallel PRIVATE -std=c++17 ${DEBUG_FLAGS} -Wall -Wextra)
    target_link_libraries(hpc_cpp_omp_parallel PRIVATE OpenMP::OpenMP_CXX)
endif()

if(MPI_CXX_FOUND)
    add_executable(hpc_cpp_mpi_halo hpc/cpp/mpi_halo.cpp)
    target_compile_options(hpc_cpp_mpi_halo PRIVATE -std=c++17 ${DEBUG_FLAGS} -Wall -Wextra)
    target_link_libraries(hpc_cpp_mpi_halo PRIVATE MPI::MPI_CXX)

    if(OpenMP_CXX_FOUND)
        add_executable(hpc_cpp_hybrid_stencil hpc/cpp/hybrid_stencil.cpp)
        target_compile_options(hpc_cpp_hybrid_stencil PRIVATE -std=c++17 ${DEBUG_FLAGS} -Wall -Wextra)
        target_link_libraries(hpc_cpp_hybrid_stencil PRIVATE MPI::MPI_CXX OpenMP::OpenMP_CXX)
    endif()
endif()

# ---------------------------------------------------------------------------
# HPC Fortran Targets
# ---------------------------------------------------------------------------
if(HAVE_FORTRAN)
    add_executable(hpc_fortran_pthreads
        hpc/fortran/pthreads_demo.f90
        hpc/fortran/pthreads_bridge.c
    )
    target_compile_options(hpc_fortran_pthreads PRIVATE ${DEBUG_FLAGS})
    target_link_libraries(hpc_fortran_pthreads PRIVATE Threads::Threads)

    add_executable(hpc_fortran_caliper hpc/fortran/caliper_stencil.F90)
    target_compile_options(hpc_fortran_caliper PRIVATE ${DEBUG_FLAGS} -Wall)

    if(OpenMP_Fortran_FOUND)
        add_executable(hpc_fortran_omp_parallel hpc/fortran/omp_parallel.f90)
        target_compile_options(hpc_fortran_omp_parallel PRIVATE ${DEBUG_FLAGS} -Wall)
        target_link_libraries(hpc_fortran_omp_parallel PRIVATE OpenMP::OpenMP_Fortran)
    endif()

    if(MPI_Fortran_FOUND)
        add_executable(hpc_fortran_mpi_halo hpc/fortran/mpi_halo.f90)
        target_compile_options(hpc_fortran_mpi_halo PRIVATE ${DEBUG_FLAGS} -Wall)
        target_link_libraries(hpc_fortran_mpi_halo PRIVATE MPI::MPI_Fortran)

        if(OpenMP_Fortran_FOUND)
            add_executable(hpc_fortran_hybrid_stencil hpc/fortran/hybrid_stencil.f90)
            target_compile_options(hpc_fortran_hybrid_stencil PRIVATE ${DEBUG_FLAGS} -Wall)
            target_link_libraries(hpc_fortran_hybrid_stencil PRIVATE MPI::MPI_Fortran OpenMP::OpenMP_Fortran)
        endif()
    endif()
endif()
