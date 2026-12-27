"""Shared KGlobalAccel setup for Waytoys desktop launchers."""
import time


def register_launcher(api, action, timeout=5):
    """Wait for KDE to see a new desktop entry before changing any shortcuts."""
    import dbus

    deadline = time.monotonic() + timeout
    while True:
        # doRegister has no return value and can silently skip a .desktop
        # action while the service cache is still refreshing.
        api.doRegister(dbus.Array(action, signature='s'))
        try:
            if str(api.getComponent(action[0])) != '/':
                return
        except dbus.DBusException as error:
            if error.get_dbus_name() != 'org.kde.kglobalaccel.NoSuchComponent':
                raise
        if time.monotonic() >= deadline:
            raise RuntimeError(f'KDE did not load {action[0]}. Existing shortcuts were preserved.')
        time.sleep(.1)
