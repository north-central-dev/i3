/* SPDX-License-Identifier: MIT
 * One rootful Xwayland desktop, anchored at (0,0). i3 owns all real windows.
 * Do not impose xdg fullscreen/maximized geometry: rootful Xwayland ignores
 * toplevel configure sizes, so asynchronous host resizes otherwise produce
 * a fatal "geometry is larger than the configured fullscreen state" error.
 */
#include <stdlib.h>
#include <libweston/libweston.h>
#include <libweston/desktop.h>

struct root_shell {
    struct weston_compositor *compositor;
    struct weston_desktop *desktop;
    struct weston_layer layer;
    struct wl_listener destroy;
};

static void surface_added(struct weston_desktop_surface *desktop, void *data)
{
    struct root_shell *shell = data;
    struct weston_view *view = weston_desktop_surface_create_view(desktop);
    if (!view)
        return;
    weston_desktop_surface_set_user_data(desktop, view);
    (void)shell;
    weston_desktop_surface_set_activated(desktop, true);
}

static void surface_removed(struct weston_desktop_surface *desktop, void *data)
{
    struct weston_view *view = weston_desktop_surface_get_user_data(desktop);
    (void)data;
    if (!view)
        return;
    weston_desktop_surface_set_user_data(desktop, NULL);
    weston_desktop_surface_unlink_view(view);
    weston_view_destroy(view);
}

static void committed(struct weston_desktop_surface *desktop,
                      struct weston_coord_surface offset, void *data)
{
    struct root_shell *shell = data;
    struct weston_view *view = weston_desktop_surface_get_user_data(desktop);
    struct weston_surface *surface = weston_desktop_surface_get_surface(desktop);
    struct weston_geometry geometry = weston_desktop_surface_get_geometry(desktop);
    struct weston_coord_global origin = { .c = { .x = 0, .y = 0 } };
    struct weston_seat *seat;
    struct weston_output *output;
    bool mapped = view && weston_view_is_mapped(view);
    (void)offset;
    if (!view || !surface->width)
        return;
    if (!mapped) {
        weston_surface_map(surface);
        weston_view_move_to_layer(view, &shell->layer.view_list);
        weston_log("in3 root shell: mapped root surface %dx%d\n", surface->width, surface->height);
    }
    weston_view_set_position_with_offset(view, origin,
        weston_coord_surface(-geometry.x, -geometry.y, surface));
    weston_view_update_transform(view);
    weston_desktop_surface_propagate_layer(desktop);
    weston_view_schedule_repaint(view);
    if (!mapped) {
        wl_list_for_each(seat, &shell->compositor->seat_list, link)
            /* This is the sole root desktop, not a background application.
             * Record activation so libweston can authorize later game pointer
             * constraints. NONE leaves every lock request permanently pending.
             * This does not impose any xdg fullscreen configure geometry. */
            weston_view_activate_input(view, seat, WESTON_ACTIVATE_FLAG_CLICKED);
        wl_list_for_each(output, &shell->compositor->output_list, link)
            weston_output_set_ready(output);
        weston_compositor_schedule_repaint(shell->compositor);
    }
}

static const struct weston_desktop_api api = {
    .struct_size = sizeof(struct weston_desktop_api),
    .surface_added = surface_added,
    .surface_removed = surface_removed,
    .committed = committed,
};

static void shell_destroy(struct wl_listener *listener, void *data)
{
    struct root_shell *shell = wl_container_of(listener, shell, destroy);
    (void)data;
    wl_list_remove(&shell->destroy.link);
    weston_desktop_destroy(shell->desktop);
    weston_layer_fini(&shell->layer);
    free(shell);
}

WL_EXPORT int wet_shell_init(struct weston_compositor *compositor, int *argc, char *argv[])
{
    struct root_shell *shell = calloc(1, sizeof(*shell));
    (void)argc;
    (void)argv;
    if (!shell)
        return -1;
    shell->compositor = compositor;
    weston_layer_init(&shell->layer, compositor);
    weston_layer_set_position(&shell->layer, WESTON_LAYER_POSITION_NORMAL);
    shell->desktop = weston_desktop_create(compositor, &api, shell);
    if (!shell->desktop) {
        weston_layer_fini(&shell->layer);
        free(shell);
        return -1;
    }
    shell->destroy.notify = shell_destroy;
    wl_signal_add(&compositor->destroy_signal, &shell->destroy);
    weston_log("in3 root shell: desktop anchored at 0,0; host owns fullscreen\n");
    weston_compositor_wake(compositor);
    return 0;
}
