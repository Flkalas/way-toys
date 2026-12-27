#!/usr/bin/env python3
"""Test KGlobalAccel readiness without accessing a desktop or changing any keys."""
import unittest
from unittest.mock import Mock, patch

import dbus
from waytoys_shortcuts import register_launcher

ACTION = ['org.waytoys.Paste.desktop', '_launch', 'Waytoys Clipboard', 'Clipboard history']
MISSING = 'org.kde.kglobalaccel.NoSuchComponent'


class RegisterLauncher(unittest.TestCase):
    @patch('waytoys_shortcuts.time.sleep')
    def test_retries_while_a_new_desktop_entry_is_invisible(self, sleep):
        api = Mock()
        api.getComponent.side_effect = [dbus.DBusException(name=MISSING), '/', '/component/test']
        register_launcher(api, ACTION)
        self.assertEqual(api.doRegister.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        api.doRegister.assert_called_with(ACTION)
        api.getComponent.assert_called_with(ACTION[0])

    def test_unavailable_component_times_out_without_touching_keys(self):
        api = Mock()
        api.getComponent.side_effect = dbus.DBusException(name=MISSING)
        with self.assertRaisesRegex(RuntimeError, 'preserved'):
            register_launcher(api, ACTION, timeout=0)
        api.setForeignShortcut.assert_not_called()
        api.setShortcut.assert_not_called()

    def test_unrelated_bus_error_is_not_retried(self):
        api = Mock()
        api.getComponent.side_effect = dbus.DBusException(name='org.freedesktop.DBus.Error.Disconnected')
        with self.assertRaises(dbus.DBusException):
            register_launcher(api, ACTION)
        api.doRegister.assert_called_once_with(ACTION)


if __name__ == '__main__':
    unittest.main()
