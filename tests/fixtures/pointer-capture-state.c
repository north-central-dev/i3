/* Deterministic regression: entering the host capture must not move a locked
 * logical pointer outside a game's tiny confinement region. */
#include <assert.h>
#include <sys/socket.h>
#include <unistd.h>
#include "../../desktop/weston-pointer-capture.c"

static int wheel_sources, wheel_steps;
static bool source_before_axis;
static int motion_events, motion_frames;
static struct weston_pointer_motion_event delivered_motion;

static void precise_grab_motion(struct weston_pointer_grab *grab, const struct timespec *time,
                                struct weston_pointer_motion_event *event)
{
    (void)grab;
    (void)time;
    delivered_motion = *event;
    motion_events++;
}

static void precise_grab_frame(struct weston_pointer_grab *grab)
{
    (void)grab;
    motion_frames++;
}

static int idle(void *unused)
{
    (void)unused;
    return 0;
}

static void axis_source(struct weston_pointer_grab *grab, enum wl_pointer_axis_source source)
{
    (void)grab;
    assert(source == WL_POINTER_AXIS_SOURCE_WHEEL);
    wheel_sources++;
    source_before_axis = true;
}

static void axis(struct weston_pointer_grab *grab, const struct timespec *time,
                 struct weston_pointer_axis_event *event)
{
    (void)grab;
    (void)time;
    if (event->has_discrete) {
        assert(source_before_axis);
        assert(event->value == event->discrete * 10);
        wheel_steps += event->discrete;
    } else {
        assert(!source_before_axis);
    }
    source_before_axis = false;
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    struct wl_display *display = wl_display_create();
    int sockets[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, sockets) == 0);
    struct wl_client *client = wl_client_create(display, sockets[0]);
    const struct wl_interface locked = {.name = "zwp_locked_pointer_v1", .version = 1};
    struct weston_surface surface = {0};
    struct weston_view view = {.surface = &surface};
    struct weston_pointer pointer = {.focus = &view, .pos.c = {.x = 10, .y = 10}};
    struct weston_seat seat = {.pointer_state = &pointer};
    struct weston_pointer_constraint constraint = {.pointer = &pointer};
    constraint.resource = wl_resource_create(client, &locked, 1, 0);
    assert(constraint.resource);
    wl_list_init(&surface.pointer_constraints);
    wl_list_insert(&surface.pointer_constraints, &constraint.link);
    pointer.grab = &constraint.grab;
    assert(wants_capture(&pointer));
    capture.captured = true;
    capture.connection = (xcb_connection_t *)&seat; /* Identity only; never queried. */
    capture.window = 42;
    xcb_focus_out_event_t *focus = calloc(1, sizeof(xcb_generic_event_t));
    focus->response_type = XCB_FOCUS_OUT;
    focus->event = capture.window;
    focus->mode = XCB_NOTIFY_MODE_GRAB;
    assert(observe(capture.connection, (xcb_generic_event_t *)focus) == NULL);
    assert(capture.captured && wants_capture(&pointer));
    /* Host center differs from the locked position. Calling libweston's real
     * absolute focus handler here would move the locked logical pointer. */
    notify_pointer_focus(&seat, NULL, (struct weston_coord_global){.c = {.x = 500, .y = 325}});
    assert(pointer.pos.c.x == 10 && pointer.pos.c.y == 10);
    assert(wants_capture(&pointer));
    pointer.grab = &pointer.default_grab;
    assert(!wants_capture(&pointer));

    /* The state observed in real CS2: hidden cursor + relative input, but no
     * Wayland constraints at all. The separate private X11 grab is checked by
     * update_capture, not inferred from the Wayland grab interface. */
    wl_list_remove(&constraint.link);
    struct weston_pointer_client relative_client = {0};
    struct wl_list relative_resource;
    wl_list_init(&relative_client.relative_pointer_resources);
    wl_list_insert(&relative_client.relative_pointer_resources, &relative_resource);
    pointer.focus_client = &relative_client;
    assert(wl_list_empty(&surface.pointer_constraints));
    assert(wants_capture(&pointer));
    capture.captured = false;
    pointer.button_count = 1;
    assert(!wants_capture(&pointer)); /* An implicit desktop drag is not a game. */
    pointer.button_count = 0;
    xcb_button_press_event_t *button = calloc(1, sizeof(xcb_generic_event_t));
    button->response_type = XCB_BUTTON_RELEASE;
    button->detail = 1;
    button->event = capture.window;
    assert(observe(capture.connection, (void *)button) == (void *)button);
    assert(!wants_capture(&pointer)); /* Stale private grab after release is ignored. */
    capture.desktop_grab_until = 0;
    assert(wants_capture(&pointer));
    /* Every button press, wheel steps included, starts Weston's implicit grab.
     * Arm the capture guard for all of them, but never treat them as a game. */
    button->response_type = XCB_BUTTON_PRESS;
    button->detail = 5;
    assert(observe(capture.connection, (void *)button) == (void *)button);
    assert(capture.desktop_grab_until > 0);
    assert(!wants_capture(&pointer));
    capture.desktop_grab_until = 0;
    assert(wants_capture(&pointer));
    free(button);
    pointer.button_count = 1;
    capture.captured = true;
    assert(wants_capture(&pointer)); /* Already captured games can fire/hold. */
    pointer.button_count = 0;
    pointer.sprite = &view;
    assert(!wants_capture(&pointer)); /* Visible-menu/drag grabs are not gaming. */
    pointer.sprite = NULL;
    wl_list_remove(&relative_resource);
    assert(!wants_capture(&pointer));

    /* Keyboard requests advanced the sequence and the server coalesced the
     * recenter with another physical movement. Keep that physical +12/-3 delta. */
    capture.warp_sequence = 100;
    capture.warp_dx = -400;
    capture.warp_dy = -200;
    xcb_motion_notify_event_t *motion = calloc(1, sizeof(xcb_generic_event_t));
    motion->response_type = XCB_MOTION_NOTIFY;
    motion->event = capture.window;
    ((xcb_generic_event_t *)motion)->full_sequence = 99;
    assert(observe(capture.connection, (xcb_generic_event_t *)motion) == (void *)motion);
    assert(!capture.compensate_warp && capture.warp_sequence == 100);
    ((xcb_generic_event_t *)motion)->full_sequence = 105;
    assert(observe(capture.connection, (xcb_generic_event_t *)motion) == (void *)motion);
    assert(capture.compensate_warp && capture.warp_sequence == 0);
    struct weston_pointer_motion_event delta = {
        .mask = WESTON_POINTER_MOTION_REL | WESTON_POINTER_MOTION_REL_UNACCEL,
        .rel = {.x = -388, .y = -203},
        .rel_unaccel = {.x = -388, .y = -203},
    };
    compensate_motion(&delta, (struct weston_coord){.x = capture.adjust_dx, .y = capture.adjust_dy});
    assert(delta.rel.x == 12 && delta.rel.y == -3);
    assert(delta.rel_unaccel.x == 12 && delta.rel_unaccel.y == -3);
    /* Also handle the 32-bit X request sequence wrapping under a long session. */
    capture.warp_sequence = UINT32_MAX - 1;
    ((xcb_generic_event_t *)motion)->full_sequence = 2;
    observe(capture.connection, (xcb_generic_event_t *)motion);
    assert(capture.compensate_warp && capture.warp_sequence == 0);
    /* A pointer-sync EnterNotify has already rebased the backend. */
    capture.warp_sequence = 100;
    motion->response_type = XCB_ENTER_NOTIFY;
    ((xcb_generic_event_t *)motion)->full_sequence = 101;
    observe(capture.connection, (xcb_generic_event_t *)motion);
    assert(!capture.compensate_warp && capture.warp_sequence == 0);
    free(motion);

    /* Preserve subpixel movement and separate host acceleration from physical
     * game input. Scroll valuators can accompany X/Y and must be ignored. */
    xcb_input_raw_motion_event_t *raw = calloc(1, 256);
    raw->valuators_len = 1;
    uint32_t *mask = xcb_input_raw_button_press_valuator_mask(raw);
    *mask = (1u << 0) | (1u << 1) | (1u << 3);
    xcb_input_fp3232_t *values = xcb_input_raw_button_press_axisvalues(raw);
    xcb_input_fp3232_t *physical = xcb_input_raw_button_press_axisvalues_raw(raw);
    values[0] = (xcb_input_fp3232_t){.integral = 2, .frac = 0x80000000};
    values[1] = (xcb_input_fp3232_t){.integral = -2, .frac = 0x40000000};
    physical[0] = (xcb_input_fp3232_t){.integral = 1, .frac = 0x40000000};
    physical[1] = (xcb_input_fp3232_t){.integral = -1, .frac = 0x80000000};
    physical[2].integral = 120;
    raw_motion(raw, &delta);
    assert(delta.rel.x == 2.5 && delta.rel.y == -1.75);
    assert(delta.rel_unaccel.x == 1.25 && delta.rel_unaccel.y == -.5);
    /* A missing X valuator must not shift Y into the X slot. */
    *mask = 1u << 1;
    values = xcb_input_raw_button_press_axisvalues(raw);
    physical = xcb_input_raw_button_press_axisvalues_raw(raw);
    values[0] = (xcb_input_fp3232_t){.integral = 0, .frac = 0x40000000};
    physical[0] = values[0];
    raw_motion(raw, &delta);
    assert(delta.rel.x == 0 && delta.rel.y == .25);
    assert(delta.rel_unaccel.x == 0 && delta.rel_unaccel.y == .25);
    free(raw);
    capture.xi_motion = true;
    notify_motion(NULL, NULL, NULL); /* Core/warp motion is not delivered twice. */
    capture.xi_motion = false;

    setenv("IN3_POINTER_GRAB_FILE", argv[1], 1);
    assert(!game_has_grab());
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    FILE *file = fopen(argv[1], "w");
    assert(file);
    fprintf(file, "%.9f 1\n", now.tv_sec + now.tv_nsec / 1e9);
    fclose(file);
    assert(game_has_grab());
    file = fopen(argv[1], "w");
    fprintf(file, "%.9f 1\n", now.tv_sec + now.tv_nsec / 1e9 - 1);
    fclose(file);
    assert(!game_has_grab());

    /* Scroll metadata is required for ordinary GPU desktops too, not just for
     * games. Isolated slow detents must each reach the grab with a wheel source,
     * without multiplying the user's sensitivity or depending on capture. */
    struct weston_compositor compositor = {.state = WESTON_COMPOSITOR_ACTIVE};
    compositor.idle_source = wl_event_loop_add_timer(wl_display_get_event_loop(display), idle, NULL);
    assert(compositor.idle_source);
    wl_list_init(&compositor.axis_binding_list);
    wl_list_init(&compositor.modifier_binding_list);
    seat.compositor = &compositor;
    seat.pointer_device_count = 1;
    pointer.seat = &seat;
    const struct weston_pointer_grab_interface scroll_interface = {
        .axis_source = axis_source, .axis = axis,
        .motion = precise_grab_motion, .frame = precise_grab_frame,
    };
    struct weston_pointer_grab scroll_grab = {.interface = &scroll_interface, .pointer = &pointer};
    pointer.grab = &scroll_grab;
    capture.captured = false;
    struct weston_pointer_axis_event step = {
        .axis = WL_POINTER_AXIS_VERTICAL_SCROLL, .value = 10,
        .has_discrete = true, .discrete = 1,
    };
    for (int i = 0; i < 5; i++) {
        now.tv_sec++; /* One detent per second, not a fast burst. */
        notify_axis(&seat, &now, &step);
    }
    assert(wheel_sources == 5 && wheel_steps == 5);
    step.axis = WL_POINTER_AXIS_HORIZONTAL_SCROLL;
    step.value = -10;
    step.discrete = -1;
    notify_axis(&seat, &now, &step);
    assert(wheel_sources == 6 && wheel_steps == 4);
    step.has_discrete = false;
    step.value = .5;
    notify_axis(&seat, &now, &step);
    assert(wheel_sources == 6); /* Do not relabel continuous input as a wheel. */

    wl_list_init(&compositor.seat_list);
    wl_list_insert(&compositor.seat_list, &seat.link);
    capture.compositor = &compositor;
    capture.xi_motion = true;
    capture.compensate_warp = false;
    struct weston_pointer_motion_event desktop_motion = {
        .mask = WESTON_POINTER_MOTION_REL, .rel = {.x = 10, .y = 0},
    };
    notify_motion(&seat, &now, &desktop_motion);
    assert(motion_events == 1 && delivered_motion.rel.x == 10);
    pointer.button_count = 1;
    notify_motion(&seat, &now, &desktop_motion);
    assert(motion_events == 2 && delivered_motion.rel.x == 10);
    pointer.button_count = 0;
    capture.captured = true;
    notify_motion(&seat, &now, &desktop_motion);
    assert(motion_events == 2); /* No warp/core-coordinate input in game mode. */
    raw = calloc(1, 256);
    raw->event_type = XCB_INPUT_RAW_MOTION;
    raw->valuators_len = 1;
    *xcb_input_raw_button_press_valuator_mask(raw) = 1u;
    values = xcb_input_raw_button_press_axisvalues(raw);
    physical = xcb_input_raw_button_press_axisvalues_raw(raw);
    values[0] = (xcb_input_fp3232_t){.integral = 2, .frac = 0x80000000};
    physical[0] = (xcb_input_fp3232_t){.integral = 1, .frac = 0x40000000};
    precise_motion((void *)raw);
    assert(motion_events == 3 && motion_frames == 1);
    assert(delivered_motion.rel.x == 2.5 && delivered_motion.rel_unaccel.x == 1.25);
    capture.captured = false;
    precise_motion((void *)raw);
    assert(motion_events == 3); /* Ignore raw input outside game capture. */
    free(raw);

    /* Live sensitivity file. Values are clamped and applied to relative motion
     * and to wheel steps so the nested desktop can match a native feel. */
    setenv("IN3_POINTER_GAIN_FILE", argv[1], 1);
    FILE *gain = fopen(argv[1], "w");
    assert(gain);
    fprintf(gain, "2 3\n");
    fclose(gain);
    capture.gain_checked = 0;
    read_gain();
    assert(capture.motion_gain == 2 && capture.wheel_gain == 3);
    struct weston_pointer_motion_event scaled = {
        .mask = WESTON_POINTER_MOTION_REL | WESTON_POINTER_MOTION_REL_UNACCEL,
        .rel = {.x = 2, .y = -1}, .rel_unaccel = {.x = 1, .y = -.5},
    };
    scale_motion(&scaled);
    assert(scaled.rel.x == 4 && scaled.rel.y == -2);
    assert(scaled.rel_unaccel.x == 2 && scaled.rel_unaccel.y == -1);
    gain = fopen(argv[1], "w");
    assert(gain);
    fprintf(gain, "50 nonsense\n");
    fclose(gain);
    capture.gain_checked = 0;
    read_gain();
    assert(capture.motion_gain == 1 && capture.wheel_gain == 1); /* Clamped, invalid. */
    unsetenv("IN3_POINTER_GAIN_FILE");
    capture.gain_checked = 0;
    read_gain();
    assert(capture.motion_gain == 1 && capture.wheel_gain == 1);
    wl_event_source_remove(compositor.idle_source);
    wl_display_destroy_clients(display);
    wl_display_destroy(display);
    close(sockets[1]);
    return 0;
}
