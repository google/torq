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

import hashlib
import shutil
import stat
import tempfile
import unittest
import subprocess
import sys
import os

from unittest import mock
from src.utils import convert_simpleperf_to_gecko, setup_cache_dir, verify_checksum
from tests.test_utils import create_parser_from_cli, generate_mock_completed_process

TEST_SCRIPTS_DIR = "/scripts"
TEST_RAW_TRACE = "/path/trace;touch injected;.data"
TEST_GECKO_TRACE = "/path/trace $(touch injected).json"


class UtilsUnitTest(unittest.TestCase):

  @mock.patch("src.utils.open", new_callable=mock.mock_open, create=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  def test_convert_simpleperf_to_gecko_success(self, mock_exists,
                                               mock_subprocess_run, mock_open):
    mock_exists.return_value = True
    mock_subprocess_run.return_value = generate_mock_completed_process()

    convert_simpleperf_to_gecko(TEST_SCRIPTS_DIR, TEST_RAW_TRACE,
                                TEST_GECKO_TRACE, "/symbols")

    # The scripts run without a shell, with only their own directory on
    # PYTHONPATH, and each path is passed as a single argument.
    builder_call, generator_call = mock_subprocess_run.call_args_list
    self.assertEqual(builder_call.args[0], [
        sys.executable, "/scripts/binary_cache_builder.py", "-i",
        TEST_RAW_TRACE, "-lib", "/symbols"
    ])
    self.assertEqual(generator_call.args[0], [
        sys.executable, "/scripts/gecko_profile_generator.py", "-i",
        TEST_RAW_TRACE
    ])
    for call in (builder_call, generator_call):
      self.assertFalse(call.kwargs["shell"])
      self.assertEqual(call.kwargs["env"]["PYTHONPATH"], TEST_SCRIPTS_DIR)
    mock_open.assert_called_once_with(TEST_GECKO_TRACE, "wb")

  @mock.patch("src.utils.open", new_callable=mock.mock_open, create=True)
  @mock.patch.object(subprocess, "run", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  def test_convert_simpleperf_to_gecko_failure(self, mock_exists,
                                               mock_subprocess_run, mock_open):
    mock_exists.return_value = False
    mock_subprocess_run.return_value = generate_mock_completed_process()

    with self.assertRaises(Exception) as e:
      convert_simpleperf_to_gecko(TEST_SCRIPTS_DIR, TEST_RAW_TRACE,
                                  TEST_GECKO_TRACE, "/symbols")

    self.assertEqual(str(e.exception), "Gecko file was not created.")

  def test_verify_checksum(self):
    temp_dir = tempfile.mkdtemp()
    self.addCleanup(shutil.rmtree, temp_dir)
    file_path = os.path.join(temp_dir, "script.py")
    with open(file_path, "wb") as file:
      file.write(b"script")
    sha256 = hashlib.sha256(b"script").hexdigest()

    self.assertTrue(verify_checksum(file_path, sha256))
    self.assertFalse(verify_checksum(file_path + ".missing", sha256))
    # Directories and None are rejected instead of raising.
    self.assertFalse(verify_checksum(temp_dir, sha256))
    self.assertFalse(verify_checksum(None, sha256))
    # Leading '~' is expanded before checking and opening the file.
    with mock.patch.dict(os.environ, {"HOME": temp_dir}):
      self.assertTrue(verify_checksum("~/script.py", sha256))

    # A file that was changed after it was downloaded is rejected.
    with open(file_path, "ab") as file:
      file.write(b" changed")

    self.assertFalse(verify_checksum(file_path, sha256))

  def test_setup_cache_dir(self):
    temp_dir = tempfile.mkdtemp()
    self.addCleanup(shutil.rmtree, temp_dir)
    cache_dir = os.path.join(temp_dir, ".cache")
    torq_dir = os.path.join(cache_dir, "torq")
    os.mkdir(cache_dir)
    os.chmod(cache_dir, 0o755)

    nested = setup_cache_dir(torq_dir, "simpleperf", "bin/linux")

    self.assertEqual(nested, os.path.join(torq_dir, "simpleperf", "bin",
                                          "linux"))
    self.assertEqual(stat.S_IMODE(os.stat(cache_dir).st_mode), 0o755)
    for path in (torq_dir, os.path.join(torq_dir, "simpleperf"),
                 os.path.join(torq_dir, "simpleperf", "bin"), nested):
      self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o700)

    # Group- or world-writable cache roots and permissive torq dirs are fixed.
    for writable_by in (0o020, 0o002):
      os.chmod(cache_dir, 0o755 | writable_by)
      os.chmod(torq_dir, 0o755)
      os.chmod(nested, 0o755)

      setup_cache_dir(torq_dir, "simpleperf", "bin/linux")

      self.assertEqual(stat.S_IMODE(os.stat(cache_dir).st_mode), 0o700)
      self.assertEqual(stat.S_IMODE(os.stat(torq_dir).st_mode), 0o700)
      self.assertEqual(stat.S_IMODE(os.stat(nested).st_mode), 0o700)

    # Path traversal and absolute subdirectory components are rejected.
    for invalid_subdir in ("..", "simpleperf/../other", "/abs"):
      with self.assertRaises(ValueError):
        setup_cache_dir(torq_dir, invalid_subdir)

  def test_set_default_subparser(self):
    parser, error = create_parser_from_cli("torq --serial 0.0.0.0 -d 3000")

    self.assertNotEqual(parser, None)
    self.assertEqual(error, None)

    parser_args = vars(parser.parse_args())

    self.assertEqual(parser_args["serial"], ["0.0.0.0"])
    self.assertEqual(parser_args["subcommands"], "profiler")
    self.assertEqual(parser_args["dur_ms"], 3000)

  def test_set_default_subparser_with_global_option_after_non_global_option(
      self):
    parser, error = create_parser_from_cli("torq -d 3000 --serial 0.0.0.0")

    self.assertEqual(parser, None)
    self.assertNotEqual(error, None)
    self.assertEqual(
        error.message,
        ("Global options like --serial must come before subcommand arguments."))
    self.assertEqual(error.suggestion,
                     ("Place global options at the beginning of the command."))

  def test_set_default_subparser_with_help_after_non_global_option(self):
    parser, error = create_parser_from_cli("torq profiler -d 3000 --help")

    self.assertNotEqual(parser, None)
    self.assertEqual(error, None)

    with self.assertRaises(SystemExit):
      parser.parse_args()

  def test_set_non_default_subparser_with_help_after_non_global_option(self):
    parser, error = create_parser_from_cli("torq vm --help")

    self.assertNotEqual(parser, None)
    self.assertEqual(error, None)

    with self.assertRaises(SystemExit):
      parser.parse_args()

  def test_global_help(self):
    parser, error = create_parser_from_cli("torq --help")

    self.assertNotEqual(parser, None)
    self.assertEqual(error, None)

    with self.assertRaises(SystemExit):
      parser.parse_args()

  def test_set_default_subparser_with_subcommand_help(self):
    parser, error = create_parser_from_cli("torq profiler --help")

    self.assertNotEqual(parser, None)
    self.assertEqual(error, None)

    with self.assertRaises(SystemExit):
      parser.parse_args()

  def test_set_default_subparser_with_subcommand_as_argument(self):
    parser, error = create_parser_from_cli(
        "torq --included-ftrace-events trigger")

    self.assertNotEqual(parser, None)
    self.assertEqual(error, None)

    parser_args = vars(parser.parse_args())

    self.assertEqual(parser_args["subcommands"], "profiler")
    self.assertEqual(parser_args["included_ftrace_events"], ["trigger"])


if __name__ == '__main__':
  unittest.main()
