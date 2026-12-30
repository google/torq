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

import math
import re
from abc import ABC, abstractmethod
from subprocess import DEVNULL
from .base import ValidationError
from .shell import AdbShell, OsCodes, get_shell
from .utils import (PERFETTO_TRACE_FILE, poll_is_task_completed,
                    POLLING_INTERVAL_SECS, ShellExitCodes)

ANDROID_SYSTEM_USER_ID = 0
BOOT_COMPLETED_TIME_OUT_SECS = 30
SIMPLEPERF_TRACE_FILE = "/tmp/simpleperf-traces/perf.data"
TRACED_ENABLE_PROP = "persist.traced.enable"
TRACED_MACHINE_NAME_PROP = "traced.machine_name"
TRACED_RELAY_PRODUCER_PORT_PROP = "traced.relay_producer_port"
TRACED_RELAY_PORT_PROP = "traced_relay.relay_port"
TRACED_HYPERVISOR_PROP = "ro.traced.hypervisor"
TRACED_RELAY_FILE = "/system/bin/traced_relay"
PERFETTO_VERSION_REGEX = re.compile(r"Perfetto\s+v(\d+)(?:\.(\d+))?")


def _parse_perfetto_version(version_output):
  match = PERFETTO_VERSION_REGEX.search(version_output)
  if match is None:
    raise ValueError(
        f"Failed to parse Perfetto version from output: {version_output!r}")
  major = int(match.group(1))
  minor = int(match.group(2)) if match.group(2) is not None else 0
  return (major, minor)


def get_device(serial, is_device_required):
  device = None
  if serial is not None:
    shell, error = get_shell(serial)
    if error is not None:
      return None, error
    match shell.get_os():
      case OsCodes.OS_ANDROID:
        device = AndroidDevice(shell)
      case OsCodes.OS_QNX:
        device = QnxDevice(shell)
      case _:
        return None, ValidationError(
            f"Device '{serial}' runs an unsupported operating system.",
            f"The supported operating systems are: {', '.join(OsCodes.get_supported_os_names())}."
        )
  else:
    # If no serial passed we default to Android
    serial, error = AdbShell.get_default_serial()
    if error is None:
      device = AndroidDevice(AdbShell(serial))
    elif is_device_required:
      return None, error
  return device, None


class Device(ABC):
  """
  Abstract base class representing a device
  """

  def __init__(self, shell):
    assert shell is not None, "shell cannot be None"
    self.shell = shell

  @abstractmethod
  def id(self):
    raise NotImplementedError

  @abstractmethod
  def os(self):
    raise NotImplementedError

  @abstractmethod
  def root_device(self):
    raise NotImplementedError

  @abstractmethod
  def send_signal(self, process_name, signal):
    raise NotImplementedError

  @abstractmethod
  def kill_process(self, process_name):
    raise NotImplementedError

  @abstractmethod
  def file_exists(self, filepath):
    raise NotImplementedError

  @abstractmethod
  def pull_file(self, filepath, host_file):
    raise NotImplementedError

  @abstractmethod
  def remove_file(self, filepath):
    raise NotImplementedError

  @abstractmethod
  def is_process_running(self, process_name):
    raise NotImplementedError

  @abstractmethod
  def get_current_user(self):
    raise NotImplementedError

  @abstractmethod
  def setup_perfetto(self):
    raise NotImplementedError

  @abstractmethod
  def start_perfetto_trace(self, config):
    raise NotImplementedError

  @abstractmethod
  def get_perfetto_version(self):
    raise NotImplementedError

  @abstractmethod
  def set_traced_relay(self, relay_port, machine_name=None):
    """Configures traced_relay, or disables it when relay_port is None.

    Returns a ValidationError on failure, or None on success.
    """
    raise NotImplementedError

  @abstractmethod
  def set_traced_producer_relay_port(self,
                                     relay_producer_port,
                                     machine_name=None):
    """Configures traced's relay producer port, or disables it if None.

    Returns a ValidationError on failure, or None on success.
    """
    raise NotImplementedError


