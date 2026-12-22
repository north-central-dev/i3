/* SPDX-License-Identifier: MIT
 * Private X11 backend adapter, preloaded ONLY into the nested Weston process.
 * Weston 15 derives relative motion from core X11 coordinates but does not
 * implement host capture for Wayland pointer constraints. Use XI2 fractional
 * unaccelerated raw input during game capture, preserving the original desktop
 * motion path (including implicit button grabs and drag-and-drop).
 * Raw events exclude recentering; compensate core events only as a fallback
 * on host servers without XI 2.1.
 * No keyboard grab: host context-navigation shortcuts remain available.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <xcb/xcb.h>
#include <xcb/xinput.h>
#include <libweston/libweston.h>

static struct {
    struct weston_compositor *compositor;
    struct wl_event_source *timer;
    struct wl_listener destroy;
    xcb_connection_t *connection;
    xcb_window_t window;
    bool captured, compensate_warp, restore;
    unsigned int warp_sequence;
    int16_t center_x, center_y, warp_dx, warp_dy, adjust_dx, adjust_dy;
    int16_t host_x, host_y;
    bool xi_motion;
    uint8_t xi_opcode;
    double desktop_grab_until;
    double motion_gain, wheel_gain;
    double gain_checked;
    bool logging;
} capture;

/* Read the separate private-X11 observer. A stale/missing heartbeat must always
 * fail open, so a dead observer cannot leave the host pointer captured. */
static bool game_has_grab(void)
{
    const char *path = getenv("IN3_POINTER_GRAB_FILE");
    double timestamp = 0;
    int grabbed = 0;
    if (!path)
        return false;
    FILE *file = fopen(path, "r");
    if (!file)
        return false;
    int fields = fscanf(file, "%lf %d", &timestamp, &grabbed);
    fclose(file);
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    double age = now.tv_sec + now.tv_nsec / 1e9 - timestamp;
    return fields == 2 && grabbed == 1 && age >= 0 && age < .25;
}

/* Optional live sensitivity. Weston's nested X11 path uses integer coordinates
 * and a small fixed wheel step, so a plain desktop can feel slower and coarser
 * than a native one. The gains are re-read from a private file (never global
 * settings), so they can be tuned without restarting the context. */
static void read_gain(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    double current = now.tv_sec + now.tv_nsec / 1e9;
    if (current - capture.gain_checked < .5)
        return;
    capture.gain_checked = current;
    double motion = 1, wheel = 1;
    const char *path = getenv("IN3_POINTER_GAIN_FILE");
    FILE *file = path ? fopen(path, "r") : NULL;
    if (file) {
        int fields = fscanf(file, "%lf %lf", &motion, &wheel);
        fclose(file);
        if (fields < 1 || motion < .05 || motion > 20)
            motion = 1;
        if (fields < 2 || wheel < .05 || wheel > 20)
            wheel = 1;
    }
    if (capture.logging &&
        (motion != capture.motion_gain || wheel != capture.wheel_gain))
        weston_log("in3 pointer: sensitivity motion=%.2f wheel=%.2f\n", motion, wheel);
    capture.motion_gain = motion;
    capture.wheel_gain = wheel;
}

static void *symbol(const char *name)
{
    void *result = dlsym(RTLD_NEXT, name);
    if (!result)
        abort(); /* Never silently deliver recentering as camera movement. */
    return result;
}

