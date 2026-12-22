/* SPDX-License-Identifier: MIT
 * Observe a private Xwayland application's grab outside Weston's event loop.
 * Xwayland's X11 setup/grab requests can wait for Wayland roundtrips, so this
 * must be a separate process, never a synchronous query inside the compositor.
 */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/stat.h>
#include <xcb/xcb.h>

int main(int argc, char **argv)
{
    if (argc != 2)
        return 2;
    char *temporary = malloc(strlen(argv[1]) + 32);
    if (!temporary)
        return 1;
    sprintf(temporary, "%s.%ld", argv[1], (long)getpid());
    umask(0077);
    const struct timespec interval = {.tv_nsec = 50000000};
    xcb_connection_t *connection = NULL;
    for (int attempt = 0; attempt < 400; attempt++) {
        connection = xcb_connect(NULL, NULL);
        if (!xcb_connection_has_error(connection))
            break;
        xcb_disconnect(connection);
        connection = NULL;
        nanosleep(&interval, NULL);
    }
    if (!connection)
        return 1;
    xcb_window_t root = xcb_setup_roots_iterator(xcb_get_setup(connection)).data->root;
    while (!xcb_connection_has_error(connection)) {
        xcb_grab_pointer_reply_t *grab = xcb_grab_pointer_reply(connection,
            xcb_grab_pointer(connection, 0, root, 0, XCB_GRAB_MODE_ASYNC,
                XCB_GRAB_MODE_ASYNC, XCB_NONE, XCB_NONE, XCB_CURRENT_TIME), NULL);
        int grabbed = grab && grab->status == XCB_GRAB_STATUS_ALREADY_GRABBED;
        if (grab && grab->status == XCB_GRAB_STATUS_SUCCESS) {
            xcb_ungrab_pointer(connection, XCB_CURRENT_TIME);
            xcb_flush(connection);
        }
        free(grab);
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC, &now);
        FILE *file = fopen(temporary, "w");
        if (!file)
            break;
        fprintf(file, "%.9f %d\n", now.tv_sec + now.tv_nsec / 1e9, grabbed);
        if (fclose(file) || rename(temporary, argv[1]))
            break;
        nanosleep(&interval, NULL);
    }
    unlink(temporary);
    free(temporary);
    xcb_disconnect(connection);
    return 1;
}
