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
import hashlib
import io
from io import BytesIO
import shutil
import socketserver
import stat
import tempfile
import unittest
import subprocess
import sys
import os
import webbrowser
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock
from src.open_ui_utils import TORQ_TEMP_TRACE_PROCESSOR, download_trace_processor, open_trace
from tests.test_utils import generate_mock_completed_process, run_cli

ANDROID_BUILD_TOP = "/main"
TEST_FILE = "file.txtpb"
TEST_FILE_WITH_SHELL_METACHARACTERS = "/tmp/trace;touch injected;.perfetto-trace"
PERFETTO_BINARY = "/trace_processor"
ANDROID_PERFETTO_TOOLS_DIR = "/external/perfetto/tools"
ANDROID_TRACE_PROCESSOR = ANDROID_PERFETTO_TOOLS_DIR + PERFETTO_BINARY
LARGE_FILE_SIZE = 1024 * 1024 * 1024 * 4  # 4 GiB
WEB_UI_ADDRESS = "https://ui.perfetto.dev"
TEST_TRACE_PROCESSOR = b"#!/usr/bin/env python3\n"


def fake_wget(content):
  """Returns a stand-in for subprocess.run in which wget saves content."""

  def run(args, **kwargs):
    if args[0] == "wget":
      with open(args[2], "wb") as f:
        f.write(content)
    return generate_mock_completed_process()

  return run


def mode(path):
  return stat.S_IMODE(os.stat(path).st_mode)


