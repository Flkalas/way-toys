/* Send a key chord to the private Wayland compositor used by reproduce.py. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wayland-client.h>

#include "fake-input-client.h"

static struct org_kde_kwin_fake_input *input;

static void global(void *data, struct wl_registry *registry, uint32_t name,
                   const char *interface, uint32_t version)
{
    if (version >= 4 && !strcmp(interface, org_kde_kwin_fake_input_interface.name)) {
        input = wl_registry_bind(registry, name, &org_kde_kwin_fake_input_interface, 4);
    }
}

static void global_remove(void *data, struct wl_registry *registry, uint32_t name)
{
}

int main(int argc, char **argv)
{
    if (argc < 3) {
        fprintf(stderr, "Usage: %s PRIVATE_SOCKET KEYCODE [KEYCODE ...]\n", argv[0]);
        return 2;
    }
    struct wl_display *display = wl_display_connect(argv[1]);
    if (!display) {
        perror("wl_display_connect");
        return 1;
    }
    struct wl_registry *registry = wl_display_get_registry(display);
    const struct wl_registry_listener listener = {global, global_remove};
    wl_registry_add_listener(registry, &listener, NULL);
    if (wl_display_roundtrip(display) < 0 || !input) {
        fprintf(stderr, "KWin fake input version 4 is unavailable\n");
        wl_display_disconnect(display);
        return 1;
    }
    org_kde_kwin_fake_input_authenticate(input, "Waytoys paste test", "Private Qt clipboard probe");
    for (int i = 2; i < argc; ++i) {
        org_kde_kwin_fake_input_keyboard_key(input, strtoul(argv[i], NULL, 10), WL_KEYBOARD_KEY_STATE_PRESSED);
    }
    for (int i = argc - 1; i >= 2; --i) {
        org_kde_kwin_fake_input_keyboard_key(input, strtoul(argv[i], NULL, 10), WL_KEYBOARD_KEY_STATE_RELEASED);
    }
    int result = wl_display_roundtrip(display);
    wl_proxy_destroy((struct wl_proxy *)input);
    wl_registry_destroy(registry);
    wl_display_disconnect(display);
    return result < 0;
}
