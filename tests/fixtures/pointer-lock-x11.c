/* Rootful Xwayland game-like grab: hidden cursor, warp and XI2 raw motion. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <dlfcn.h>
#include <X11/Xlib.h>
#include <X11/extensions/XI2.h>

/* Public XI2 ABI subset: the runtime libraries suffice for this test, without
 * making optional libXi/libXfixes development packages installer dependencies. */
typedef struct { int mask_len; unsigned char *mask; double *values; } XIValuatorState;
typedef struct { int deviceid, mask_len; unsigned char *mask; } XIEventMask;
typedef struct {
    int type; unsigned long serial; Bool send_event; Display *display;
    int extension, evtype; Time time;
    int deviceid, sourceid, detail, flags;
    XIValuatorState valuators; double *raw_values;
} XIRawEvent;

int main(int argc, char **argv)
{
    Display *display = XOpenDisplay(NULL);
    if (!display)
        return 1;
    if (argc == 2 && !strcmp(argv[1], "--host-window")) {
        Window control = XCreateSimpleWindow(display, DefaultRootWindow(display),
                                             0, 0, 100, 100, 0, 0, 0);
        XSetWindowAttributes attributes = {.override_redirect = True};
        XChangeWindowAttributes(display, control, CWOverrideRedirect, &attributes);
        XSelectInput(display, control, StructureNotifyMask);
        XMapWindow(display, control);
        XFlush(display);
        XEvent ev;
        do { XNextEvent(display, &ev); } while (ev.type != MapNotify);
        printf("%lu\n", control); fflush(stdout);
        while (1)
            XNextEvent(display, &ev);
    }
    void *xi = dlopen("libXi.so.6", RTLD_NOW);
    void *fixes = dlopen("libXfixes.so.3", RTLD_NOW);
    if (!xi || !fixes)
        return 2;
    int (*XIQueryVersion)(Display *, int *, int *) = dlsym(xi, "XIQueryVersion");
    int (*XISelectEvents)(Display *, Window, XIEventMask *, int) = dlsym(xi, "XISelectEvents");
    void (*XFixesHideCursor)(Display *, Window) = dlsym(fixes, "XFixesHideCursor");
    int opcode, event, error, major = 2, minor = 2;
    if (!XQueryExtension(display, "XInputExtension", &opcode, &event, &error) ||
        XIQueryVersion(display, &major, &minor) != Success)
        return 2;
    Window root = DefaultRootWindow(display);
    Window window = XCreateSimpleWindow(display, root, 0, 0, 1000, 650, 0, 0, 0);
    XSelectInput(display, window, StructureNotifyMask | KeyPressMask | KeyReleaseMask |
                 ButtonPressMask | ButtonReleaseMask | PointerMotionMask);
    XMapWindow(display, window);
    XEvent ev;
    do { XNextEvent(display, &ev); } while (ev.type != MapNotify);
    XSetInputFocus(display, window, RevertToParent, CurrentTime);
    XSync(display, False);
    usleep(300000); /* Allow the host's pointer enter to reach rootful Xwayland. */
    if (argc == 2 && !strcmp(argv[1], "--desktop")) {
        puts("READY"); fflush(stdout);
        while (1) {
            XNextEvent(display, &ev);
            if (ev.type == ButtonPress || ev.type == ButtonRelease) {
                printf("BUTTON %u %s\n", ev.xbutton.button,
                       ev.type == ButtonPress ? "down" : "up");
                fflush(stdout);
            }
            if (ev.type == MotionNotify) {
                printf("DESKTOP %d %d %u\n", ev.xmotion.x, ev.xmotion.y, ev.xmotion.state);
                fflush(stdout);
            }
        }
    }
    unsigned char bits[XIMaskLen(XI_RawMotion)] = {0};
    XISetMask(bits, XI_RawMotion);
    XIEventMask mask = { XIAllDevices, sizeof(bits), bits };
    XISelectEvents(display, root, &mask, 1);
    XFixesHideCursor(display, window);
    XSync(display, False);
    usleep(100000);
    Bool raw_only = argc == 2 && !strcmp(argv[1], "--raw-only");
    if (XGrabPointer(display, window, False, PointerMotionMask,
                     GrabModeAsync, GrabModeAsync, raw_only ? None : window,
                     None, CurrentTime) != GrabSuccess)
        return 3;
    if (!raw_only)
        XWarpPointer(display, None, window, 0, 0, 0, 0, 500, 325);
    XFlush(display);
    puts("READY"); fflush(stdout);
    double total = 0;
    while (1) {
        XNextEvent(display, &ev);
        if (ev.type == KeyPress || ev.type == KeyRelease) {
            printf("KEY %u %s\n", ev.xkey.keycode, ev.type == KeyPress ? "down" : "up");
            fflush(stdout);
        }
        if (ev.type == GenericEvent && ev.xcookie.extension == opcode &&
            XGetEventData(display, &ev.xcookie)) {
            if (ev.xcookie.evtype == XI_RawMotion) {
                XIRawEvent *raw = ev.xcookie.data;
                if (XIMaskIsSet(raw->valuators.mask, 0))
                    total += raw->raw_values[0];
                printf("MOTION %.2f\n", total); fflush(stdout);
            }
            XFreeEventData(display, &ev.xcookie);
        }
    }
}