class AndroidDevice(Device):
  """
  Class representing a device. APIs interact with the current device through
  the adb bridge.
  """

  def id(self):
    return self.shell.id()

  def os(self):
    return OsCodes.OS_ANDROID

  def root_device(self):
    self.shell.run(["root"])
    if not self.shell.wait_for_device():
      raise Exception(("Device with serial %s took too long to reconnect after"
                       " being rooted." % self.shell.id()))

  def remove_file(self, filepath):
    output = self.shell.run(["shell", "rm", filepath],
                            capture_output=True,
                            ignore_returncodes=[ShellExitCodes.EX_FAILURE])
    return not output.returncode

  def file_exists(self, file):
    output = self.shell.run(["shell", "ls", file],
                            capture_output=True,
                            ignore_returncodes=[ShellExitCodes.EX_FAILURE])
    return not output.returncode

  def is_executable(self, filepath):
    output = self.shell.run(["shell", "test", "-x", filepath],
                            capture_output=True,
                            ignore_returncodes=[ShellExitCodes.EX_FAILURE])
    return not output.returncode

  def setup_perfetto(self):
    # Perfetto runs by default in Android
    pass

  def start_perfetto_trace(self, config):
    return self.shell.popen("shell perfetto -c - --txt -o "
                            f"{PERFETTO_TRACE_FILE} " + config)

  def trigger_perfetto(self, trigger_name):
    self.shell.run(["shell", "trigger_perfetto", trigger_name])

  def start_simpleperf_trace(self, command):
    events_param = "-e " + ",".join(command.simpleperf_event)
    duration = ""
    if command.dur_ms is not None:
      duration = "--duration %d" % int(math.ceil(command.dur_ms / 1000))
    return self.shell.popen([
        "shell", "simpleperf", "record", "-a", "-f", "1000", "--exclude-perf",
        "--post-unwind=yes", "-m", "8192", "-g", duration, events_param, "-o",
        SIMPLEPERF_TRACE_FILE
    ])

  def pull_file(self, filepath, host_file):
    output = self.shell.run(["pull", filepath, host_file],
                            capture_output=True,
                            ignore_returncodes=[ShellExitCodes.EX_FAILURE])
    return not output.returncode

  def get_all_users(self):
    command_output = self.shell.run(["shell", "pm", "list", "users"],
                                    capture_output=True)
    output_lines = command_output.stdout.decode("utf-8").split("\n")[1:-1]
    return [
        int((line.split("{", 1)[1]).split(":", 1)[0]) for line in output_lines
    ]

  def user_exists(self, user):
    users = self.get_all_users()
    if user not in users:
      return ValidationError(("User ID %s does not exist on device with serial"
                              " %s." % (user, self.shell.id())),
                             ("Select from one of the following user IDs on"
                              " device with serial %s: %s" %
                              (self.shell.id(), ", ".join(map(str, users)))))
    return None

  def get_current_user(self):
    command_output = self.shell.run(["shell", "am", "get-current-user"],
                                    capture_output=True)
    return int(command_output.stdout.decode("utf-8").split()[0])

  def get_system_user(self):
    return ANDROID_SYSTEM_USER_ID

  def perform_user_switch(self, user):
    self.shell.run(["shell", "am", "switch-user", str(user)])

  def is_headless_system_user_mode(self):
    is_hsum_user_value = self.get_prop("ro.fw.mu.headless_system_user").lower()
    return is_hsum_user_value in ("true", "1")

  def write_to_file(self, file_path, host_file_string):
    self.shell.run(["shell", f"cat > {file_path} {host_file_string}"])

  def set_prop(self, prop, value):
    self.shell.run(["shell", "setprop", prop, value])

  def clear_prop(self, prop):
    self.shell.run(["shell", "setprop", prop, "\"\""])

  def set_traced_relay(self, relay_port, machine_name=None):
    if relay_port is None:
      self.set_prop(TRACED_ENABLE_PROP, "1")
      return None

    if not self.file_exists(TRACED_RELAY_FILE):
      return ValidationError(
          "traced_relay binary is missing on secondary VM.",
          "The secondary VM's Android build does not include traced_relay. Skipping VM unified tracing configuration."
      )

    if not self.is_executable(TRACED_RELAY_FILE):
      return ValidationError(
          "traced_relay binary is not executable on secondary VM.",
          "The traced_relay binary exists but lacks executable permissions. Skipping VM unified tracing configuration."
      )

    if machine_name:
      self.set_prop(TRACED_MACHINE_NAME_PROP, machine_name)
    if len(self.get_prop(TRACED_HYPERVISOR_PROP)) == 0:
      # Traced_relay can only be used in virtualized environments,
      # therefore set the |TRACED_HYPERVISOR_PROP| to true if
      # enabling traced_relay.
      print(f"Setting sysprop \"{TRACED_HYPERVISOR_PROP}\" to \"true\".")
      self.set_prop(TRACED_HYPERVISOR_PROP, "true")
    self.set_prop(TRACED_RELAY_PORT_PROP, relay_port)
    self.set_prop(TRACED_ENABLE_PROP, "2")
    return None

  def set_traced_producer_relay_port(self,
                                     relay_producer_port,
                                     machine_name=None):
    self.set_prop(TRACED_ENABLE_PROP, "0")
    if relay_producer_port is not None:
      if machine_name:
        self.set_prop(TRACED_MACHINE_NAME_PROP, machine_name)
      self.set_prop(TRACED_RELAY_PRODUCER_PORT_PROP, relay_producer_port)
    else:
      self.clear_prop(TRACED_RELAY_PRODUCER_PORT_PROP)
    self.set_prop(TRACED_ENABLE_PROP, "1")
    return None

  def reboot(self):
    self.shell.run(["reboot"])
    if not self.shell.wait_for_device(timeout=BOOT_COMPLETED_TIME_OUT_SECS):
      raise Exception(("Device with serial %s took too long to start"
                       " rebooting." % self.shell.id()))

  def wait_for_device(self):
    self.shell.run(["wait-for-device"])

  def is_boot_completed(self):
    command_output = self.shell.run(["shell", "getprop", "sys.boot_completed"],
                                    capture_output=True)
    return command_output.stdout.decode("utf-8").strip() == "1"

  def wait_for_boot_to_complete(self):
    if not poll_is_task_completed(BOOT_COMPLETED_TIME_OUT_SECS,
                                  POLLING_INTERVAL_SECS,
                                  self.is_boot_completed):
      raise Exception(("Device with serial %s took too long to finish"
                       " rebooting." % self.shell.id()))

  def get_packages(self):
    return [
        package.removeprefix("package:")
        for package in self.shell.run(["shell", "pm", "list", "packages"],
                                      capture_output=True).stdout.decode(
                                          "utf-8").splitlines()
    ]

  def get_pid(self, process_name):
    return self.shell.run(["shell", "pidof", process_name],
                          capture_output=True,
                          ignore_returncodes=[
                              ShellExitCodes.EX_FAILURE
                          ]).stdout.decode("utf-8").split("\n")[0]

  def is_process_running(self, process_name):
    return self.get_pid(process_name) != ""

  def start_package(self, package):
    if self.shell.run(["shell", "am", "start", package],
                      capture_output=True,
                      ignore_returncodes=[
                          ShellExitCodes.EX_FAILURE
                      ]).stderr.decode("utf-8").split("\n")[0] != "":
      return ValidationError(("Cannot start package %s on device with"
                              " serial %s because %s is a service package,"
                              " which doesn't implement a MAIN activity." %
                              (package, self.shell.id(), package)), None)
    return None

  def kill_process(self, name):
    pid = self.get_pid(name)
    if pid != "":
      self.shell.run(["shell", "kill", "-9", pid])

  def send_signal(self, process_name, signal):
    self.shell.run(["shell", "pkill", "-l", signal, process_name])

  def force_stop_package(self, package):
    self.shell.run(["shell", "am", "force-stop", package])

  def get_prop(self, prop):
    return self.shell.run(
        ["shell", "getprop", prop],
        capture_output=True).stdout.decode("utf-8").split("\n")[0].strip()

  def get_android_sdk_version(self):
    return int(self.get_prop("ro.build.version.sdk"))

  def get_perfetto_version(self):
    output = self.shell.run(["shell", "perfetto", "--version"],
                            capture_output=True)
    return _parse_perfetto_version(output.stdout.decode("utf-8"))

  def create_directory(self, directory):
    self.shell.run(["shell", "mkdir", "-p", directory], capture_output=True)
    return None

  def simpleperf_event_exists(self, simpleperf_events):
    events_copy = simpleperf_events.copy()
    grep_command = "grep"
    for event in simpleperf_events:
      grep_command += " -e " + event.lower()

    if not self.file_exists("/system/bin/simpleperf"):
      return ValidationError("Simpleperf was not found in the device.",
                             "Push the simpleperf binary to the device.")

    output = self.shell.run(["shell", "simpleperf", "list", "|", grep_command],
                            capture_output=True,
                            ignore_returncodes=[ShellExitCodes.EX_FAILURE])

    lines = output.stdout.decode("utf-8").split("\n")

    # Anything that does not start with two spaces is not a command.
    # Any command with a space will have the command before the first space.
    for line in lines:
      if len(line) <= 3 or line[:2] != "  " or line[2] == "#":
        # Line doesn't contain a simpleperf event
        continue
      event = line[2:].split(" ")[0]
      if event in events_copy:
        events_copy.remove(event)
        if len(events_copy) == 0:
          # All of the events exist, exit early
          break

    if len(events_copy) > 0:
      return ValidationError(
          "The following simpleperf event(s) are invalid:"
          " %s." % events_copy, "Run adb shell simpleperf list to"
          " see valid simpleperf events.")
    return None


