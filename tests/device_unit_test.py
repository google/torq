#
# Copyright (C) 2024 The Android Open Source Project
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

import builtins
import io
import unittest
import os
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock
from src.base import PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT
from src.device import (AndroidDevice, QnxDevice, TRACED_ENABLE_PROP,
                        TRACED_HYPERVISOR_PROP, TRACED_MACHINE_NAME_PROP,
                        TRACED_RELAY_FILE, TRACED_RELAY_PORT_PROP,
                        TRACED_RELAY_PRODUCER_PORT_PROP)
from src.profiler import ProfilerCommand
from src.shell import AdbShell, Shell
from src.utils import ShellExitCodes
from tests.test_utils import generate_adb_devices_result, generate_mock_completed_process, parameterized, run_cli

TEST_DEVICE_SERIAL = "test-device-serial"
TEST_DEVICE_SERIAL2 = "test-device-serial2"
# Serials reported by adb for USB, emulator, network and mDNS devices.
TEST_VALID_DEVICE_SERIALS = [
    "0123456789ABCDEF", "emulator-5554", "192.168.1.100:5555",
    "adb-0123456789ABCDEF-a1B2c3._adb-tls-connect._tcp"
]
# Serials a malicious device could report to inject host shell commands.
TEST_MALICIOUS_DEVICE_SERIALS = [
    "X;touch /tmp/injected;:", "X$(touch /tmp/injected)",
    "X`touch /tmp/injected`", "X|touch /tmp/injected", "X&&touch /tmp/injected",
    "X>/tmp/injected"
]
TEST_FILE_PATH = "test-file-path"
TEST_STRING_FILE = "test-string-file"
TEST_FAILURE_MSG = "test-failure"
TEST_EXCEPTION = Exception(TEST_FAILURE_MSG)
TEST_USER_ID_1 = 0
TEST_USER_ID_2 = 1
TEST_USER_ID_3 = 2
TEST_PACKAGE_1 = "test-package-1"
TEST_PACKAGE_2 = "test-package-2"
TEST_PROP = "test-prop"
TEST_PROP_VALUE = "test-prop-value"
TEST_PID_OUTPUT = b"8241\n"
BOOT_COMPLETE_OUTPUT = b"1\n"
ANDROID_SDK_VERSION_T = 33