static bool wants_capture(struct weston_pointer *pointer)
{
    struct weston_pointer_constraint *constraint;
    if (!pointer || !pointer->focus)
        return false;
    /* A desktop drag also holds an X11 grab and Xwayland can temporarily hide
     * its Wayland cursor. Never turn that implicit button grab into game capture.
     * An already captured game must keep working when firing/holding buttons. */
    if (!capture.captured && pointer->button_count)
        return false;
    if (!capture.captured && capture.desktop_grab_until) {
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC, &now);
        if (now.tv_sec + now.tv_nsec / 1e9 < capture.desktop_grab_until)
            return false;
    }
    /* Rootful Xwayland does not reliably translate an X11 game's grab into a
     * persistent Wayland constraint. CS2 can keep its X11 grab and hidden cursor
     * with no constraint at all. Relative input is already bound to the root
     * surface, so this state needs host capture too. update_capture additionally
     * requires a fresh, real private-X11 grab and host keyboard focus. */
    if (!pointer->sprite && pointer->focus_client &&
        !wl_list_empty(&pointer->focus_client->relative_pointer_resources))
        return true;
    wl_list_for_each(constraint, &pointer->focus->surface->pointer_constraints, link) {
        if (constraint->pointer != pointer || pointer->grab != &constraint->grab)
            continue;
        const char *type = wl_resource_get_class(constraint->resource);
        if (!strcmp(type, "zwp_locked_pointer_v1"))
            return true;
        /* Rootful Xwayland can use confinement + hidden cursor for raw input,
         * rather than requesting a locked pointer. Visible menus must not warp. */
        if (!strcmp(type, "zwp_confined_pointer_v1") && !pointer->sprite &&
            pointer->focus_client &&
            !wl_list_empty(&pointer->focus_client->relative_pointer_resources))
            return true;
    }
    return false;
}

static void release_capture(const char *reason)
{
    if (!capture.captured)
        return;
    capture.captured = false;
    capture.restore = true;
    xcb_void_cookie_t (*ungrab)(xcb_connection_t *, xcb_timestamp_t) =
        symbol("xcb_ungrab_pointer");
    ungrab(capture.connection, XCB_CURRENT_TIME);
    xcb_flush(capture.connection);
    weston_log("in3 pointer: released host capture (%s)\n", reason);
}

static void warp_to(int16_t x, int16_t y)
{
    if (capture.warp_sequence)
        return;
    xcb_query_pointer_reply_t *p = xcb_query_pointer_reply(capture.connection,
        xcb_query_pointer(capture.connection, capture.window), NULL);
    if (p && p->same_screen &&
        (p->win_x != x || p->win_y != y)) {
        capture.warp_dx = x - p->win_x;
        capture.warp_dy = y - p->win_y;
        /* A relative warp has a known displacement even if physical motion
         * arrives between QueryPointer and WarpPointer. An absolute warp does
         * not, making coalesced events impossible to compensate reliably. */
        capture.warp_sequence = xcb_warp_pointer(capture.connection, XCB_NONE,
            XCB_NONE, 0, 0, 0, 0, capture.warp_dx, capture.warp_dy).sequence;
        xcb_flush(capture.connection);
    }
    free(p);
}

static void recenter(void)
{
    /* Raw input is independent of cursor position. Do not make synchronous
     * QueryPointer/WarpPointer roundtrips for every physical mouse sample;
     * recenter only near an edge, with a quarter-window safety margin. */
    bool near_edge = abs(capture.host_x - capture.center_x) > capture.center_x / 2 ||
                     abs(capture.host_y - capture.center_y) > capture.center_y / 2;
    if (capture.captured && (!capture.xi_motion || near_edge))
        warp_to(capture.center_x, capture.center_y);
}

static void enable_precise_motion(void)
{
    const xcb_query_extension_reply_t *extension =
        xcb_get_extension_data(capture.connection, &xcb_input_id);
    if (!extension || !extension->present)
        return;
    xcb_input_xi_query_version_reply_t *version = xcb_input_xi_query_version_reply(
        capture.connection, xcb_input_xi_query_version(capture.connection, 2, 1), NULL);
    /* XI 2.0 does not deliver root raw events while a pointer grab is active.
     * XI 2.1 explicitly fixes that, which is essential for nested capture. */
    bool available = version && (version->major_version > 2 ||
                                 (version->major_version == 2 && version->minor_version >= 1));
    free(version);
    if (!available)
        return;
    struct {
        xcb_input_event_mask_t header;
        uint32_t bits;
    } mask = {{.deviceid = XCB_INPUT_DEVICE_ALL_MASTER, .mask_len = 1},
              XCB_INPUT_XI_EVENT_MASK_RAW_MOTION};
    xcb_screen_t *screen = xcb_setup_roots_iterator(xcb_get_setup(capture.connection)).data;
    xcb_generic_error_t *error = xcb_request_check(capture.connection,
        xcb_input_xi_select_events_checked(capture.connection, screen->root, 1, &mask.header));
    if (error) {
        free(error);
        return;
    }
    capture.xi_opcode = extension->major_opcode;
    capture.xi_motion = true;
    weston_log("in3 pointer: XI2 unaccelerated game input enabled; desktop motion unchanged\n");
}

