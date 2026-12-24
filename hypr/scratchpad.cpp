#include <hyprland/src/plugins/PluginAPI.hpp>
#include <hyprland/src/desktop/state/FocusState.hpp>
#include <hyprland/src/managers/input/trackpad/gestures/SpecialWorkspaceGesture.hpp>
#include <hyprland/src/output/Monitor.hpp>
#include <hyprland/src/workspace/HLWorkspace.hpp>
#include <lua.hpp>
#include <memory>

namespace {
std::unique_ptr<CSpecialWorkspaceGesture> drag;
eTrackpadGestureDirection direction;

int start(lua_State* L) {
    drag.reset();
    const auto monitor = Desktop::focusState()->monitor();
    if (!monitor)
        return 0;

    const auto open = monitor->m_activeSpecialWorkspace;
    const bool down = lua_toboolean(L, 1);
    if (down == bool(open) || (open && open->addressableName() != "special:special"))
        return 0;

    if (open) {
        // The native gesture reverses begun() -> goal(). After a completed
        // drag both can be the visible endpoint. Restore the hidden endpoint
        // before begin() snapshots it; update() runs in this same input event.
        open->m_renderOffset->setValue({0.0, -monitor->m_size.y});
        open->m_alpha->setValue(0.F);
        monitor->m_specialFade->setValue(0.F);
        monitor->m_specialDim->setValue(0.F);
        monitor->m_specialBlur->setValue(0.F);
    }
    direction = down ? TRACKPAD_GESTURE_DIR_DOWN : TRACKPAD_GESTURE_DIR_UP;
    drag = std::make_unique<CSpecialWorkspaceGesture>("special");
    drag->begin({.direction = direction});
    return 0;
}

int update(lua_State* L) {
    if (drag) {
        IPointer::SSwipeUpdateEvent event{.fingers = 3, .delta = {0.0, luaL_checknumber(L, 1)}};
        drag->update({.swipe = &event, .direction = direction});
        const auto monitor = Desktop::focusState()->monitor();
        if (monitor && monitor->m_activeSpecialWorkspace) {
            lua_pushnumber(L, monitor->m_activeSpecialWorkspace->m_renderOffset->value().y);
            return 1;
        }
    }
    return 0;
}

int finish(lua_State* L) {
    if (drag && !lua_toboolean(L, 1))
        drag->end({.direction = direction});
    drag.reset(); // Destruction rolls back a cancelled native gesture.
    return 0;
}
}

APICALL EXPORT std::string PLUGIN_API_VERSION() {
    return HYPRLAND_API_VERSION;
}

APICALL EXPORT PLUGIN_DESCRIPTION_INFO PLUGIN_INIT(HANDLE handle) {
    if (std::string_view(__hyprland_api_get_hash()) != __hyprland_api_get_client_hash())
        throw std::runtime_error("Rebuild scratchpad against the running Hyprland version");
    if (!HyprlandAPI::addLuaFunction(handle, "scratchpad", "start", start) ||
        !HyprlandAPI::addLuaFunction(handle, "scratchpad", "update", update) ||
        !HyprlandAPI::addLuaFunction(handle, "scratchpad", "finish", finish))
        throw std::runtime_error("Could not register scratchpad gestures");
    return {"scratchpad", "Directional scratchpad drag", "jasper", "1.0"};
}

APICALL EXPORT void PLUGIN_EXIT() {
    drag.reset();
}