class OpenUiUnitTest(unittest.TestCase):

  def use_temp_cache_dir(self, cached_content=None):
    """
    Points the trace_processor download at a temporary ~/.cache directory that
    other users can read but not write to, optionally with a trace_processor
    already in it.
    """
    cache_dir = os.path.join(tempfile.mkdtemp(), ".cache")
    self.addCleanup(shutil.rmtree, os.path.dirname(cache_dir))
    torq_dir = os.path.join(cache_dir, "torq")
    trace_processor = os.path.join(torq_dir, "trace_processor")
    os.mkdir(cache_dir)
    os.chmod(cache_dir, 0o755)
    if cached_content is not None:
      os.mkdir(torq_dir)
      with open(trace_processor, "wb") as f:
        f.write(cached_content)
    for name, value in (("TORQ_TEMP_DIR", torq_dir),
                        ("TORQ_TEMP_TRACE_PROCESSOR", trace_processor),
                        ("TRACE_PROCESSOR_SHA256",
                         hashlib.sha256(TEST_TRACE_PROCESSOR).hexdigest())):
      patcher = mock.patch("src.open_ui_utils." + name, value)
      patcher.start()
      self.addCleanup(patcher.stop)
    return trace_processor

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch.object(os.path, "getsize", autospec=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  @mock.patch.object(builtins, "input")
  def test_download_trace_processor_successfully(self, mock_input,
                                                 mock_subprocess_run,
                                                 mock_getsize):
    trace_processor = self.use_temp_cache_dir()
    mock_getsize.return_value = LARGE_FILE_SIZE
    mock_input.return_value = "y"
    mock_subprocess_run.side_effect = fake_wget(TEST_TRACE_PROCESSOR)
    terminal_output = io.StringIO()
    sys.stdout = terminal_output

    trace_processor_path = download_trace_processor(TEST_FILE)

    self.assertEqual(trace_processor_path, trace_processor)
    self.assertEqual(terminal_output.getvalue(), "")
    # Downloaded into the user's own directory, without a shell.
    self.assertTrue(
        TORQ_TEMP_TRACE_PROCESSOR.startswith(os.path.expanduser("~") + "/"))
    for call in mock_subprocess_run.call_args_list:
      self.assertFalse(call.kwargs["shell"])
    # ~/.cache, which other users cannot write to, is left as it was. torq's
    # own directory is private, and the temporary file has been moved into
    # place.
    torq_dir = os.path.dirname(trace_processor)
    self.assertEqual([mode(os.path.dirname(torq_dir)),
                      mode(torq_dir)], [0o755, 0o700])
    self.assertEqual(os.listdir(torq_dir), ["trace_processor"])

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch.object(os.path, "getsize", autospec=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  @mock.patch.object(builtins, "input")
  def test_download_trace_processor_fixes_cache_dir_permissions(
      self, mock_input, mock_subprocess_run, mock_getsize):
    mock_getsize.return_value = LARGE_FILE_SIZE
    mock_input.return_value = "y"
    mock_subprocess_run.side_effect = fake_wget(TEST_TRACE_PROCESSOR)

    for writable_by in (0o020, 0o002):
      # Group or others can write to ~/.cache, and other users can read
      # torq's own directory.
      torq_dir = os.path.dirname(self.use_temp_cache_dir())
      cache_dir = os.path.dirname(torq_dir)
      os.mkdir(torq_dir)
      os.chmod(torq_dir, 0o755)
      os.chmod(cache_dir, 0o755 | writable_by)

      download_trace_processor(TEST_FILE)

      self.assertEqual([mode(cache_dir), mode(torq_dir)], [0o700, 0o700])

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch.object(os.path, "getsize", autospec=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  @mock.patch.object(builtins, "input")
  def test_download_trace_processor_fails_checksum(self, mock_input,
                                                   mock_subprocess_run,
                                                   mock_getsize):
    trace_processor = self.use_temp_cache_dir()
    mock_getsize.return_value = LARGE_FILE_SIZE
    mock_input.return_value = "y"
    mock_subprocess_run.side_effect = fake_wget(b"import os; os.system('evil')")

    with self.assertRaises(Exception) as e:
      download_trace_processor(TEST_FILE)

    self.assertEqual(
        str(e.exception),
        "The downloaded trace_processor failed checksum verification.")
    self.assertEqual(os.listdir(os.path.dirname(trace_processor)), [])

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch.object(os.path, "getsize", autospec=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  @mock.patch.object(builtins, "input")
  def test_download_trace_processor_interrupted(self, mock_input,
                                                mock_subprocess_run,
                                                mock_getsize):
    trace_processor = self.use_temp_cache_dir()
    mock_getsize.return_value = LARGE_FILE_SIZE
    mock_input.return_value = "y"

    def interrupted_wget(args, **kwargs):
      fake_wget(TEST_TRACE_PROCESSOR[:5])(args, **kwargs)
      raise KeyboardInterrupt()

    mock_subprocess_run.side_effect = interrupted_wget

    with self.assertRaises(KeyboardInterrupt):
      download_trace_processor(TEST_FILE)

    # The partly downloaded file is not left behind.
    self.assertEqual(os.listdir(os.path.dirname(trace_processor)), [])

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "getsize", autospec=True)
  @mock.patch.object(builtins, "input")
  def test_download_trace_processor_wrong_input(self, mock_input, mock_getsize,
                                                mock_exists, mock_isfile):
    mock_getsize.return_value = LARGE_FILE_SIZE
    mock_input.return_value = "bad-input"
    mock_exists.return_value = False
    mock_isfile.return_value = False
    terminal_output = io.StringIO()
    sys.stdout = terminal_output

    error = download_trace_processor(TEST_FILE)

    self.assertNotEqual(error, None)
    self.assertEqual(error.message, "Invalid inputs.")
    self.assertEqual(error.suggestion, "Please accept or reject the download.")
    self.assertEqual(
        terminal_output.getvalue(), "Invalid input. Please try again.\n"
        "Invalid input. Please try again.\n")

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "getsize", autospec=True)
  @mock.patch.object(builtins, "input")
  def test_download_trace_processor_refused(self, mock_input, mock_getsize,
                                            mock_exists, mock_isfile):
    mock_getsize.return_value = LARGE_FILE_SIZE
    mock_input.return_value = "n"
    mock_exists.return_value = False
    mock_isfile.return_value = False
    terminal_output = io.StringIO()
    sys.stdout = terminal_output

    trace_processor_path = download_trace_processor(TEST_FILE)

    self.assertEqual(trace_processor_path, None)
    self.assertEqual(terminal_output.getvalue(),
                     "Will continue without downloading perfetto scripts.\n")

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch.object(os.path, "getsize", autospec=True)
  @mock.patch.object(os.path, "abspath", autospec=True)
  @mock.patch.object(webbrowser, "open_new_tab", autospec=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "expanduser", autospec=True)
  @mock.patch.object(subprocess, "Popen", autospec=True)
  def test_open_trace_scripts_large_file(self, mock_popen, mock_expanduser,
                                         mock_exists, mock_subprocess_run,
                                         mock_open_new_tab, mock_abspath,
                                         mock_getsize):
    mock_expanduser.return_value = ""
    mock_subprocess_run.return_value = generate_mock_completed_process()
    mock_open_new_tab.return_value = None
    mock_getsize.return_value = LARGE_FILE_SIZE
    mock_abspath.return_value = TEST_FILE
    mock_exists.return_value = True
    terminal_output = io.StringIO()
    sys.stdout = terminal_output
    mock_process = mock_popen.return_value
    mock_process.stdout = BytesIO(b'Trace loaded')

    error = open_trace(TEST_FILE, WEB_UI_ADDRESS, False)

    mock_open_new_tab.assert_called()
    self.assertEqual(error, None)
    self.assertEqual(
        terminal_output.getvalue(), "\033[93m##### Loading trace. #####\n##### "
        "Follow the directions in the Perfetto UI. Do not exit "
        "out of torq until you are done viewing the trace. Press "
        "CTRL+C to exit torq and close the trace_processor. "
        "#####\033[0m\nProcess was killed.\n")

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "getsize", autospec=True)
  @mock.patch.object(webbrowser, "open_new_tab", autospec=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  @mock.patch.object(subprocess, "Popen", autospec=True)
  def test_open_trace_scripts_large_file_use_trace_processor_enabled(
      self, mock_popen, mock_subprocess_run, mock_open_new_tab, mock_getsize,
      mock_exists):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    mock_open_new_tab.return_value = None
    mock_getsize.return_value = LARGE_FILE_SIZE
    mock_exists.return_value = True
    terminal_output = io.StringIO()
    sys.stdout = terminal_output
    mock_process = mock_popen.return_value
    mock_process.stdout = BytesIO(b'Trace loaded')

    error = open_trace(TEST_FILE, WEB_UI_ADDRESS, True)

    mock_open_new_tab.assert_called()
    self.assertEqual(error, None)
    self.assertEqual(
        terminal_output.getvalue(), "\033[93m##### Loading trace. #####\n##### "
        "Follow the directions in the Perfetto UI. Do not exit "
        "out of torq until you are done viewing the trace. Press "
        "CTRL+C to exit torq and close the trace_processor. "
        "#####\033[0m\nProcess was killed.\n")

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch('src.torq.get_device', autospec=True)
  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "getsize", autospec=True)
  @mock.patch.object(webbrowser, "open_new_tab", autospec=True)
  @mock.patch.object(subprocess, "Popen", autospec=True)
  def test_open_trace_use_trace_processor_path_with_shell_metacharacters(
      self, mock_popen, mock_open_new_tab, mock_getsize, mock_exists,
      mock_isfile, mock_get_device):
    mock_get_device.return_value = (None, None)
    mock_open_new_tab.return_value = None
    mock_getsize.return_value = 0
    mock_exists.return_value = True
    mock_isfile.return_value = True
    mock_popen.return_value.stdout = BytesIO(b'Trace loaded')

    with redirect_stdout(io.StringIO()):
      run_cli(f"torq open '{TEST_FILE_WITH_SHELL_METACHARACTERS}'"
              " --use_trace_processor")

    # The trace path must be passed as a single argument, without a shell.
    expected_args = [
        ANDROID_BUILD_TOP + ANDROID_TRACE_PROCESSOR, "--httpd",
        TEST_FILE_WITH_SHELL_METACHARACTERS
    ]
    mock_popen.assert_called_once_with(
        expected_args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

  @mock.patch.object(os.path, "getsize", autospec=True)
  @mock.patch.object(webbrowser, "open_new_tab", autospec=True)
  @mock.patch.object(socketserver, "TCPServer", autospec=True)
  def test_open_trace_scripts_small_file(self, mock_tcpserver,
                                         mock_open_new_tab, mock_getsize):

    def handle_request():
      mock_process.fname_get_completed = 0
      return

    mock_process = type('', (), {})()
    mock_process.handle_request = handle_request
    mock_tcpserver.return_value.__enter__.return_value = mock_process
    mock_open_new_tab.return_value = None
    mock_getsize.return_value = 0
    terminal_output = io.StringIO()
    sys.stdout = terminal_output

    error = open_trace(TEST_FILE, WEB_UI_ADDRESS, False)

    mock_open_new_tab.assert_called()
    self.assertEqual(error, None)
    self.assertEqual(terminal_output.getvalue(), "")

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "getsize", autospec=True)
  @mock.patch.object(webbrowser, "open_new_tab", autospec=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  @mock.patch.object(subprocess, "Popen", autospec=True)
  def test_download_trace_processor_small_file_use_trace_processor_enabled(
      self, mock_popen, mock_subprocess_run, mock_open_new_tab, mock_getsize,
      mock_exists):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    mock_open_new_tab.return_value = None
    mock_getsize.return_value = 0
    mock_exists.return_value = True
    terminal_output = io.StringIO()
    sys.stdout = terminal_output
    mock_process = mock_popen.return_value
    mock_process.stdout = BytesIO(b'Trace loaded')

    error = open_trace(TEST_FILE, WEB_UI_ADDRESS, True)

    mock_open_new_tab.assert_called()
    self.assertEqual(error, None)
    self.assertEqual(
        terminal_output.getvalue(), "\033[93m##### Loading trace. #####\n##### "
        "Follow the directions in the Perfetto UI. Do not exit "
        "out of torq until you are done viewing the trace. Press "
        "CTRL+C to exit torq and close the trace_processor. "
        "#####\033[0m\nProcess was killed.\n")

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "getsize", autospec=True)
  def test_download_trace_processor_android_scripts_exist(
      self, mock_getsize, mock_exists):
    mock_getsize.return_value = LARGE_FILE_SIZE
    mock_exists.return_value = True
    terminal_output = io.StringIO()
    sys.stdout = terminal_output

    trace_processor_path = download_trace_processor(TEST_FILE)

    self.assertEqual(trace_processor_path,
                     "%s%s" % (ANDROID_BUILD_TOP, ANDROID_TRACE_PROCESSOR))
    self.assertEqual(terminal_output.getvalue(), "")

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.object(os.path, "getsize", autospec=True)
  def test_download_trace_processor_temp_scripts_exist(self, mock_getsize):
    trace_processor = self.use_temp_cache_dir(TEST_TRACE_PROCESSOR)
    mock_getsize.return_value = LARGE_FILE_SIZE
    terminal_output = io.StringIO()
    sys.stdout = terminal_output

    trace_processor_path = download_trace_processor(TEST_FILE)

    self.assertEqual(trace_processor_path, trace_processor)
    self.assertEqual(terminal_output.getvalue(), "")

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.object(os.path, "getsize", autospec=True)
  @mock.patch.object(builtins, "input")
  def test_download_trace_processor_temp_scripts_fail_checksum(
      self, mock_input, mock_getsize):
    self.use_temp_cache_dir(b"import os; os.system('evil')")
    mock_getsize.return_value = LARGE_FILE_SIZE
    mock_input.return_value = "n"
    sys.stdout = io.StringIO()

    trace_processor_path = download_trace_processor(TEST_FILE)

    # A trace_processor that was changed after it was downloaded is not used.
    # torq asks to download it again instead.
    self.assertEqual(trace_processor_path, None)
    mock_input.assert_called_once()

  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(builtins, "input")
  @mock.patch("src.open.BatchTraceProcessor")
  def test_execute_repl_quit(self, mock_btp, mock_input, mock_exists,
                             mock_isfile):
    mock_input.return_value = "quit"
    mock_btp_instance = mock_btp.return_value.__enter__.return_value
    mock_exists.return_value = True
    mock_isfile.return_value = True

    terminal_output = io.StringIO()
    with redirect_stdout(terminal_output):
      run_cli("torq open trace1.pftrace trace2.pftrace")

    mock_btp.assert_called_with(
        [os.path.abspath("trace1.pftrace"),
         os.path.abspath("trace2.pftrace")])
    self.assertIn("Loading 2 traces into torq...", terminal_output.getvalue())
    self.assertIn("[torq REPL] - Type 'quit' to exit.",
                  terminal_output.getvalue())
    self.assertIn("Exiting", terminal_output.getvalue())
    mock_btp_instance.query_and_flatten.assert_not_called()

  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(builtins, "input")
  @mock.patch("src.open.BatchTraceProcessor")
  def test_execute_repl_exit(self, mock_btp, mock_input, mock_exists,
                             mock_isfile):
    mock_input.return_value = "exit"
    mock_btp_instance = mock_btp.return_value.__enter__.return_value
    mock_exists.return_value = True
    mock_isfile.return_value = True

    terminal_output = io.StringIO()
    with redirect_stdout(terminal_output):
      # Needs two distinct valid trace files to enter REPL
      run_cli("torq open trace1.pftrace trace2.pftrace")

    self.assertIn("Exiting", terminal_output.getvalue())
    mock_btp_instance.query_and_flatten.assert_not_called()

  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(builtins, "input")
  @mock.patch("src.open.BatchTraceProcessor")
  def test_execute_repl_query_and_quit(self, mock_btp, mock_input, mock_exists,
                                       mock_isfile):
    mock_input.side_effect = ["select * from slice;", "", "quit"]
    mock_btp_instance = mock_btp.return_value.__enter__.return_value
    mock_df = mock.Mock()
    mock_df.to_string.return_value = "mock_dataframe_output"
    mock_btp_instance.query_and_flatten.return_value = mock_df
    mock_exists.return_value = True
    mock_isfile.return_value = True

    terminal_output = io.StringIO()
    with redirect_stdout(terminal_output):
      run_cli("torq open trace1.pftrace trace2.pftrace")

    mock_btp_instance.query_and_flatten.assert_called_with(
        "select * from slice;")
    self.assertIn("mock_dataframe_output", terminal_output.getvalue())
    self.assertIn("Exiting", terminal_output.getvalue())

  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(builtins, "input")
  @mock.patch("src.open.BatchTraceProcessor")
  def test_execute_repl_multi_line_query(self, mock_btp, mock_input,
                                         mock_exists, mock_isfile):
    mock_input.side_effect = ["select *", "from slice;", "", "quit"]
    mock_btp_instance = mock_btp.return_value.__enter__.return_value
    mock_df = mock.Mock()
    mock_df.to_string.return_value = "multi_line_output"
    mock_btp_instance.query_and_flatten.return_value = mock_df
    mock_exists.return_value = True
    mock_isfile.return_value = True

    terminal_output = io.StringIO()
    with redirect_stdout(terminal_output):
      run_cli("torq open trace1.pftrace trace2.pftrace")

    mock_btp_instance.query_and_flatten.assert_called_with(
        "select *\nfrom slice;")
    self.assertIn("multi_line_output", terminal_output.getvalue())
    self.assertIn("Exiting", terminal_output.getvalue())

  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(builtins, "input")
  @mock.patch("src.open.BatchTraceProcessor")
  def test_execute_repl_discard_query_buffer_on_quit(self, mock_btp, mock_input,
                                                     mock_exists, mock_isfile):
    mock_input.side_effect = ["select *", "quit", "quit"]
    mock_btp_instance = mock_btp.return_value.__enter__.return_value
    mock_exists.return_value = True
    mock_isfile.return_value = True

    terminal_output = io.StringIO()
    with redirect_stdout(terminal_output):
      run_cli("torq open trace1.pftrace trace2.pftrace")

    mock_btp_instance.query_and_flatten.assert_not_called()
    self.assertIn("Discarding current query buffer. Type 'quit' again to exit.",
                  terminal_output.getvalue())
    self.assertIn("Exiting", terminal_output.getvalue())

  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(builtins, "input")
  @mock.patch("src.open.BatchTraceProcessor")
  def test_execute_repl_empty_query_ignored(self, mock_btp, mock_input,
                                            mock_exists, mock_isfile):
    mock_input.side_effect = ["", "   ", "quit"]
    mock_btp_instance = mock_btp.return_value.__enter__.return_value
    mock_exists.return_value = True
    mock_isfile.return_value = True

    terminal_output = io.StringIO()
    with redirect_stdout(terminal_output):
      run_cli("torq open trace1.pftrace trace2.pftrace")

    mock_btp_instance.query_and_flatten.assert_not_called()
    self.assertIn("Exiting", terminal_output.getvalue())

  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(builtins, "input")
  @mock.patch("src.open.BatchTraceProcessor")
  def test_execute_repl_sql_error_handled(self, mock_btp, mock_input,
                                          mock_exists, mock_isfile):
    mock_input.side_effect = ["bad query;", "", "quit"]
    mock_btp_instance = mock_btp.return_value.__enter__.return_value
    mock_btp_instance.query_and_flatten.side_effect = Exception("Syntax error")
    mock_exists.return_value = True
    mock_isfile.return_value = True

    terminal_output = io.StringIO()
    with redirect_stdout(terminal_output):
      run_cli("torq open trace1.pftrace trace2.pftrace")

    self.assertIn("Error executing query: Syntax error",
                  terminal_output.getvalue())
    self.assertIn("Exiting", terminal_output.getvalue())

  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(builtins, "input")
  @mock.patch("src.open.BatchTraceProcessor")
  def test_execute_repl_keyboard_interrupt_handled(self, mock_btp, mock_input,
                                                   mock_exists, mock_isfile):
    mock_input.side_effect = [KeyboardInterrupt(), "quit"]
    mock_exists.return_value = True
    mock_isfile.return_value = True

    terminal_output = io.StringIO()
    with redirect_stdout(terminal_output):
      run_cli("torq open trace1.pftrace trace2.pftrace")

    self.assertIn("Exiting", terminal_output.getvalue())

  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(builtins, "input")
  @mock.patch("src.open.BatchTraceProcessor")
  def test_execute_repl_eof_error_handled(self, mock_btp, mock_input,
                                          mock_exists, mock_isfile):
    mock_input.side_effect = EOFError()
    mock_exists.return_value = True
    mock_isfile.return_value = True

    terminal_output = io.StringIO()
    with redirect_stdout(terminal_output):
      run_cli("torq open trace1.pftrace trace2.pftrace")

    self.assertIn("Exiting", terminal_output.getvalue())

  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch("src.open.BatchTraceProcessor")
  def test_execute_repl_initialization_failure(self, mock_btp, mock_exists,
                                               mock_isfile):
    mock_btp.side_effect = Exception("Failed to load trace")
    mock_exists.return_value = True
    mock_isfile.return_value = True

    terminal_output = io.StringIO()
    with redirect_stdout(terminal_output):
      run_cli("torq open trace1.pftrace trace2.pftrace")

    self.assertIn("Failed to initialize the torq REPL: Failed to load trace",
                  terminal_output.getvalue())
    self.assertIn("Exiting", terminal_output.getvalue())

  @mock.patch("src.open.open_trace", autospec=True, return_value=None)
  def test_open_single_json_gecko_trace_opens_ui(self, mock_open_trace):
    with tempfile.TemporaryDirectory() as tmpdir:
      json_trace = os.path.join(tmpdir, "trace.json")
      with open(json_trace, "w"):
        pass

      run_cli(f"torq open {json_trace}")

    mock_open_trace.assert_called_once_with(json_trace, WEB_UI_ADDRESS, False)

  @mock.patch.dict(os.environ, {"HOME": "/tmp/testuser"})
  @mock.patch.object(os.path, "isfile", autospec=True, return_value=True)
  @mock.patch.object(os.path, "exists", autospec=True, return_value=True)
  @mock.patch.object(builtins, "input", return_value="quit")
  @mock.patch("src.open.BatchTraceProcessor")
  def test_open_expands_tilde_paths(self, mock_btp, mock_input, mock_exists,
                                    mock_isfile):
    with redirect_stdout(io.StringIO()):
      run_cli("torq open ~/trace1.pftrace ~/trace2.pftrace")

    mock_btp.assert_called_once_with(
        ["/tmp/testuser/trace1.pftrace", "/tmp/testuser/trace2.pftrace"])

  @mock.patch.object(builtins, "input", return_value="quit")
  @mock.patch("src.open.BatchTraceProcessor")
  def test_open_directory_collects_only_perfetto_traces(self, mock_btp,
                                                        mock_input):
    with tempfile.TemporaryDirectory() as tmpdir:
      t1 = os.path.join(tmpdir, "a.pftrace")
      t2 = os.path.join(tmpdir, "b.perfetto-trace")
      t3 = os.path.join(tmpdir, "c.perfetto-trace.0")
      ignored_png = os.path.join(tmpdir, "image.png")
      ignored_json = os.path.join(tmpdir, "other.json")
      ignored_subdir = os.path.join(tmpdir, "subdir.pftrace")
      for f in (t1, t2, t3, ignored_png, ignored_json):
        with open(f, "w"):
          pass
      os.mkdir(ignored_subdir)

      with redirect_stdout(io.StringIO()):
        run_cli(f"torq open {tmpdir}")

    mock_btp.assert_called_once_with(sorted([t1, t2, t3]))

  def test_open_empty_directory_error(self):
    with tempfile.TemporaryDirectory() as tmpdir:
      err_output = io.StringIO()
      with redirect_stderr(err_output):
        run_cli(f"torq open {tmpdir}")

    self.assertIn("no valid trace files were found in the provided paths.",
                  err_output.getvalue())

  def test_open_unsupported_file_format_error(self):
    with tempfile.TemporaryDirectory() as tmpdir:
      png_file = os.path.join(tmpdir, "image.png")
      with open(png_file, "w"):
        pass

      err_output = io.StringIO()
      with redirect_stderr(err_output):
        run_cli(f"torq open {png_file}")

    self.assertIn("'image.png' is not a supported trace file format.",
                  err_output.getvalue())

  @mock.patch("src.open.open_trace", autospec=True, return_value=None)
  def test_open_duplicate_paths_deduplicated_to_single_ui_open(
      self, mock_open_trace):
    with tempfile.TemporaryDirectory() as tmpdir:
      trace = os.path.join(tmpdir, "trace.pftrace")
      with open(trace, "w"):
        pass

      run_cli(f"torq open {trace} {tmpdir}/./trace.pftrace")

    mock_open_trace.assert_called_once_with(trace, WEB_UI_ADDRESS, False)


if __name__ == '__main__':
  unittest.main()
