#pragma once
// Offline benchmark, no ReShade host or logger.
namespace reshade {
namespace internal {
inline HMODULE get_reshade_module_handle() { return nullptr; }
} // namespace internal
namespace log {
enum class level { info, warning, debug, error };
inline void message(level, const char *) {}
} // namespace log
} // namespace reshade
