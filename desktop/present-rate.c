/* SPDX-License-Identifier: MIT
 * Observe Xorg Present completions on one host window, not application FPS.
 * Pixmap completions marked SKIP are excluded. MSC intervals show how many
 * physical refresh cycles elapse between accepted compositor presentations.
 */
#include <xcb/xcb.h>
#include <xcb/present.h>
#include <stdlib.h>
#include <stdio.h>
#include <stdint.h>
#include <poll.h>
#include <time.h>

static double now(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}

int main(int argc, char **argv)
{
    char *end;
    unsigned long window_id;
    long seconds;
    if (argc != 3)
        return 2;
    window_id = strtoul(argv[1], &end, 0);
    if (!*argv[1] || *end || !window_id || window_id > UINT32_MAX)
        return 2;
    seconds = strtol(argv[2], &end, 10);
    if (!*argv[2] || *end || seconds < 1 || seconds > 60)
        return 2;
    xcb_connection_t *conn = xcb_connect(NULL, NULL);
    if (xcb_connection_has_error(conn))
        return 3;
    const xcb_query_extension_reply_t *ext = xcb_get_extension_data(conn, &xcb_present_id);
    if (!ext || !ext->present)
        return 4;
    xcb_window_t window = window_id;
    xcb_present_event_t eid = xcb_generate_id(conn);
    xcb_void_cookie_t cookie = xcb_present_select_input_checked(conn, eid, window,
        XCB_PRESENT_EVENT_MASK_COMPLETE_NOTIFY);
    xcb_generic_error_t *error = xcb_request_check(conn, cookie);
    if (error) {
        fprintf(stderr, "X error %d\n", error->error_code);
        free(error);
        xcb_disconnect(conn);
        return 5;
    }
    xcb_flush(conn);
    struct pollfd fd = { .fd = xcb_get_file_descriptor(conn), .events = POLLIN };
    double deadline = now() + seconds;
    uint64_t first_ust = 0, last_ust = 0, first_msc = 0, last_msc = 0;
    unsigned count = 0, skipped = 0, flips = 0, copies = 0;
    while (now() < deadline) {
        xcb_generic_event_t *event;
        if (xcb_connection_has_error(conn)) {
            xcb_disconnect(conn);
            return 3;
        }
        while ((event = xcb_poll_for_event(conn))) {
            if ((event->response_type & 127) == XCB_GE_GENERIC) {
                xcb_present_complete_notify_event_t *p = (void *)event;
                if (p->extension == ext->major_opcode && p->event_type == XCB_PRESENT_COMPLETE_NOTIFY
                        && p->kind == XCB_PRESENT_COMPLETE_KIND_PIXMAP && p->window == window) {
                    if (p->mode == XCB_PRESENT_COMPLETE_MODE_SKIP)
                        skipped++;
                    else {
                        if (!count) { first_ust = p->ust; first_msc = p->msc; }
                        last_ust = p->ust;
                        last_msc = p->msc;
                        count++;
                        if (p->mode == XCB_PRESENT_COMPLETE_MODE_FLIP)
                            flips++;
                        else
                            copies++;
                    }
                }
            }
            free(event);
        }
        poll(&fd, 1, 20);
    }
    double elapsed = (last_ust - first_ust) / 1e6;
    printf("{\"presented\":%u,\"skipped\":%u,\"flips\":%u,\"copies\":%u,"
           "\"elapsed\":%.6f,\"present_fps\":%.3f,\"host_hz\":%.3f,\"msc_per_frame\":%.3f}\n",
           count, skipped, flips, copies, elapsed,
           elapsed > 0 ? (count - 1) / elapsed : 0,
           elapsed > 0 ? (last_msc - first_msc) / elapsed : 0,
           count > 1 ? (double)(last_msc - first_msc) / (count - 1) : 0);
    xcb_disconnect(conn);
    return 0;
}