class QnxDevice(Device):
  QNX_PATH_ENV = "PATH=$PATH:/ifs/bin:/mnt/bin:/usr/bin"

  def id(self):
    return self.shell.id()

  def os(self):
    return OsCodes.OS_QNX

  def root_device(self):
    pass

  def send_signal(self, process_name, signal):
    pid = self.get_pid(process_name)
    if pid != "":
      self.shell.run([f"{QnxDevice.QNX_PATH_ENV}; kill -{signal} {pid}"])

  def get_pid(self, process_name):
    # Example output of pidin command:
    # > pidin -p io-sock -f a
    #   pid
    #   860197
    results = self.shell.run(
        [f"{QnxDevice.QNX_PATH_ENV}; pidin -p {process_name} -f a"],
        capture_output=True,
        ignore_returncodes=[ShellExitCodes.EX_FAILURE
                           ]).stdout.decode("utf-8").strip().split("\n")
    if len(results) > 2:
      raise Exception(f"More than 1 process found for name: {process_name}")
    # Index 0 is reserved for the column header
    return results[1] if len(results) > 1 else ""

  def kill_process(self, process_name):
    self.send_signal(process_name, "SIGTERM")

  def file_exists(self, filepath):
    output = self.shell.run([f"{QnxDevice.QNX_PATH_ENV}; ls {filepath}"],
                            capture_output=True,
                            ignore_returncodes=[ShellExitCodes.EX_FAILURE])
    return not output.returncode

  def pull_file(self, filepath, host_file):
    return self.shell.pull_file(filepath, host_file)

  def remove_file(self, filepath):
    output = self.shell.run([f"{QnxDevice.QNX_PATH_ENV}; rm {filepath}"],
                            capture_output=True,
                            ignore_returncodes=[ShellExitCodes.EX_FAILURE])
    return not output.returncode

  def is_process_running(self, process_name):
    return self.get_pid(process_name) != ""

  def get_current_user(self):
    raise NotImplementedError

  def setup_perfetto(self):
    # Collecting a perfetto trace on a QNX device. Use the running
    # processes or launch new ones since Perfetto isn't launched by default.
    self.kill_process("tracelogger")
    self.kill_process("traced_relay")
    if not self.is_process_running("traced"):
      self.shell.popen(
          f"{QnxDevice.QNX_PATH_ENV}; "
          "PERFETTO_PRODUCER_SOCK_NAME=/tmp/perfetto-producer traced",
          stdout=DEVNULL,
          stderr=DEVNULL)
      self.kill_process("traced_qnx_probes")
      self.shell.popen(
          f"{QnxDevice.QNX_PATH_ENV}; traced_qnx_probes",
          stdout=DEVNULL,
          stderr=DEVNULL)
    elif not self.is_process_running("traced_qnx_probes"):
      self.shell.popen(
          f"{QnxDevice.QNX_PATH_ENV}; traced_qnx_probes",
          stdout=DEVNULL,
          stderr=DEVNULL)

  def start_perfetto_trace(self, config):
    return self.shell.popen(
        f"{QnxDevice.QNX_PATH_ENV}; perfetto -c - --txt -o "
        f"{PERFETTO_TRACE_FILE} " + config,
        stdout=DEVNULL,
        stderr=DEVNULL)

  def get_perfetto_version(self):
    output = self.shell.run([f"{QnxDevice.QNX_PATH_ENV}; perfetto --version"],
                            capture_output=True)
    return _parse_perfetto_version(output.stdout.decode("utf-8"))

  def set_traced_producer_relay_port(self,
                                     relay_producer_port,
                                     machine_name=None):
    self.kill_process("tracelogger")
    self.kill_process("traced_relay")
    self.kill_process("traced")

    enable_relay = ""
    producer_sock = "/tmp/perfetto-producer"
    if relay_producer_port is not None:
      enable_relay = "--enable-relay-endpoint"
      producer_sock += f",{relay_producer_port}"

    env_vars = [f"PERFETTO_PRODUCER_SOCK_NAME={producer_sock}"]
    if machine_name:
      env_vars.append(f"PERFETTO_MACHINE_NAME={machine_name}")

    self.shell.popen(
        f"{QnxDevice.QNX_PATH_ENV}; {' '.join(env_vars)} traced {enable_relay}",
        stdout=DEVNULL,
        stderr=DEVNULL)
    self.kill_process("traced_qnx_probes")
    self.shell.popen(
        f"{QnxDevice.QNX_PATH_ENV}; traced_qnx_probes",
        stdout=DEVNULL,
        stderr=DEVNULL)
    return None

  def set_traced_relay(self, relay_port, machine_name=None):
    self.kill_process("tracelogger")
    self.kill_process("traced")
    self.kill_process("traced_relay")

    env_vars = []
    if machine_name:
      env_vars.append(f"PERFETTO_MACHINE_NAME={machine_name}")

    if relay_port is not None:
      env_vars.append(f"PERFETTO_RELAY_SOCK_NAME={relay_port}")
      self.shell.popen(
          f"{QnxDevice.QNX_PATH_ENV}; {' '.join(env_vars)} traced_relay",
          stdout=DEVNULL,
          stderr=DEVNULL)
    else:
      env_vars.append("PERFETTO_PRODUCER_SOCK_NAME=/tmp/perfetto-producer")
      self.shell.popen(
          f"{QnxDevice.QNX_PATH_ENV}; {' '.join(env_vars)} traced",
          stderr=DEVNULL)

    self.kill_process("traced_qnx_probes")
    self.shell.popen(
        f"{QnxDevice.QNX_PATH_ENV}; traced_qnx_probes",
        stdout=DEVNULL,
        stderr=DEVNULL)
    return None
