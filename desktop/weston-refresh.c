/* SPDX-License-Identifier: MIT
 * Local Weston frontend module. Never modifies the system X11 backend.
 * libweston's repaint and frame timers use current_mode->refresh, so this
 * changes the rendering cadence as well as the advertised Wayland mode.
 * Build against the exact libweston version used by the installed compositor.
 */
#include <stdlib.h>
#include <stdio.h>
#include <libweston/libweston.h>

struct refresh_state {
    struct wl_listener output_created;
    struct wl_listener output_resized;
    struct wl_listener destroy;
    struct weston_compositor *compositor;
    struct wl_event_source *timer;
    const char *request_file;
    const char *applied_file;
    const char *render_file;
    const char *render_applied_file;
    bool suspended;
    int refresh;
};

/* Keep the output forced off as well as sleeping: input can wake a compositor,
 * but must not restart rendering behind the host's hidden workspace. Never
 * disable/destroy the output or stop Xwayland/the applications. */
static void set_rendering(struct refresh_state *state, bool suspended)
{
    struct weston_output *output;
    bool changed = suspended != state->suspended;
    FILE *file;

    state->suspended = suspended;
    if (suspended) {
        wl_list_for_each(output, &state->compositor->output_list, link)
            if (output->power_state != WESTON_OUTPUT_POWER_FORCED_OFF)
                weston_output_power_off(output);
        weston_compositor_sleep(state->compositor);
    } else if (changed) {
        wl_list_for_each(output, &state->compositor->output_list, link)
            weston_output_power_on(output);
        weston_compositor_wake(state->compositor);
        /* X11 has no DPMS hook to damage the output on wake. */
        weston_compositor_damage_all(state->compositor);
    }
    if (!changed)
        return;
    weston_log("in3 render: %s\n", suspended ? "suspended" : "active");
    if (state->render_applied_file) {
        file = fopen(state->render_applied_file, "w");
        if (file) {
            fprintf(file, "%d\n", suspended ? 0 : 1);
            fclose(file);
        }
    }
}

static void set_refresh(struct weston_output *output, int refresh)
{
    struct weston_mode *mode;
    wl_list_for_each(mode, &output->mode_list, link)
        mode->refresh = refresh;
    if (output->current_mode)
        output->current_mode->refresh = refresh;
    output->native_mode_copy.refresh = refresh;
    /* Notify Wayland clients too. native_mode may point to a temporary
     * modeline after an X11 resize; use the persistent current_mode. */
    if (output->enabled && output->current_mode)
        weston_output_mode_set_native(output, output->current_mode,
                                      output->current_scale);
    weston_log("in3 refresh: %s scheduler and mode set to %.3f Hz\n",
               output->name, refresh / 1000.0);
}

static void output_created(struct wl_listener *listener, void *data)
{
    struct refresh_state *state = wl_container_of(listener, state, output_created);
    struct weston_output *output = data;
    if (output->current_mode && output->current_mode->refresh != (uint32_t)state->refresh)
        set_refresh(output, state->refresh);
    if (state->suspended)
        weston_output_power_off(output);
}

static void output_resized(struct wl_listener *listener, void *data)
{
    struct refresh_state *state = wl_container_of(listener, state, output_resized);
    struct weston_output *output = data;
    if (output->current_mode && output->current_mode->refresh != (uint32_t)state->refresh)
        set_refresh(output, state->refresh);
}

static void acknowledge(struct refresh_state *state)
{
    FILE *file;
    if (!state->applied_file)
        return;
    file = fopen(state->applied_file, "w");
    if (file) {
        fprintf(file, "%d\n", state->refresh);
        fclose(file);
    }
}

static int refresh_tick(void *data)
{
    struct refresh_state *state = data;
    struct weston_output *output;
    int refresh;
    int rendering;
    FILE *file = fopen(state->request_file, "r");
    if (file) {
        if (fscanf(file, "%d", &refresh) == 1 && refresh >= 10000 &&
            refresh <= 600000 && refresh != state->refresh) {
            state->refresh = refresh;
            wl_list_for_each(output, &state->compositor->output_list, link)
                set_refresh(output, refresh);
            acknowledge(state);
        }
        fclose(file);
    }
    if (state->render_file) {
        file = fopen(state->render_file, "r");
        if (file) {
            if (fscanf(file, "%d", &rendering) == 1 &&
                (rendering == 0 || rendering == 1))
                set_rendering(state, rendering == 0);
            fclose(file);
        }
    }
    wl_event_source_timer_update(state->timer, 250);
    return 0;
}

static void destroy(struct wl_listener *listener, void *data)
{
    struct refresh_state *state = wl_container_of(listener, state, destroy);
    (void)data;
    wl_list_remove(&state->output_created.link);
    wl_list_remove(&state->output_resized.link);
    wl_list_remove(&state->destroy.link);
    if (state->timer)
        wl_event_source_remove(state->timer);
    free(state);
}

WL_EXPORT int wet_module_init(struct weston_compositor *compositor, int *argc, char *argv[])
{
    struct weston_output *output;
    struct refresh_state *state;
    const char *value = getenv("IN3_REFRESH_MHZ");
    char *end;
    long refresh;
    (void)argc;
    (void)argv;
    if (!value || !*value)
        return -1;
    refresh = strtol(value, &end, 10);
    if (*end || refresh < 10000 || refresh > 600000)
        return -1;
    state = calloc(1, sizeof(*state));
    if (!state)
        return -1;
    state->refresh = refresh;
    state->compositor = compositor;
    state->request_file = getenv("IN3_REFRESH_FILE");
    state->applied_file = getenv("IN3_REFRESH_APPLIED");
    state->render_file = getenv("IN3_RENDER_FILE");
    state->render_applied_file = getenv("IN3_RENDER_APPLIED");
    state->output_created.notify = output_created;
    state->output_resized.notify = output_resized;
    state->destroy.notify = destroy;
    wl_signal_add(&compositor->output_created_signal, &state->output_created);
    wl_signal_add(&compositor->output_resized_signal, &state->output_resized);
    wl_signal_add(&compositor->destroy_signal, &state->destroy);
    wl_list_for_each(output, &compositor->output_list, link)
        set_refresh(output, state->refresh);
    acknowledge(state);
    if (state->request_file) {
        state->timer = wl_event_loop_add_timer(
            wl_display_get_event_loop(compositor->wl_display), refresh_tick, state);
        if (!state->timer)
            return -1;
        wl_event_source_timer_update(state->timer, 250);
    }
    return 0;
}
