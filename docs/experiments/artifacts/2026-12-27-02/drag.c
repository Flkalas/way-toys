/* Exercise a selection inside the isolated KWin --virtual test session. */
#include <linux/input-event-codes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <wayland-client.h>
#include "fake-input-client.h"

static struct org_kde_kwin_fake_input *input;

static void global(void *data, struct wl_registry *registry, uint32_t name,
                   const char *interface, uint32_t version)
{
    if (version >= 4 && !strcmp(interface, org_kde_kwin_fake_input_interface.name))
        input = wl_registry_bind(registry, name, &org_kde_kwin_fake_input_interface, 4);
}

static void removed(void *data, struct wl_registry *registry, uint32_t name) {}

static void move(int x, int y)
{
    org_kde_kwin_fake_input_pointer_motion_absolute(input, wl_fixed_from_int(x), wl_fixed_from_int(y));
}

int main(int argc, char **argv)
{
    if (argc != 2 && argc != 6)
        return 2;
    struct wl_display *display = wl_display_connect("wayland-test");
    if (!display)
        return 1;
    struct wl_registry *registry = wl_display_get_registry(display);
    const struct wl_registry_listener listener = {global, removed};
    wl_registry_add_listener(registry, &listener, NULL);
    if (wl_display_roundtrip(display) < 0 || !input) {
        fprintf(stderr, "No private KWin test input device\n");
        return 1;
    }
    org_kde_kwin_fake_input_authenticate(input, "Waytoys capture test", "Private virtual output");
    wl_display_roundtrip(display);
    usleep(80000);
    if (!strcmp(argv[1], "escape")) {
        org_kde_kwin_fake_input_keyboard_key(input, KEY_ESC, 1);
        org_kde_kwin_fake_input_keyboard_key(input, KEY_ESC, 0);
    } else if (!strcmp(argv[1], "right")) {
        org_kde_kwin_fake_input_button(input, BTN_RIGHT, 1);
        org_kde_kwin_fake_input_button(input, BTN_RIGHT, 0);
    } else if (argc == 6) {
        move(atoi(argv[2]), atoi(argv[3]));
        wl_display_roundtrip(display);
        usleep(60000);
        org_kde_kwin_fake_input_button(input, BTN_LEFT, 1);
        move(atoi(argv[4]), atoi(argv[5]));
        wl_display_roundtrip(display);
        usleep(100000);
        org_kde_kwin_fake_input_button(input, BTN_LEFT, 0);
    } else {
        return 2;
    }
    int result = wl_display_roundtrip(display);
    wl_proxy_destroy((struct wl_proxy *)input);
    wl_registry_destroy(registry);
    wl_display_disconnect(display);
    return result < 0;
}