class DeviceUnitTest(unittest.TestCase):

  @staticmethod
  def subprocess_output(first_return_value, polling_return_value):
    # Mocking the return value of a call to adb root and the return values of
    # many followup calls to adb devices
    yield first_return_value
    while True:
      yield polling_return_value

  @staticmethod
  def mock_users(returncode=0):
    return mock.create_autospec(
        subprocess.CompletedProcess,
        instance=True,
        stdout=(b'Users:\n\tUserInfo{%d:Driver:813}'
                b' running\n\tUserInfo{%d:Driver:412}\n' %
                (TEST_USER_ID_1, TEST_USER_ID_2)),
        returncode=returncode)

  @staticmethod
  def mock_packages(returncode=0):
    return mock.create_autospec(
        subprocess.CompletedProcess,
        instance=True,
        stdout=(
            b'package:%b\npackage:%b\n' %
            (TEST_PACKAGE_1.encode("utf-8"), TEST_PACKAGE_2.encode("utf-8"))),
        returncode=returncode)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_adb_devices_returns_devices(self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_adb_devices_result([TEST_DEVICE_SERIAL, TEST_DEVICE_SERIAL2]))

    devices = AdbShell.get_adb_devices()

    self.assertEqual(len(devices), 2)
    self.assertEqual(devices[0], TEST_DEVICE_SERIAL)
    self.assertEqual(devices[1], TEST_DEVICE_SERIAL2)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_adb_devices_returns_devices_and_adb_not_started(
      self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_adb_devices_result([TEST_DEVICE_SERIAL, TEST_DEVICE_SERIAL2],
                                    False))

    devices = AdbShell.get_adb_devices()

    self.assertEqual(len(devices), 2)
    self.assertEqual(devices[0], TEST_DEVICE_SERIAL)
    self.assertEqual(devices[1], TEST_DEVICE_SERIAL2)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_adb_devices_returns_no_device(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_adb_devices_result([])

    devices = AdbShell.get_adb_devices()

    self.assertEqual(devices, [])

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_adb_devices_returns_no_device_and_adb_not_started(
      self, mock_subprocess_run):
    mock_subprocess_run.return_value = (generate_adb_devices_result([], False))

    devices = AdbShell.get_adb_devices()

    self.assertEqual(devices, [])

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_adb_devices_command_failure_error(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION

    with self.assertRaises(Exception) as e:
      AdbShell.get_adb_devices()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_adb_devices_returns_devices_with_valid_serial_formats(
      self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_adb_devices_result(TEST_VALID_DEVICE_SERIALS))

    devices = AdbShell.get_adb_devices()

    self.assertEqual(devices, TEST_VALID_DEVICE_SERIALS)

  @parameterized(TEST_MALICIOUS_DEVICE_SERIALS)
  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_adb_devices_serial_with_shell_metacharacters_error(
      self, malicious_serial, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_adb_devices_result([TEST_DEVICE_SERIAL, malicious_serial]))

    with self.assertRaises(ValueError) as e:
      AdbShell.get_adb_devices()

    self.assertEqual(
        str(e.exception),
        "adb reported a device serial containing unexpected characters; "
        "refusing to use it: %r" % malicious_serial)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_verify_serial_arg_in_devices(self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_adb_devices_result([TEST_DEVICE_SERIAL]))

    error = AdbShell.verify_serial(TEST_DEVICE_SERIAL)

    self.assertEqual(error, None)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_verify_serial_arg_not_in_devices_error(self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_adb_devices_result([TEST_DEVICE_SERIAL]))

    error = AdbShell.verify_serial("invalid-device-serial")

    self.assertNotEqual(error, None)
    self.assertEqual(
        error.message,
        "Device with serial invalid-device-serial is not connected.")
    self.assertEqual(error.suggestion, None)

  @mock.patch.dict(
      os.environ, {"ANDROID_SERIAL": TEST_DEVICE_SERIAL}, clear=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_default_serial_env_variable_in_devices(self,
                                                      mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_adb_devices_result([TEST_DEVICE_SERIAL]))

    serial, error = AdbShell.get_default_serial()

    self.assertEqual(error, None)
    self.assertEqual(serial, TEST_DEVICE_SERIAL)

  @mock.patch.dict(
      os.environ, {"ANDROID_SERIAL": "invalid-device-serial"}, clear=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_default_serial_env_variable_not_in_devices_error(
      self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_adb_devices_result([TEST_DEVICE_SERIAL]))

    serial, error = AdbShell.get_default_serial()

    self.assertEqual(serial, None)
    self.assertNotEqual(error, None)
    self.assertEqual(error.message, ("Device with serial invalid-device-serial"
                                     " is set as environment variable,"
                                     " ANDROID_SERIAL, but is not connected."))
    self.assertEqual(error.suggestion, None)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_default_serial_adb_devices_command_fails_error(
      self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION

    with self.assertRaises(Exception) as e:
      AdbShell.get_default_serial()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_default_serial_no_devices_connected_error(
      self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_adb_devices_result([])

    serial, error = AdbShell.get_default_serial()

    self.assertEqual(serial, None)
    self.assertNotEqual(error, None)
    self.assertEqual(error.message, "There are currently no devices connected.")
    self.assertEqual(error.suggestion, None)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_default_serial_no_devices_connected_adb_not_started_error(
      self, mock_subprocess_run):
    mock_subprocess_run.return_value = (generate_adb_devices_result([], False))

    serial, error = AdbShell.get_default_serial()

    self.assertEqual(serial, None)
    self.assertNotEqual(error, None)
    self.assertEqual(error.message, "There are currently no devices connected.")
    self.assertEqual(error.suggestion, None)

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_default_serial_only_one_device(self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_adb_devices_result([TEST_DEVICE_SERIAL]))

    serial, error = AdbShell.get_default_serial()

    self.assertEqual(error, None)
    self.assertEqual(serial, TEST_DEVICE_SERIAL)

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  @mock.patch.object(builtins, "input")
  def test_get_default_serial_multiple_devices_select_first(
      self, mock_input, mock_subprocess_run):
    mock_input.return_value = "0"
    mock_subprocess_run.return_value = (
        generate_adb_devices_result([TEST_DEVICE_SERIAL, TEST_DEVICE_SERIAL2]))

    serial, error = AdbShell.get_default_serial()

    self.assertEqual(error, None)
    self.assertEqual(serial, TEST_DEVICE_SERIAL)

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  @mock.patch.object(builtins, "input")
  def test_get_default_serial_multiple_devices_select_second(
      self, mock_input, mock_subprocess_run):
    mock_input.return_value = "1"
    mock_subprocess_run.return_value = (
        generate_adb_devices_result([TEST_DEVICE_SERIAL, TEST_DEVICE_SERIAL2]))

    serial, error = AdbShell.get_default_serial()

    self.assertEqual(error, None)
    self.assertEqual(serial, TEST_DEVICE_SERIAL2)

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_default_serial_serial_with_shell_metacharacters_error(
      self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_adb_devices_result([TEST_MALICIOUS_DEVICE_SERIALS[0]]))

    with self.assertRaises(ValueError):
      AdbShell.get_default_serial()

  @mock.patch("src.shell.poll_is_task_completed", autospec=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  def test_root_device_success(self, mock_subprocess_run,
                               mock_poll_is_task_completed):
    mock_subprocess_run.side_effect = [
        generate_mock_completed_process(),
        generate_adb_devices_result([TEST_DEVICE_SERIAL])
    ]
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))
    mock_poll_is_task_completed.return_value = True

    # No exception is expected to be thrown
    device.root_device()

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_root_device_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.root_device()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch("src.shell.poll_is_task_completed", autospec=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  def test_root_device_times_out_error(self, mock_subprocess_run,
                                       mock_poll_is_task_completed):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))
    mock_poll_is_task_completed.return_value = False

    with self.assertRaises(Exception) as e:
      device.root_device()

    self.assertEqual(
        str(e.exception),
        ("Device with serial %s took too long to"
         " reconnect after being rooted." % TEST_DEVICE_SERIAL))

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_root_device_and_adb_devices_fails_error(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = [
        generate_mock_completed_process(), TEST_EXCEPTION
    ]
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.root_device()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_remove_file_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    # No exception is expected to be thrown
    device.remove_file(TEST_FILE_PATH)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_remove_file_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.remove_file(TEST_FILE_PATH)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "Popen", autospec=True)
  def test_start_perfetto_trace_success(self, mock_subprocess_popen):
    # Mocking the return value of subprocess.Popen to ensure it's
    # not modified and returned by AndroidDevice.start_perfetto_trace
    mock_subprocess_popen.return_value = mock.Mock()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    mock_process = device.start_perfetto_trace("")

    # No exception is expected to be thrown
    self.assertEqual(mock_process.process, mock_subprocess_popen.return_value)

  @mock.patch.object(subprocess, "Popen", autospec=True)
  def test_start_perfetto_trace_failure(self, mock_subprocess_popen):
    mock_subprocess_popen.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.start_perfetto_trace("")

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "Popen", autospec=True)
  def test_start_simpleperf_trace_success(self, mock_subprocess_popen):
    # Mocking the return value of subprocess.Popen to ensure it's
    # not modified and returned by AndroidDevice.start_simpleperf_trace
    mock_subprocess_popen.return_value = mock.Mock()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))
    command = ProfilerCommand("profiler", "custom", None, None, 10000, None,
                              None, ["cpu-cycles"], None, None, None, None,
                              None, None, None, None, None, None, None, None,
                              None, "trace")
    mock_process = device.start_simpleperf_trace(command)

    # No exception is expected to be thrown
    self.assertEqual(mock_process.process, mock_subprocess_popen.return_value)

  @mock.patch.object(subprocess, "Popen", autospec=True)
  def test_start_simpleperf_trace_failure(self, mock_subprocess_popen):
    mock_subprocess_popen.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))
    command = ProfilerCommand("profiler", "custom", None, None, 10000, None,
                              None, ["cpu-cycles"], None, None, None, None,
                              None, None, None, None, None, None, None, None,
                              None, "trace")

    with self.assertRaises(Exception) as e:
      device.start_simpleperf_trace(command)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_pull_file_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    # No exception is expected to be thrown
    self.assertTrue(device.pull_file(TEST_FILE_PATH, TEST_FILE_PATH))

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_pull_file_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.pull_file(TEST_FILE_PATH, TEST_FILE_PATH)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_all_users_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = self.mock_users()

    users = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL)).get_all_users()

    self.assertEqual(users, [TEST_USER_ID_1, TEST_USER_ID_2])

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_all_users_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.get_all_users()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_user_exists_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = self.mock_users()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    error = device.user_exists(TEST_USER_ID_1)

    self.assertEqual(error, None)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_user_exists_and_user_does_not_exist_failure(self,
                                                       mock_subprocess_run):
    mock_subprocess_run.return_value = self.mock_users()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    error = device.user_exists(TEST_USER_ID_3)

    self.assertNotEqual(error, None)
    self.assertEqual(error.message,
                     ("User ID %s does not exist on device with"
                      " serial %s." % (TEST_USER_ID_3, TEST_DEVICE_SERIAL)))
    self.assertEqual(error.suggestion,
                     ("Select from one of the following user IDs on device with"
                      " serial %s: %s, %s" %
                      (TEST_DEVICE_SERIAL, TEST_USER_ID_1, TEST_USER_ID_2)))

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_user_exists_and_get_all_users_fails_error(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.user_exists(TEST_USER_ID_1)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_current_user_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process(
        stdout_string=b'%d\n' % TEST_USER_ID_1)
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    user = device.get_current_user()

    self.assertEqual(user, TEST_USER_ID_1)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_current_user_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.get_current_user()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_perform_user_switch_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    # No exception is expected to be thrown
    device.perform_user_switch(TEST_USER_ID_1)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_perform_user_switch_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.perform_user_switch(TEST_USER_ID_1)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_write_to_file_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    # No exception is expected to be thrown
    device.write_to_file(TEST_FILE_PATH, TEST_STRING_FILE)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_write_to_file_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.write_to_file(TEST_FILE_PATH, TEST_STRING_FILE)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_set_prop_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    # No exception is expected to be thrown
    device.set_prop(TEST_PROP, TEST_PROP_VALUE)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_set_prop_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.set_prop(TEST_PROP, TEST_PROP_VALUE)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_clear_prop_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    device.clear_prop(TEST_PROP)

    self.assertEqual(mock_subprocess_run.call_args.args[0], [
        "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop", TEST_PROP, "\"\""
    ])

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_set_traced_relay_enable_sets_hypervisor_prop(self,
                                                        mock_subprocess_run):
    mock_subprocess_run.side_effect = [
        generate_mock_completed_process(),  # ls traced_relay
        generate_mock_completed_process(),  # test -x traced_relay
        generate_mock_completed_process(stdout_string=b"\n"),  # getprop
        generate_mock_completed_process(),  # setprop ro.traced.hypervisor
        generate_mock_completed_process(),  # setprop traced_relay.relay_port
        generate_mock_completed_process(),  # setprop persist.traced.enable
    ]
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))
    tmp_stdout = io.StringIO()

    with redirect_stdout(tmp_stdout):
      error = device.set_traced_relay("vsock://4:30001")

    self.assertIsNone(error)
    self.assertIn(f'Setting sysprop "{TRACED_HYPERVISOR_PROP}" to "true".',
                  tmp_stdout.getvalue())
    self.assertEqual(
        [call.args[0] for call in mock_subprocess_run.call_args_list], [
            ["adb", "-s", TEST_DEVICE_SERIAL, "shell", "ls", TRACED_RELAY_FILE],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "test", "-x",
                TRACED_RELAY_FILE
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "getprop",
                TRACED_HYPERVISOR_PROP
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_HYPERVISOR_PROP, "true"
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_RELAY_PORT_PROP, "vsock://4:30001"
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_ENABLE_PROP, "2"
            ],
        ])

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_set_traced_relay_enable_with_machine_name_and_hypervisor_set(
      self, mock_subprocess_run):
    mock_subprocess_run.side_effect = [
        generate_mock_completed_process(),  # ls traced_relay
        generate_mock_completed_process(),  # test -x traced_relay
        generate_mock_completed_process(),  # setprop traced.machine_name
        generate_mock_completed_process(stdout_string=b"true\n"),  # getprop
        generate_mock_completed_process(),  # setprop traced_relay.relay_port
        generate_mock_completed_process(),  # setprop persist.traced.enable
    ]
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))
    tmp_stdout = io.StringIO()

    with redirect_stdout(tmp_stdout):
      error = device.set_traced_relay("0.0.0.0:30001", "guest_name")

    self.assertIsNone(error)
    self.assertEqual(tmp_stdout.getvalue(), "")
    self.assertEqual(
        [call.args[0] for call in mock_subprocess_run.call_args_list], [
            ["adb", "-s", TEST_DEVICE_SERIAL, "shell", "ls", TRACED_RELAY_FILE],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "test", "-x",
                TRACED_RELAY_FILE
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_MACHINE_NAME_PROP, "guest_name"
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "getprop",
                TRACED_HYPERVISOR_PROP
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_RELAY_PORT_PROP, "0.0.0.0:30001"
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_ENABLE_PROP, "2"
            ],
        ])

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_set_traced_relay_enable_missing_binary_error(self,
                                                        mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process(
        returncode=ShellExitCodes.EX_FAILURE.value)
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    error = device.set_traced_relay("vsock://4:30001")

    self.assertIsNotNone(error)
    self.assertEqual(error.message,
                     "traced_relay binary is missing on secondary VM.")
    self.assertEqual(
        error.suggestion,
        "The secondary VM's Android build does not include traced_relay. "
        "Skipping VM unified tracing configuration.")
    self.assertEqual(
        [call.args[0] for call in mock_subprocess_run.call_args_list], [
            ["adb", "-s", TEST_DEVICE_SERIAL, "shell", "ls", TRACED_RELAY_FILE],
        ])

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_set_traced_relay_enable_not_executable_error(self,
                                                        mock_subprocess_run):
    mock_subprocess_run.side_effect = [
        generate_mock_completed_process(),  # ls traced_relay
        generate_mock_completed_process(
            returncode=ShellExitCodes.EX_FAILURE.value),  # test -x
    ]
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    error = device.set_traced_relay("vsock://4:30001")

    self.assertIsNotNone(error)
    self.assertEqual(error.message,
                     "traced_relay binary is not executable on secondary VM.")
    self.assertEqual(
        error.suggestion,
        "The traced_relay binary exists but lacks executable permissions. "
        "Skipping VM unified tracing configuration.")
    self.assertEqual(
        [call.args[0] for call in mock_subprocess_run.call_args_list], [
            ["adb", "-s", TEST_DEVICE_SERIAL, "shell", "ls", TRACED_RELAY_FILE],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "test", "-x",
                TRACED_RELAY_FILE
            ],
        ])

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_set_traced_relay_disable(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    error = device.set_traced_relay(None)

    self.assertIsNone(error)
    self.assertEqual(
        [call.args[0] for call in mock_subprocess_run.call_args_list], [
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_ENABLE_PROP, "1"
            ],
        ])

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_set_traced_producer_relay_port_enable(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    error = device.set_traced_producer_relay_port("vsock://-1:30001")

    self.assertIsNone(error)
    self.assertEqual(
        [call.args[0] for call in mock_subprocess_run.call_args_list], [
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_ENABLE_PROP, "0"
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_RELAY_PRODUCER_PORT_PROP, "vsock://-1:30001"
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_ENABLE_PROP, "1"
            ],
        ])

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_set_traced_producer_relay_port_enable_with_machine_name(
      self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    error = device.set_traced_producer_relay_port("0.0.0.0:30001", "main")

    self.assertIsNone(error)
    self.assertEqual(
        [call.args[0] for call in mock_subprocess_run.call_args_list], [
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_ENABLE_PROP, "0"
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_MACHINE_NAME_PROP, "main"
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_RELAY_PRODUCER_PORT_PROP, "0.0.0.0:30001"
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_ENABLE_PROP, "1"
            ],
        ])

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_set_traced_producer_relay_port_disable(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    error = device.set_traced_producer_relay_port(None)

    self.assertIsNone(error)
    self.assertEqual(
        [call.args[0] for call in mock_subprocess_run.call_args_list], [
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_ENABLE_PROP, "0"
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_RELAY_PRODUCER_PORT_PROP, "\"\""
            ],
            [
                "adb", "-s", TEST_DEVICE_SERIAL, "shell", "setprop",
                TRACED_ENABLE_PROP, "1"
            ],
        ])

  @mock.patch("src.shell.poll_is_task_completed", autospec=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  def test_reboot_success(self, mock_subprocess_run,
                          mock_poll_is_task_completed):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))
    mock_poll_is_task_completed.return_value = True

    # No exception is expected to be thrown
    device.reboot()

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_reboot_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.reboot()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_wait_for_device_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    # No exception is expected to be thrown
    device.wait_for_device()

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_wait_for_device_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.wait_for_device()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_is_boot_completed_and_is_completed(self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_mock_completed_process(BOOT_COMPLETE_OUTPUT))
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    is_completed = device.is_boot_completed()

    self.assertEqual(is_completed, True)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_is_boot_completed_and_is_not_completed(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    is_completed = device.is_boot_completed()

    self.assertFalse(is_completed)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_is_boot_completed_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.is_boot_completed()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch("src.device.poll_is_task_completed", autospec=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  def test_wait_for_boot_to_complete_success(self, mock_subprocess_run,
                                             mock_poll_is_task_completed):
    mock_subprocess_run.return_value = (
        generate_mock_completed_process(BOOT_COMPLETE_OUTPUT))
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))
    mock_poll_is_task_completed.return_value = True

    # No exception is expected to be thrown
    device.wait_for_boot_to_complete()

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_wait_for_boot_to_complete_and_is_boot_completed_fails_error(
      self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.wait_for_boot_to_complete()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch("src.device.poll_is_task_completed", autospec=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  def test_wait_for_boot_to_complete_times_out_error(
      self, mock_subprocess_run, mock_poll_is_task_completed):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))
    mock_poll_is_task_completed.return_value = False

    with self.assertRaises(Exception) as e:
      device.wait_for_boot_to_complete()

    self.assertEqual(
        str(e.exception), ("Device with serial %s took too long to"
                           " finish rebooting." % TEST_DEVICE_SERIAL))

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_packages_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = self.mock_packages()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    packages = device.get_packages()

    self.assertEqual(packages, [TEST_PACKAGE_1, TEST_PACKAGE_2])

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_packages_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.get_packages()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_pid_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process(
        TEST_PID_OUTPUT)
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    process_id = device.get_pid(TEST_PACKAGE_1)

    self.assertEqual(process_id, "8241")

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_pid_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.get_pid(TEST_PACKAGE_1)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_package_running(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process(
        TEST_PID_OUTPUT)
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    is_running = device.is_process_running(TEST_PACKAGE_1)

    self.assertEqual(is_running, True)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_package_not_running(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    is_running = device.is_process_running(TEST_PACKAGE_1)

    self.assertFalse(is_running)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_package_running_and_get_pid_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.is_process_running(TEST_PACKAGE_1)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_start_package_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    error = device.start_package(TEST_PACKAGE_1)

    self.assertEqual(error, None)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_start_package_fails_with_service_app(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process(
        stderr_string=b'%s\n' % TEST_FAILURE_MSG.encode("utf-8"))
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    error = device.start_package(TEST_PACKAGE_1)

    self.assertNotEqual(error, None)
    self.assertEqual(error.message,
                     ("Cannot start package %s on device with"
                      " serial %s because %s is a service"
                      " package, which doesn't implement a MAIN"
                      " activity." %
                      (TEST_PACKAGE_1, TEST_DEVICE_SERIAL, TEST_PACKAGE_1)))
    self.assertEqual(error.suggestion, None)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_start_package_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.start_package(TEST_PACKAGE_1)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_kill_process_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process(
        TEST_PID_OUTPUT)
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    # No exception is expected to be thrown
    device.kill_process(TEST_PACKAGE_1)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_kill_process_and_get_pid_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.kill_process(TEST_PACKAGE_1)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_kill_process_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = [
        generate_mock_completed_process(TEST_PID_OUTPUT), TEST_EXCEPTION
    ]
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.kill_process(TEST_PACKAGE_1)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_force_stop_package_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    # No exception is expected to be thrown
    device.force_stop_package(TEST_PACKAGE_1)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_force_stop_package_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.force_stop_package(TEST_PACKAGE_1)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_prop_success(self, mock_subprocess_run):
    test_prop_value = ANDROID_SDK_VERSION_T
    mock_subprocess_run.return_value = generate_mock_completed_process(
        stdout_string=b'%d\n' % test_prop_value)
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    prop_value = int(device.get_prop(TEST_PROP))

    self.assertEqual(prop_value, test_prop_value)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_prop_package_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.get_prop(TEST_PROP)

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_android_sdk_version_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process(
        stdout_string=b'%d\n' % ANDROID_SDK_VERSION_T)
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    prop_value = device.get_android_sdk_version()

    self.assertEqual(prop_value, ANDROID_SDK_VERSION_T)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_android_sdk_version_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.get_android_sdk_version()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @parameterized([
      (b'Perfetto v54.0 (N/A)\n', PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT),
      (b'Perfetto v54.1-deadbeef0 (deadbeef03c641e4b4ea9cf38e9b5696670175a9)\n',
       (54, 1)),
      (b'Perfetto v54 (N/A)\n', PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT),
      (b'Perfetto v0.0 (unknown)\n', (0, 0)),
  ])
  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_perfetto_version_success(self, test_case, mock_subprocess_run):
    version_output, expected_version = test_case
    mock_subprocess_run.return_value = generate_mock_completed_process(
        stdout_string=version_output)
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    perfetto_version = device.get_perfetto_version()

    self.assertEqual(perfetto_version, expected_version)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_perfetto_version_invalid_output(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process(
        stdout_string=b'unexpected output\n')
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(ValueError):
      device.get_perfetto_version()

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_perfetto_version_failure(self, mock_subprocess_run):
    mock_subprocess_run.side_effect = TEST_EXCEPTION
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    with self.assertRaises(Exception) as e:
      device.get_perfetto_version()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_simpleperf_event_exists_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_mock_completed_process(b'List of software events:\n  '
                                        b'alignment-faults\n  '
                                        b'context-switches\n  '
                                        b'cpu-clock\n  '
                                        b'cpu-migrations\n  '
                                        b'emulation-faults\n  '
                                        b'major-faults\n  '
                                        b'minor-faults\n  page-faults\n  '
                                        b'task-clock'))
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    events = ["cpu-clock", "minor-faults"]
    # No exception is expected to be thrown
    error = device.simpleperf_event_exists(events)

    self.assertEqual(error, None)
    # Check that the list passed to the function is unchanged
    self.assertEqual(events, ["cpu-clock", "minor-faults"])

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_simpleperf_event_exists_failure(self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_mock_completed_process(b'List of software events:\n  '
                                        b'alignment-faults\n  '
                                        b'context-switches\n  '
                                        b'cpu-clock\n  '
                                        b'cpu-migrations\n  '
                                        b'emulation-faults\n  '
                                        b'major-faults\n  '
                                        b'minor-faults\n  page-faults\n  '
                                        b'task-clock'))
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    error = device.simpleperf_event_exists(
        ["cpu-clock", "minor-faults", "List"])

    self.assertEqual(
        error.message, "The following simpleperf event(s) are "
        "invalid: ['List'].")
    self.assertEqual(
        error.suggestion, "Run adb shell simpleperf list to"
        " see valid simpleperf events.")

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_simpleperf_not_installed(self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_mock_completed_process(
            returncode=ShellExitCodes.EX_FAILURE.value))
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    error = device.simpleperf_event_exists(
        ["cpu-clock", "minor-faults", "List"])

    self.assertEqual(error.message, "Simpleperf was not found in the device.")
    self.assertEqual(error.suggestion,
                     "Push the simpleperf binary to the device.")

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_file_exists_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    self.assertTrue(device.file_exists("perfetto"))

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_file_exists_failure(self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_mock_completed_process(
            returncode=ShellExitCodes.EX_FAILURE.value))
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    self.assertFalse(device.file_exists("perfetto"))

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_is_executable_success(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    self.assertTrue(device.is_executable(TRACED_RELAY_FILE))

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_is_executable_failure(self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_mock_completed_process(
            returncode=ShellExitCodes.EX_FAILURE.value))
    device = AndroidDevice(AdbShell(TEST_DEVICE_SERIAL))

    self.assertFalse(device.is_executable(TRACED_RELAY_FILE))

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_adb_exists(self, mock_subprocess_run):
    mock_subprocess_run.return_value = (
        generate_mock_completed_process(
            returncode=ShellExitCodes.EX_NOTFOUND.value))

    self.assertFalse(AdbShell.adb_exists())

  def test_get_shell_unsupported_uri_scheme(self):
    tmp_stderr = io.StringIO()
    with redirect_stderr(tmp_stderr):
      run_cli("torq --serial http://localhost:8080")

    output = tmp_stderr.getvalue()
    self.assertIn("The URI scheme 'http' is not supported.", output)
    self.assertIn("The only supported URI schemes are 'ssh' and 'tty'.", output)

  @mock.patch("src.torq.execute_command", autospec=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  def test_get_shell_adb_tcp_connection(self, mock_subprocess_run,
                                        mock_execute_command):
    mock_subprocess_run.return_value = (
        generate_adb_devices_result(["localhost:5558"]))
    mock_execute_command.return_value = None

    tmp_stderr = io.StringIO()
    with redirect_stderr(tmp_stderr):
      run_cli("torq --serial localhost:5558")

    output = tmp_stderr.getvalue()
    self.assertEqual(output, "")
    self.assertTrue(mock_execute_command.called)
    self.assertIsInstance(mock_execute_command.call_args[0][1], AndroidDevice)
    self.assertEqual(mock_execute_command.call_args[0][1].id(),
                     "localhost:5558")

  @mock.patch("src.torq.execute_command", autospec=True)
  @mock.patch("src.shell.run_subprocess", autospec=True)
  def test_ssh_shell_get_os_qnx(self, mock_run_subprocess,
                                mock_execute_command):
    mock_run_subprocess.return_value = generate_mock_completed_process(b"QNX\n")
    mock_execute_command.return_value = None

    tmp_stderr = io.StringIO()
    with redirect_stderr(tmp_stderr):
      run_cli("torq --serial ssh://root@172.12.345.678")

    output = tmp_stderr.getvalue()
    self.assertEqual(output, "")

    mock_run_subprocess.assert_called_with(
        ["ssh", "root@172.12.345.678", "PATH=$PATH:/ifs/bin:/mnt/bin; uname"],
        [ShellExitCodes.EX_FAILURE, ShellExitCodes.EX_NOTFOUND], None, None,
        None, None, True, False, None, None, None, None, None, None, None)

    self.assertTrue(mock_execute_command.called)
    self.assertIsInstance(mock_execute_command.call_args[0][1], QnxDevice)

  @mock.patch("src.shell.run_subprocess", autospec=True)
  def test_ssh_shell_get_os_unknown(self, mock_run_subprocess):
    mock_run_subprocess.return_value = generate_mock_completed_process(
        b"Linux\n")

    tmp_stderr = io.StringIO()
    with redirect_stderr(tmp_stderr):
      run_cli("torq --serial ssh://user@172.12.345.678:2222")

    output = tmp_stderr.getvalue()
    self.assertIn(
        "Device 'ssh://user@172.12.345.678:2222' runs an unsupported operating system.",
        output)
    self.assertIn("The supported operating systems are: Android, Qnx", output)

  @mock.patch("src.shell.run_subprocess", autospec=True)
  def test_ssh_shell_get_os_failure(self, mock_run_subprocess):
    mock_run_subprocess.return_value = generate_mock_completed_process(
        returncode=ShellExitCodes.EX_FAILURE.value)

    with self.assertRaises(Exception) as e:
      run_cli("torq --serial ssh://root@172.12.345.678")

    self.assertEqual(e.exception.args[0],
                     "SshShell: failed to get the os: error: 1")

  @mock.patch("src.torq.execute_command", autospec=True)
  @mock.patch("src.shell.run_subprocess", autospec=True)
  def test_tty_shell_get_os_qnx(self, mock_run_subprocess,
                                mock_execute_command):
    mock_run_subprocess.return_value = generate_mock_completed_process(b"QNX\n")
    mock_execute_command.return_value = None

    tmp_stderr = io.StringIO()
    with redirect_stderr(tmp_stderr):
      run_cli("torq --serial tty:///dev/ttyUSB0")

    output = tmp_stderr.getvalue()
    self.assertEqual(output, "")

    mock_run_subprocess.assert_called_with(
        ["torq-serial", "-d", "/dev/ttyUSB0", "-c", "uname"],
        [ShellExitCodes.EX_FAILURE, ShellExitCodes.EX_NOTFOUND], None, None,
        None, None, True, False, None, None, None, None, None, None, None)

    self.assertTrue(mock_execute_command.called)
    self.assertIsInstance(mock_execute_command.call_args[0][1], QnxDevice)

  @mock.patch("src.shell.run_subprocess", autospec=True)
  def test_tty_shell_get_os_unknown(self, mock_run_subprocess):
    mock_run_subprocess.return_value = generate_mock_completed_process(
        b"Linux\n")

    tmp_stderr = io.StringIO()
    with redirect_stderr(tmp_stderr):
      run_cli("torq --serial tty:///dev/ttyUSB0")

    output = tmp_stderr.getvalue()
    self.assertIn(
        "Device 'tty:///dev/ttyUSB0' runs an unsupported operating system.",
        output)
    self.assertIn("The supported operating systems are: Android, Qnx", output)

  @mock.patch("src.shell.run_subprocess", autospec=True)
  def test_tty_shell_get_os_failure(self, mock_run_subprocess):
    mock_run_subprocess.return_value = generate_mock_completed_process(
        returncode=ShellExitCodes.EX_FAILURE.value)

    with self.assertRaises(Exception) as e:
      run_cli("torq --serial tty:///dev/ttyUSB0")

    self.assertEqual(e.exception.args[0],
                     "TtyShell: failed to get the OS (exitcode: 1):\n")

  def test_qnx_set_traced_relay_enable(self):
    mock_shell = mock.create_autospec(Shell, instance=True)
    mock_shell.run.return_value = generate_mock_completed_process(
        stdout_string=b"pid\n1234\n")
    device = QnxDevice(mock_shell)

    error = device.set_traced_relay("vsock://4:30001")

    self.assertIsNone(error)
    self.assertEqual([call.args[0] for call in mock_shell.run.call_args_list], [
        [f"{QnxDevice.QNX_PATH_ENV}; pidin -p tracelogger -f a"],
        [f"{QnxDevice.QNX_PATH_ENV}; kill -SIGTERM 1234"],
        [f"{QnxDevice.QNX_PATH_ENV}; pidin -p traced -f a"],
        [f"{QnxDevice.QNX_PATH_ENV}; kill -SIGTERM 1234"],
        [f"{QnxDevice.QNX_PATH_ENV}; pidin -p traced_relay -f a"],
        [f"{QnxDevice.QNX_PATH_ENV}; kill -SIGTERM 1234"],
        [f"{QnxDevice.QNX_PATH_ENV}; pidin -p traced_qnx_probes -f a"],
        [f"{QnxDevice.QNX_PATH_ENV}; kill -SIGTERM 1234"],
    ])
    self.assertEqual(mock_shell.popen.call_args_list, [
        mock.call(
            f"{QnxDevice.QNX_PATH_ENV}; "
            "PERFETTO_RELAY_SOCK_NAME=vsock://4:30001 traced_relay",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL),
        mock.call(
            f"{QnxDevice.QNX_PATH_ENV}; traced_qnx_probes",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL),
    ])

  def test_qnx_set_traced_relay_enable_with_machine_name(self):
    mock_shell = mock.create_autospec(Shell, instance=True)
    mock_shell.run.return_value = generate_mock_completed_process(
        stdout_string=b"pid\n")
    device = QnxDevice(mock_shell)

    error = device.set_traced_relay("0.0.0.0:30001", "qnx_guest")

    self.assertIsNone(error)
    self.assertEqual(mock_shell.popen.call_args_list, [
        mock.call(
            f"{QnxDevice.QNX_PATH_ENV}; "
            "PERFETTO_MACHINE_NAME=qnx_guest "
            "PERFETTO_RELAY_SOCK_NAME=0.0.0.0:30001 traced_relay",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL),
        mock.call(
            f"{QnxDevice.QNX_PATH_ENV}; traced_qnx_probes",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL),
    ])

  def test_qnx_set_traced_relay_disable(self):
    mock_shell = mock.create_autospec(Shell, instance=True)
    mock_shell.run.return_value = generate_mock_completed_process(
        stdout_string=b"pid\n")
    device = QnxDevice(mock_shell)

    error = device.set_traced_relay(None)

    self.assertIsNone(error)
    self.assertEqual(mock_shell.popen.call_args_list, [
        mock.call(
            f"{QnxDevice.QNX_PATH_ENV}; "
            "PERFETTO_PRODUCER_SOCK_NAME=/tmp/perfetto-producer traced",
            stderr=subprocess.DEVNULL),
        mock.call(
            f"{QnxDevice.QNX_PATH_ENV}; traced_qnx_probes",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL),
    ])

  def test_qnx_set_traced_producer_relay_port_enable(self):
    mock_shell = mock.create_autospec(Shell, instance=True)
    mock_shell.run.return_value = generate_mock_completed_process(
        stdout_string=b"pid\n1234\n")
    device = QnxDevice(mock_shell)

    error = device.set_traced_producer_relay_port("vsock://-1:30001")

    self.assertIsNone(error)
    self.assertEqual([call.args[0] for call in mock_shell.run.call_args_list], [
        [f"{QnxDevice.QNX_PATH_ENV}; pidin -p tracelogger -f a"],
        [f"{QnxDevice.QNX_PATH_ENV}; kill -SIGTERM 1234"],
        [f"{QnxDevice.QNX_PATH_ENV}; pidin -p traced_relay -f a"],
        [f"{QnxDevice.QNX_PATH_ENV}; kill -SIGTERM 1234"],
        [f"{QnxDevice.QNX_PATH_ENV}; pidin -p traced -f a"],
        [f"{QnxDevice.QNX_PATH_ENV}; kill -SIGTERM 1234"],
        [f"{QnxDevice.QNX_PATH_ENV}; pidin -p traced_qnx_probes -f a"],
        [f"{QnxDevice.QNX_PATH_ENV}; kill -SIGTERM 1234"],
    ])
    self.assertEqual(mock_shell.popen.call_args_list, [
        mock.call(
            f"{QnxDevice.QNX_PATH_ENV}; "
            "PERFETTO_PRODUCER_SOCK_NAME=/tmp/perfetto-producer,vsock://-1:30001 "
            "traced --enable-relay-endpoint",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL),
        mock.call(
            f"{QnxDevice.QNX_PATH_ENV}; traced_qnx_probes",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL),
    ])

  def test_qnx_set_traced_producer_relay_port_enable_with_machine_name(self):
    mock_shell = mock.create_autospec(Shell, instance=True)
    mock_shell.run.return_value = generate_mock_completed_process(
        stdout_string=b"pid\n")
    device = QnxDevice(mock_shell)

    error = device.set_traced_producer_relay_port("0.0.0.0:30001",
                                                  "qnx_primary")

    self.assertIsNone(error)
    self.assertEqual(mock_shell.popen.call_args_list, [
        mock.call(
            f"{QnxDevice.QNX_PATH_ENV}; "
            "PERFETTO_PRODUCER_SOCK_NAME=/tmp/perfetto-producer,0.0.0.0:30001 "
            "PERFETTO_MACHINE_NAME=qnx_primary "
            "traced --enable-relay-endpoint",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL),
        mock.call(
            f"{QnxDevice.QNX_PATH_ENV}; traced_qnx_probes",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL),
    ])

  def test_qnx_set_traced_producer_relay_port_disable(self):
    mock_shell = mock.create_autospec(Shell, instance=True)
    mock_shell.run.return_value = generate_mock_completed_process(
        stdout_string=b"pid\n")
    device = QnxDevice(mock_shell)

    error = device.set_traced_producer_relay_port(None)

    self.assertIsNone(error)
    self.assertEqual(mock_shell.popen.call_args_list, [
        mock.call(
            f"{QnxDevice.QNX_PATH_ENV}; "
            "PERFETTO_PRODUCER_SOCK_NAME=/tmp/perfetto-producer traced ",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL),
        mock.call(
            f"{QnxDevice.QNX_PATH_ENV}; traced_qnx_probes",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL),
    ])

  def test_qnx_get_perfetto_version_success(self):
    mock_shell = mock.create_autospec(Shell, instance=True)
    mock_shell.run.return_value = generate_mock_completed_process(
        stdout_string=b"Perfetto v54.0-abcdef0 (abcdef0)\n")
    device = QnxDevice(mock_shell)

    perfetto_version = device.get_perfetto_version()

    self.assertEqual(perfetto_version, PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)
    mock_shell.run.assert_called_once_with(
        [f"{QnxDevice.QNX_PATH_ENV}; perfetto --version"], capture_output=True)

  def test_qnx_get_perfetto_version_failure(self):
    mock_shell = mock.create_autospec(Shell, instance=True)
    mock_shell.run.side_effect = TEST_EXCEPTION
    device = QnxDevice(mock_shell)

    with self.assertRaises(Exception) as e:
      device.get_perfetto_version()

    self.assertEqual(str(e.exception), TEST_FAILURE_MSG)


if __name__ == '__main__':
  unittest.main()