static double fixed_delta(xcb_input_fp3232_t value)
{
    return value.integral + value.frac / 4294967296.0;
}

static void scale_motion(struct weston_pointer_motion_event *event)
{
    double gain = capture.motion_gain;
    if (gain == 1)
        return;
    if (event->mask & WESTON_POINTER_MOTION_REL) {
        event->rel.x *= gain;
        event->rel.y *= gain;
    }
    if (event->mask & WESTON_POINTER_MOTION_REL_UNACCEL) {
        event->rel_unaccel.x *= gain;
        event->rel_unaccel.y *= gain;
    }
}

static void raw_motion(xcb_input_raw_motion_event_t *raw,
                       struct weston_pointer_motion_event *motion)
{
    const uint32_t *mask = xcb_input_raw_button_press_valuator_mask(raw);
    const xcb_input_fp3232_t *values = xcb_input_raw_button_press_axisvalues(raw);
    const xcb_input_fp3232_t *unaccelerated = xcb_input_raw_button_press_axisvalues_raw(raw);
    *motion = (struct weston_pointer_motion_event){
        .mask = WESTON_POINTER_MOTION_REL | WESTON_POINTER_MOTION_REL_UNACCEL,
    };
    /* Values are packed by set bits, not indexed directly by axis number. */
    int index = 0;
    for (unsigned int axis = 0; axis < raw->valuators_len * 32u; axis++) {
        if (!(mask[axis / 32] & (1u << (axis % 32))))
            continue;
        if (axis == 0) {
            motion->rel.x = fixed_delta(values[index]);
            motion->rel_unaccel.x = fixed_delta(unaccelerated[index]);
        } else if (axis == 1) {
            motion->rel.y = fixed_delta(values[index]);
            motion->rel_unaccel.y = fixed_delta(unaccelerated[index]);
        }
        index++;
    }
}

static void precise_motion(xcb_ge_generic_event_t *event)
{
    if (!capture.compositor)
        return; /* Backend setup can poll X events before wet_module_init. */
    read_gain();
    struct weston_pointer_motion_event motion = {0};
    if (event->event_type == XCB_INPUT_RAW_MOTION) {
        if (!capture.captured)
            return; /* Root raw events from other contexts must never be forwarded. */
        raw_motion((void *)event, &motion);
        scale_motion(&motion);
        if (!motion.rel.x && !motion.rel.y &&
            !motion.rel_unaccel.x && !motion.rel_unaccel.y)
            return; /* A scroll-only raw motion is not camera movement. */
    } else {
        return;
    }
    void (*next)(struct weston_seat *, const struct timespec *,
                 struct weston_pointer_motion_event *) = symbol("notify_motion");
    void (*frame)(struct weston_seat *) = symbol("notify_pointer_frame");
    struct timespec time;
    weston_compositor_get_time(&time);
    struct weston_seat *seat;
    wl_list_for_each(seat, &capture.compositor->seat_list, link) {
        if (weston_seat_get_pointer(seat)) {
            next(seat, &time, &motion);
            frame(seat);
            break;
        }
    }
}

