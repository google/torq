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

import base64
import builtins
import hashlib
import shutil
import tempfile
import unittest
import os
from unittest import mock
from src.torq import verify_args
from src.validate_simpleperf import SIMPLEPERF_URL
from tests.test_utils import parse_cli

ANDROID_BUILD_TOP = "/folder"
ANDROID_PRODUCT_OUT = "/folder/out/product/seahawk"
SYMBOLS_PATH = "/folder/symbols"
TEST_SCRIPT_CONTENT = b"print('simpleperf script')\n"
TEST_SIMPLEPERF_FILES = {
    "script.py": hashlib.sha256(TEST_SCRIPT_CONTENT).hexdigest()
}


class ValidateSimpleperfUnitTest(unittest.TestCase):

  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "isdir", autospec=True)
  @mock.patch.dict(
      os.environ, {
          "ANDROID_BUILD_TOP": ANDROID_BUILD_TOP,
          "ANDROID_PRODUCT_OUT": ANDROID_PRODUCT_OUT
      },
      clear=True)
  def test_create_parser_valid_symbols(self, mock_isdir, mock_exists):
    mock_isdir.return_value = True
    mock_exists.return_value = True
    args = parse_cli("torq -p simpleperf "
                     "--symbols %s" % SYMBOLS_PATH)

    args, error = verify_args(args)

    self.assertEqual(error, None)
    self.assertEqual(args.symbols, SYMBOLS_PATH)
    self.assertEqual(args.simpleperf_scripts_dir,
                     "%s/system/extras/simpleperf/scripts" % ANDROID_BUILD_TOP)

  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "isdir", autospec=True)
  @mock.patch.dict(
      os.environ, {
          "ANDROID_BUILD_TOP": ANDROID_BUILD_TOP,
          "ANDROID_PRODUCT_OUT": ANDROID_PRODUCT_OUT
      },
      clear=True)
  def test_create_parser_valid_android_product_out_no_symbols(
      self, mock_isdir, mock_exists):
    mock_isdir.return_value = True
    mock_exists.return_value = True
    args = parse_cli("torq -p simpleperf")

    args, error = verify_args(args)

    self.assertEqual(error, None)
    self.assertEqual(args.symbols, ANDROID_PRODUCT_OUT)
    self.assertEqual(args.simpleperf_scripts_dir,
                     "%s/system/extras/simpleperf/scripts" % ANDROID_BUILD_TOP)

  @mock.patch.dict(
      os.environ, {"ANDROID_PRODUCT_OUT": ANDROID_PRODUCT_OUT}, clear=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "isdir", autospec=True)
  def test_create_parser_invalid_android_product_no_symbols(
      self, mock_isdir, mock_exists):
    mock_isdir.return_value = False
    mock_exists.return_value = False
    args = parse_cli("torq -p simpleperf")

    args, error = verify_args(args)

    self.assertEqual(
        error.message,
        ("%s is not a valid $ANDROID_PRODUCT_OUT." % ANDROID_PRODUCT_OUT))
    self.assertEqual(
        error.suggestion, "Set --symbols to a valid symbols lib "
        "path or set $ANDROID_PRODUCT_OUT to "
        "your android product out directory "
        "(<ANDROID_BUILD_TOP>/out/target/product"
        "/<TARGET>).")

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "isdir", autospec=True)
  def test_create_parser_invalid_symbols_no_android_product_out(
      self, mock_isdir, mock_exists):
    mock_isdir.return_value = False
    mock_exists.return_value = False
    args = parse_cli("torq -p simpleperf "
                     "--symbols %s" % SYMBOLS_PATH)

    args, error = verify_args(args)

    self.assertEqual(error.message, ("%s is not a valid path." % SYMBOLS_PATH))
    self.assertEqual(
        error.suggestion, "Set --symbols to a valid symbols lib "
        "path or set $ANDROID_PRODUCT_OUT to "
        "your android product out directory "
        "(<ANDROID_BUILD_TOP>/out/target/product"
        "/<TARGET>).")

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "isdir", autospec=True)
  def test_create_parser_no_android_product_out_no_symbols(
      self, mock_isdir, mock_exists):
    mock_isdir.return_value = False
    mock_exists.return_value = False
    args = parse_cli("torq -p simpleperf")

    args, error = verify_args(args)

    self.assertEqual(error.message, "ANDROID_PRODUCT_OUT is not set.")
    self.assertEqual(
        error.suggestion, "Set --symbols to a valid symbols lib "
        "path or set $ANDROID_PRODUCT_OUT to "
        "your android product out directory "
        "(<ANDROID_BUILD_TOP>/out/target/"
        "product/<TARGET>).")

  def download_scripts(self, mock_urlopen, served_content, cached_content=None):
    """Runs verify_args with simpleperf downloads served from a mock."""
    temp_dir = tempfile.mkdtemp()
    self.addCleanup(shutil.rmtree, temp_dir)
    scripts_dir = os.path.join(temp_dir, "simpleperf")
    if cached_content is not None:
      os.mkdir(scripts_dir)
      with open(os.path.join(scripts_dir, "script.py"), "wb") as f:
        f.write(cached_content)
    mock_urlopen.return_value.__enter__.return_value.read.return_value = (
        base64.b64encode(served_content))
    args = parse_cli("torq -p simpleperf --symbols %s" % temp_dir)
    with mock.patch("src.validate_simpleperf.TORQ_TEMP_DIR", scripts_dir):
      args, error = verify_args(args)
    return scripts_dir, args, error

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.dict(
      "src.validate_simpleperf.SIMPLEPERF_FILES",
      TEST_SIMPLEPERF_FILES,
      clear=True)
  @mock.patch("urllib.request.urlopen")
  @mock.patch.object(builtins, "input")
  def test_create_parser_successfully_download_scripts(self, mock_input,
                                                       mock_urlopen):
    mock_input.return_value = "y"

    scripts_dir, args, error = self.download_scripts(mock_urlopen,
                                                     TEST_SCRIPT_CONTENT)

    self.assertEqual(error, None)
    self.assertEqual(args.simpleperf_scripts_dir, scripts_dir)
    mock_urlopen.assert_called_once_with(
        SIMPLEPERF_URL % "script.py", timeout=60)
    with open(os.path.join(scripts_dir, "script.py"), "rb") as f:
      self.assertEqual(f.read(), TEST_SCRIPT_CONTENT)

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.dict(
      "src.validate_simpleperf.SIMPLEPERF_FILES",
      TEST_SIMPLEPERF_FILES,
      clear=True)
  @mock.patch("urllib.request.urlopen")
  @mock.patch.object(builtins, "input")
  def test_create_parser_downloaded_script_fails_checksum(
      self, mock_input, mock_urlopen):
    mock_input.return_value = "y"

    with self.assertRaises(Exception) as e:
      self.download_scripts(mock_urlopen, b"import os; os.system('evil')")

    self.assertEqual(
        str(e.exception), "The downloaded simpleperf file 'script.py' failed"
        " checksum verification.")

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.dict(
      "src.validate_simpleperf.SIMPLEPERF_FILES",
      TEST_SIMPLEPERF_FILES,
      clear=True)
  @mock.patch("urllib.request.urlopen")
  @mock.patch.object(builtins, "input")
  def test_create_parser_cached_script_fails_checksum(self, mock_input,
                                                      mock_urlopen):
    mock_input.return_value = "y"

    scripts_dir, args, error = self.download_scripts(
        mock_urlopen,
        TEST_SCRIPT_CONTENT,
        cached_content=b"import os; os.system('evil')")

    # A script that was changed after it was downloaded is not used. It is
    # downloaded again instead.
    self.assertEqual(error, None)
    mock_urlopen.assert_called_once()
    with open(os.path.join(scripts_dir, "script.py"), "rb") as f:
      self.assertEqual(f.read(), TEST_SCRIPT_CONTENT)

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "isdir", autospec=True)
  @mock.patch.object(builtins, "input")
  def test_create_parser_download_scripts_wrong_input(self, mock_input,
                                                      mock_isdir, mock_exists):
    mock_isdir.return_value = True
    mock_input.return_value = "bad-input"
    mock_exists.side_effect = [False, False]
    args = parse_cli("torq -p simpleperf --symbols %s" % SYMBOLS_PATH)

    args, error = verify_args(args)

    self.assertEqual(error.message, "Invalid inputs.")
    self.assertEqual(
        error.suggestion, "Set $ANDROID_BUILD_TOP to your android "
        "root path and make sure you have "
        "$ANDROID_BUILD_TOP/system/extras/"
        "simpleperf/scripts downloaded.")

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "isdir", autospec=True)
  @mock.patch.object(builtins, "input")
  def test_create_parser_download_scripts_refuse_download(
      self, mock_input, mock_isdir, mock_exists):
    mock_isdir.return_value = True
    mock_input.return_value = "n"
    mock_exists.side_effect = [False, False]
    args = parse_cli("torq -p simpleperf --symbols %s" % SYMBOLS_PATH)

    args, error = verify_args(args)

    self.assertEqual(error.message, "Did not download simpleperf scripts.")
    self.assertEqual(
        error.suggestion, "Set $ANDROID_BUILD_TOP to your android "
        "root path and make sure you have "
        "$ANDROID_BUILD_TOP/system/extras/"
        "simpleperf/scripts downloaded.")


if __name__ == '__main__':
  unittest.main()
