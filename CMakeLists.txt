cmake_minimum_required(VERSION 3.24)
project(aiolibdatachannel LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

# --- libdatachannel configuration -------------------------------------------
# Build libdatachannel as a static library linked directly into the nanobind
# extension along with usrsctp and libjuice. The release workflow bundles
# the shared OpenSSL libraries when repairing wheels.
set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)
set(NO_EXAMPLES ON CACHE BOOL "" FORCE)
set(NO_TESTS ON CACHE BOOL "" FORCE)
set(NO_WEBSOCKET ON CACHE BOOL "" FORCE)
set(NO_MEDIA ON CACHE BOOL "" FORCE)
set(PREFER_SYSTEM_LIB OFF CACHE BOOL "" FORCE)
set(USE_NICE OFF CACHE BOOL "" FORCE)

# Default TLS backend: OpenSSL. Override with -DUSE_MBEDTLS=ON or -DUSE_GNUTLS=ON.
if(NOT DEFINED USE_MBEDTLS AND NOT DEFINED USE_GNUTLS)
    set(USE_MBEDTLS OFF CACHE BOOL "" FORCE)
    set(USE_GNUTLS OFF CACHE BOOL "" FORCE)
endif()

# EXCLUDE_FROM_ALL keeps libdatachannel's install rules (static libraries,
# headers, CMake config) out of the wheel; only _native is installed.
add_subdirectory(vendor/libdatachannel EXCLUDE_FROM_ALL)

# --- nanobind extension -----------------------------------------------------
# scikit-build-core runs this file inside a build-isolation venv that has
# ``nanobind`` installed (per [build-system].requires in pyproject.toml),
# but doesn't automatically add nanobind's CMake config dir to
# CMAKE_PREFIX_PATH. Canonical workaround: ask the wheel where its
# CMake package lives via ``python -m nanobind --cmake_dir``.
find_package(Python 3.10 COMPONENTS Interpreter Development.Module REQUIRED)

execute_process(
    COMMAND "${Python_EXECUTABLE}" -m nanobind --cmake_dir
    OUTPUT_STRIP_TRAILING_WHITESPACE
    OUTPUT_VARIABLE NB_DIR
    RESULT_VARIABLE NB_DIR_RESULT
)
if(NOT NB_DIR_RESULT EQUAL 0)
    message(FATAL_ERROR
        "Could not locate nanobind's CMake package via "
        "'${Python_EXECUTABLE} -m nanobind --cmake_dir'. Is nanobind "
        "installed in this Python environment?")
endif()
list(APPEND CMAKE_PREFIX_PATH "${NB_DIR}")
find_package(nanobind CONFIG REQUIRED)

nanobind_add_module(
    _native
    src/_aiolibdatachannel/bindings.cpp
    src/_aiolibdatachannel/peer_connection.cpp
    src/_aiolibdatachannel/data_channel.cpp
)
# Require C++20 only for our binding. Dependencies select their own standards.
target_compile_features(_native PRIVATE cxx_std_20)

# The nanobind module calls libdatachannel's C API (rtc/rtc.h). Linking
# the static ``datachannel`` target drags in libdatachannel + static deps.
target_link_libraries(_native PRIVATE datachannel)
if(NOT USE_MBEDTLS AND NOT USE_GNUTLS)
    find_package(OpenSSL REQUIRED COMPONENTS Crypto)
    target_link_libraries(_native PRIVATE OpenSSL::Crypto)
    target_compile_definitions(_native PRIVATE AIOLIB_USE_OPENSSL=1)
endif()
target_include_directories(_native PRIVATE vendor/libdatachannel/include)

# Place the built extension at aiolibdatachannel/_native.<abi>.so inside
# the wheel so ``from aiolibdatachannel import _native`` resolves without
# any sys.path gymnastics.
install(TARGETS _native LIBRARY DESTINATION aiolibdatachannel)
