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
# Implementation taken from external/perfetto/tools/record_android_trace.
#

import webbrowser
import socketserver
import http.server
import os
import subprocess
import types
from .base import ValidationError
from .handle_input import HandleInput
from .utils import (path_exists, wait_for_process_or_ctrl_c, wait_for_output,
                    run_subprocess, verify_checksum)

TORQ_TEMP_DIR = os.path.join(os.path.expanduser("~"), ".cache", "torq")
TRACE_PROCESSOR_BINARY = "/trace_processor"
TORQ_TEMP_TRACE_PROCESSOR = TORQ_TEMP_DIR + TRACE_PROCESSOR_BINARY
# Perfetto's trace_processor launcher script is downloaded from a pinned commit
# (v60.0) and checked against its SHA-256 before it is saved and before every
# run. The launcher checks the SHA-256 of the binary that it downloads. To
# update, set the new commit and replace the SHA-256 with the output of
#   curl -s "<TRACE_PROCESSOR_URL>" | sha256sum
TRACE_PROCESSOR_URL = (
    "https://raw.githubusercontent.com/google/perfetto/"
    "404892c1af075116760cedc10b0045db66d043bf/tools/trace_processor")
TRACE_PROCESSOR_SHA256 = (
    "7a8f1d16857f6df4c5f114212710132406a308e32cb9172f9c8b717b67d6a7b9")
ANDROID_PERFETTO_TOOLS_DIR = "/external/perfetto/tools"
ANDROID_TRACE_PROCESSOR = ANDROID_PERFETTO_TOOLS_DIR + TRACE_PROCESSOR_BINARY
LARGE_FILE_SIZE = 1024 * 1024 * 1024 * 4  # 4 GiB
WAIT_FOR_TRACE_PROCESSOR_MS = 3000
MAX_SERVER_WAIT_TIME_SECS = 15
WEB_UI_ADDRESS = "https://ui.perfetto.dev"


class HttpHandler(http.server.SimpleHTTPRequestHandler):

  def end_headers(self):
    self.send_header("Access-Control-Allow-Origin", self.server.allow_origin)
    self.send_header("Cache-Control", "no-cache")
    super().end_headers()

  def do_GET(self):
    if self.path != "/" + self.server.expected_fname:
      self.send_error(404, "File not found")
      return
    self.server.fname_get_completed = True
    super().do_GET()

  def do_POST(self):
    self.send_error(404, "File not found")

  def log_message(self, format, *args):
    pass


def download_trace_processor(path):
  if (("ANDROID_BUILD_TOP" in os.environ and
       path_exists(os.environ["ANDROID_BUILD_TOP"] + ANDROID_TRACE_PROCESSOR))):
    return os.environ["ANDROID_BUILD_TOP"] + ANDROID_TRACE_PROCESSOR
  if verify_checksum(TORQ_TEMP_TRACE_PROCESSOR, TRACE_PROCESSOR_SHA256):
    return TORQ_TEMP_TRACE_PROCESSOR

  def download_accepted_callback():
    # Make sure that other users cannot place files in the cache directories.
    # ~/.cache is shared with other programs, so its permissions are only
    # changed if group or others can write to it. torq's own directory is
    # always private.
    cache_root = os.path.dirname(TORQ_TEMP_DIR)
    os.makedirs(cache_root, mode=0o700, exist_ok=True)
    if os.stat(cache_root).st_mode & 0o022:
      os.chmod(cache_root, 0o700)
    os.makedirs(TORQ_TEMP_DIR, mode=0o700, exist_ok=True)
    os.chmod(TORQ_TEMP_DIR, 0o700)
    # Download to a temporary file, so that an interrupted download or a file
    # with the wrong checksum never ends up where torq would run it.
    tmp_path = TORQ_TEMP_TRACE_PROCESSOR + ".tmp"
    try:
      run_subprocess(["wget", "-O", tmp_path, TRACE_PROCESSOR_URL])
      if not verify_checksum(tmp_path, TRACE_PROCESSOR_SHA256):
        raise Exception("The downloaded trace_processor failed checksum"
                        " verification.")
      run_subprocess(["chmod", "+x", tmp_path])
      os.replace(tmp_path, TORQ_TEMP_TRACE_PROCESSOR)
    except BaseException:
      if os.path.exists(tmp_path):
        os.remove(tmp_path)
      raise

    return TORQ_TEMP_TRACE_PROCESSOR

  def rejected_callback():
    print("Will continue without downloading perfetto scripts.")
    return None

  return (HandleInput(
      "You do not have $ANDROID_BUILD_TOP configured "
      "with the $ANDROID_BUILD_TOP%s directory.\nYour "
      "perfetto trace is larger than 512MB, so "
      "attempting to load the trace in the perfetto UI "
      "without the perfetto scripts might not work.\n"
      "torq can download the perfetto scripts to '%s'. "
      "Are you ok with this download? [Y/N]: " %
      (ANDROID_PERFETTO_TOOLS_DIR, TORQ_TEMP_DIR),
      "Please accept or reject the download.", {
          "y": download_accepted_callback,
          "n": rejected_callback
      }).handle_input())


def open_trace(path, origin, use_trace_processor):
  PORT = 9001
  path = os.path.abspath(path)
  trace_processor_path = None
  if os.path.getsize(path) >= LARGE_FILE_SIZE or use_trace_processor:
    trace_processor_path = download_trace_processor(path)
  if isinstance(trace_processor_path, ValidationError):
    return trace_processor_path
  if trace_processor_path is not None:
    process = subprocess.Popen([trace_processor_path, "--httpd", path],
                               stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
    print("\033[93m##### Loading trace. #####")
    if wait_for_output("Trace loaded", process, WAIT_FOR_TRACE_PROCESSOR_MS):
      process.kill()
      return ValidationError("Trace took too long to load.",
                             "Please try again.")
    webbrowser.open_new_tab(origin)
    print("##### Follow the directions in the Perfetto UI. Do not "
          "exit out of torq until you are done viewing the trace. Press "
          "CTRL+C to exit torq and close the trace_processor. #####\033[0m")
    wait_for_process_or_ctrl_c(process)
  else:  # Open trace directly in UI

    def handle_timeout(self):
      self.timed_out = True
      print("File server timed out while waiting for a request.")

    os.chdir(os.path.dirname(path))
    fname = os.path.basename(path)
    socketserver.TCPServer.allow_reuse_address = True
    with (socketserver.TCPServer(("127.0.0.1", PORT), HttpHandler) as httpd):
      address = (f"{origin}/#!/?url=http://127.0.0.1:"
                 f"{PORT}/{fname}&referrer=open_trace_in_ui")
      webbrowser.open_new_tab(address)
      httpd.expected_fname = fname
      httpd.handle_timeout = types.MethodType(handle_timeout, httpd)
      httpd.fname_get_completed = None
      httpd.allow_origin = origin
      httpd.timeout = MAX_SERVER_WAIT_TIME_SECS
      httpd.timed_out = False
      while not httpd.timed_out and httpd.fname_get_completed is None:
        httpd.handle_request()
  return None
