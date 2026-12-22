/* SPDX-License-Identifier: MIT
 * Rebase Weston's relative X11 pointer after mapping/focusing/resizing.
 * Its fullscreen map wait can consume the initial EnterNotify. Sending the
 * current absolute position fixes that baseline without warping the mouse.
 */
#include <stdlib.h>
#include <stdint.h>
#include <xcb/xcb.h>

int main(int argc, char **argv)
{
    char *end;
    unsigned long xid;
    xcb_connection_t *connection;
    xcb_query_pointer_reply_t *pointer;
    xcb_get_geometry_reply_t *geometry;
    xcb_enter_notify_event_t event = {0};
    if (argc != 2)
        return 2;
    xid = strtoul(argv[1], &end, 10);
    if (*end || !xid || xid > UINT32_MAX)
        return 2;
    connection = xcb_connect(NULL, NULL);
    if (xcb_connection_has_error(connection)) {
        xcb_disconnect(connection);
        return 1;
    }
    pointer = xcb_query_pointer_reply(connection, xcb_query_pointer(connection, xid), NULL);
    geometry = xcb_get_geometry_reply(connection, xcb_get_geometry(connection, xid), NULL);
    if (pointer && geometry && pointer->same_screen && pointer->win_x >= 0 &&
        pointer->win_y >= 0 && pointer->win_x < geometry->width &&
        pointer->win_y < geometry->height &&
        !(pointer->mask & (XCB_BUTTON_MASK_1 | XCB_BUTTON_MASK_2 | XCB_BUTTON_MASK_3 |
                          XCB_BUTTON_MASK_4 | XCB_BUTTON_MASK_5))) {
        event.response_type = XCB_ENTER_NOTIFY;
        event.detail = XCB_NOTIFY_DETAIL_NONLINEAR;
        event.root = pointer->root;
        event.event = xid;
        event.root_x = pointer->root_x;
        event.root_y = pointer->root_y;
        event.event_x = pointer->win_x;
        event.event_y = pointer->win_y;
        event.state = pointer->mask;
        event.mode = XCB_NOTIFY_MODE_NORMAL;
        event.same_screen_focus = 3;
        xcb_generic_error_t *error = xcb_request_check(connection,
            xcb_send_event_checked(connection, 0, xid, XCB_EVENT_MASK_ENTER_WINDOW,
                                   (const char *)&event));
        if (error) {
            free(error);
            free(pointer);
            free(geometry);
            xcb_disconnect(connection);
            return 1;
        }
    }
    free(pointer);
    free(geometry);
    xcb_disconnect(connection);
    return 0;
}