static int update_capture(void *unused)
{
    struct weston_seat *seat;
    struct weston_pointer *pointer = NULL;
    bool wanted = false;
    (void)unused;
    read_gain();
    wl_list_for_each(seat, &capture.compositor->seat_list, link) {
        pointer = weston_seat_get_pointer(seat);
        wanted |= wants_capture(pointer);
    }
    if (!capture.connection || !capture.window)
        goto done;
    if (!wanted && !capture.captured && !capture.restore)
        goto done;
    xcb_get_input_focus_reply_t *focus = xcb_get_input_focus_reply(capture.connection,
        xcb_get_input_focus(capture.connection), NULL);
    bool host_focused = focus && focus->focus == capture.window;
    wanted &= host_focused;
    free(focus);
    bool game_grabbed = game_has_grab();
    wanted = wanted && game_grabbed;
    if (!wanted) {
        release_capture(!host_focused ? "host focus changed" :
                        !game_grabbed ? "private grab ended or observer stale" :
                        "cursor visible or relative root input unavailable");
        /* Match Weston's logical pointer again for menus. Never warp another
         * context's mouse when the host has switched focus. */
        if (!host_focused)
            capture.restore = false;
        else if (capture.restore && !capture.warp_sequence && pointer) {
            warp_to(pointer->pos.c.x, pointer->pos.c.y);
            capture.restore = false;
        }
        goto done;
    }
    xcb_get_geometry_reply_t *geometry = xcb_get_geometry_reply(capture.connection,
        xcb_get_geometry(capture.connection, capture.window), NULL);
    if (!geometry) {
        release_capture("host geometry unavailable");
        goto done;
    }
    capture.center_x = geometry->width / 2;
    capture.center_y = geometry->height / 2;
    free(geometry);
    if (!capture.captured) {
        capture.restore = false;
        xcb_grab_pointer_reply_t *grab = xcb_grab_pointer_reply(capture.connection,
            xcb_grab_pointer(capture.connection, 0, capture.window,
                XCB_EVENT_MASK_BUTTON_PRESS | XCB_EVENT_MASK_BUTTON_RELEASE |
                XCB_EVENT_MASK_POINTER_MOTION | XCB_EVENT_MASK_ENTER_WINDOW |
                XCB_EVENT_MASK_LEAVE_WINDOW,
                XCB_GRAB_MODE_ASYNC, XCB_GRAB_MODE_ASYNC, capture.window,
                XCB_CURSOR_NONE, XCB_CURRENT_TIME), NULL);
        capture.captured = grab && grab->status == XCB_GRAB_STATUS_SUCCESS;
        free(grab);
        if (capture.captured) {
            weston_log("in3 pointer: captured host pointer for relative input\n");
            warp_to(capture.center_x, capture.center_y);
        }
    }
    recenter();
done:
    wl_event_source_timer_update(capture.timer, 8);
    return 0;
}

static xcb_generic_event_t *observe(xcb_connection_t *connection, xcb_generic_event_t *event)
{
    capture.compensate_warp = false;
    if (!event)
        return event;
    uint8_t type = event->response_type & 0x7f;
    if (!capture.captured && connection == capture.connection &&
        (type == XCB_BUTTON_PRESS || type == XCB_BUTTON_RELEASE)) {
        xcb_button_press_event_t *button = (void *)event;
        if (button->event == capture.window) {
            /* The private grab observer can still report the just-ended implicit
             * drag grab for one polling interval. Do not capture/recenter in that
             * transition, even if Xwayland temporarily leaves its cursor hidden. */
            struct timespec now;
            clock_gettime(CLOCK_MONOTONIC, &now);
            capture.desktop_grab_until = now.tv_sec + now.tv_nsec / 1e9 + .25;
        }
    }
    if (capture.xi_motion && connection == capture.connection && type == XCB_GE_GENERIC &&
        ((xcb_ge_generic_event_t *)event)->extension == capture.xi_opcode) {
        precise_motion((void *)event);
        free(event);
        return NULL;
    }
    if (capture.captured && connection == capture.connection &&
        (type == XCB_FOCUS_IN || type == XCB_FOCUS_OUT)) {
        xcb_focus_out_event_t *focus = (void *)event;
        /* GRAB notifications are not a context switch. Weston's X11 backend
         * treats a GRAB FocusOut as real keyboard focus loss and cancels the
         * Wayland pointer constraint, including while movement keys are held. */
        if (focus->event == capture.window && focus->mode == XCB_NOTIFY_MODE_GRAB) {
            free(event);
            return NULL;
        }
    }
    if (type == XCB_ENTER_NOTIFY || type == XCB_MOTION_NOTIFY) {
        xcb_motion_notify_event_t *motion = (void *)event;
        if (!capture.connection) {
            capture.connection = connection;
            capture.window = motion->event;
            enable_precise_motion();
        }
        if (connection == capture.connection && motion->event == capture.window) {
            capture.host_x = motion->event_x;
            capture.host_y = motion->event_y;
        }
        if (connection == capture.connection && motion->event == capture.window &&
            type == XCB_MOTION_NOTIFY) {
            /* A server event's sequence is the last processed request, not
             * necessarily the warp request itself. Keyboard traffic can advance
             * it. The first post-warp motion may also contain physical movement. */
            capture.compensate_warp = capture.warp_sequence &&
                (int32_t)(event->full_sequence - capture.warp_sequence) >= 0;
            if (capture.compensate_warp) {
                capture.adjust_dx = capture.warp_dx;
                capture.adjust_dy = capture.warp_dy;
                capture.warp_sequence = 0;
            } else if (capture.captured)
                recenter();
        } else if (connection == capture.connection && motion->event == capture.window &&
                   type == XCB_ENTER_NOTIFY && capture.warp_sequence &&
                   (int32_t)(event->full_sequence - capture.warp_sequence) >= 0) {
            /* EnterNotify rebases the backend directly. Its next delta no longer
             * includes this warp, so applying compensation again would reverse it. */
            capture.warp_sequence = 0;
        }
    } else if (type == XCB_FOCUS_OUT && connection == capture.connection) {
        xcb_focus_out_event_t *focus = (void *)event;
        if (focus->event == capture.window && focus->mode == XCB_NOTIFY_MODE_NORMAL)
            release_capture("host focus-out event");
    }
    return event;
}

#define EVENT_WRAPPER(name) \
    xcb_generic_event_t *name(xcb_connection_t *connection) \
    { \
        xcb_generic_event_t *(*next)(xcb_connection_t *) = symbol(#name); \
        xcb_generic_event_t *event, *observed; \
        do { \
            event = next(connection); \
            observed = observe(connection, event); \
        } while (event && !observed); \
        return observed; \
    }
EVENT_WRAPPER(xcb_poll_for_event)
EVENT_WRAPPER(xcb_poll_for_queued_event)
EVENT_WRAPPER(xcb_wait_for_event)

/* The backend ungrabs on every button release. Keep our game capture alive. */
xcb_void_cookie_t xcb_ungrab_pointer(xcb_connection_t *connection, xcb_timestamp_t time)
{
    if (capture.captured && connection == capture.connection)
        return xcb_no_operation(connection);
    xcb_void_cookie_t (*next)(xcb_connection_t *, xcb_timestamp_t) =
        symbol("xcb_ungrab_pointer");
    return next(connection, time);
}

static void compensate_motion(struct weston_pointer_motion_event *event, struct weston_coord delta)
{
    if (event->mask & WESTON_POINTER_MOTION_REL) {
        event->rel.x -= delta.x;
        event->rel.y -= delta.y;
    }
    if (event->mask & WESTON_POINTER_MOTION_REL_UNACCEL) {
        event->rel_unaccel.x -= delta.x;
        event->rel_unaccel.y -= delta.y;
    }
}

/* The X11 backend sends discrete wheel steps but omits axis_source. Clients
 * can consequently handle them as continuous scrolling (with accumulation or
 * smoothing), rather than independent wheel detents. Supply the source in the
 * same frame, before the axis, including when no game capture is active. */
void notify_axis(struct weston_seat *seat, const struct timespec *time,
                 struct weston_pointer_axis_event *event)
{
    void (*next)(struct weston_seat *, const struct timespec *,
                 struct weston_pointer_axis_event *) = symbol("notify_axis");
    read_gain();
    if (event->has_discrete) {
        void (*source)(struct weston_seat *, uint32_t) = symbol("notify_axis_source");
        source(seat, WL_POINTER_AXIS_SOURCE_WHEEL);
    }
    if (capture.wheel_gain != 1) {
        /* Weston sends a small fixed step per detent. Scale the continuous
         * amount always, and whole detents only, so discrete steps stay whole. */
        event->value *= capture.wheel_gain;
        if (event->has_discrete) {
            double discrete = event->discrete * capture.wheel_gain;
            if (discrete == (int)discrete && discrete >= -20 && discrete <= 20)
                event->discrete = (int)discrete;
        }
    }
    next(seat, time, event);
}

void notify_motion(struct weston_seat *seat, const struct timespec *time,
                   struct weston_pointer_motion_event *event)
{
    /* Only captured games replace core motion with XI2 raw input. Ordinary
     * desktops must keep the backend's original stream, whether a button is
     * held or not; core XGrabPointer does not deliver XI2 window motion. */
    if (capture.xi_motion && capture.captured)
        return;
    void (*next)(struct weston_seat *, const struct timespec *,
                 struct weston_pointer_motion_event *) = symbol("notify_motion");
    read_gain();
    if (capture.compensate_warp) {
        struct weston_output *output;
        wl_list_for_each(output, &seat->compositor->output_list, link) {
            struct weston_coord origin = weston_matrix_transform_coord(
                &output->inverse_matrix, weston_coord(0, 0));
            struct weston_coord shifted = weston_matrix_transform_coord(
                &output->inverse_matrix, weston_coord(capture.adjust_dx, capture.adjust_dy));
            compensate_motion(event, weston_coord_sub(shifted, origin));
            break; /* This adapter has exactly one X11 output. */
        }
    }
    scale_motion(event);
    next(seat, time, event);
}

/* XGrabPointer generates EnterNotify even when the cursor never physically
 * entered the window. Weston treats it as absolute positioning, including
 * during a Wayland lock, violating the game's locked/constrained position.
 * Let the backend rebase prev_pos, but preserve the locked logical
 * pointer position. This also protects against the host pointer-sync helper. */
void notify_pointer_focus(struct weston_seat *seat, struct weston_output *output,
                          struct weston_coord_global pos)
{
    void (*next)(struct weston_seat *, struct weston_output *, struct weston_coord_global) =
        symbol("notify_pointer_focus");
    if (!capture.captured)
        next(seat, output, pos);
}

/* The X11 backend cancels all pointer constraints on host focus-out. Restore
 * activation of the single root desktop when its keyboard focus comes back,
 * otherwise persistent game locks remain disabled until a new surface maps. */
void notify_keyboard_focus_in(struct weston_seat *seat, struct wl_array *keys,
                              enum weston_key_state_update state)
{
    void (*next)(struct weston_seat *, struct wl_array *, enum weston_key_state_update) =
        symbol("notify_keyboard_focus_in");
    next(seat, keys, state);
    struct weston_keyboard *keyboard = weston_seat_get_keyboard(seat);
    struct weston_view *view;
    if (!keyboard || !keyboard->focus)
        return;
    wl_list_for_each(view, &keyboard->focus->views, surface_link) {
        if (weston_view_is_mapped(view)) {
            weston_view_activate_input(view, seat, WESTON_ACTIVATE_FLAG_CLICKED);
            break;
        }
    }
}

static void destroyed(struct wl_listener *listener, void *data)
{
    (void)listener;
    (void)data;
    release_capture("compositor shutdown");
    wl_event_source_remove(capture.timer);
    wl_list_remove(&capture.destroy.link);
    capture.compositor = NULL;
}

WL_EXPORT int wet_module_init(struct weston_compositor *compositor, int *argc, char *argv[])
{
    (void)argc;
    (void)argv;
    capture.compositor = compositor;
    capture.logging = true; /* weston_log is only usable inside the compositor. */
    capture.timer = wl_event_loop_add_timer(wl_display_get_event_loop(compositor->wl_display),
                                            update_capture, NULL);
    if (!capture.timer)
        return -1;
    capture.destroy.notify = destroyed;
    wl_signal_add(&compositor->destroy_signal, &capture.destroy);
    wl_event_source_timer_update(capture.timer, 8);
    weston_log("in3 pointer: X11 relative capture adapter ready\n");
    return 0;
}
