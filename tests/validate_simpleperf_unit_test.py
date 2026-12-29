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
import stat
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
TEST_NESTED_LIB_CONTENT = b"\x7fELFlibsimpleperf"
TEST_SIMPLEPERF_FILES = {
    "script.py":
        hashlib.sha256(TEST_SCRIPT_CONTENT).hexdigest(),
    "bin/linux/x86_64/lib.so":
        hashlib.sha256(TEST_NESTED_LIB_CONTENT).hexdigest(),
}


def mode(path):
  return stat.S_IMODE(os.stat(path).st_mode)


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

  def make_temp_cache_dirs(self, cache_mode=0o755, cached_files=None):
    """Creates a temporary .cache/torq/simpleperf hierarchy for download tests."""
    temp_dir = tempfile.mkdtemp()
    self.addCleanup(shutil.rmtree, temp_dir)
    cache_dir = os.path.join(temp_dir, ".cache")
    torq_dir = os.path.join(cache_dir, "torq")
    scripts_dir = os.path.join(torq_dir, "simpleperf")
    os.mkdir(cache_dir)
    os.chmod(cache_dir, cache_mode)
    if cached_files is not None:
      for rel_path, content in cached_files.items():
        full_path = os.path.join(scripts_dir, rel_path)
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "wb") as f:
          f.write(content)
    return temp_dir, cache_dir, torq_dir, scripts_dir

  def configure_mock_urlopen(self, mock_urlopen, served_files):
    """Configures mock_urlopen to serve base64-encoded content per file URL."""
    url_to_content = {
        SIMPLEPERF_URL % name: base64.b64encode(content)
        for name, content in served_files.items()
    }

    def fake_urlopen(url, timeout=60):
      resp = mock.MagicMock()
      resp.__enter__.return_value.read.return_value = url_to_content[url]
      return resp

    mock_urlopen.side_effect = fake_urlopen

  def download_scripts(self,
                       mock_urlopen,
                       served_files,
                       cached_files=None,
                       cache_mode=0o755,
                       temp_dirs=None):
    """Runs verify_args with simpleperf downloads served from a mock."""
    if temp_dirs is None:
      temp_dirs = self.make_temp_cache_dirs(
          cache_mode=cache_mode, cached_files=cached_files)
    temp_dir, _, _, scripts_dir = temp_dirs
    self.configure_mock_urlopen(mock_urlopen, served_files)
    args = parse_cli("torq -p simpleperf --symbols %s" % temp_dir)
    with mock.patch("src.validate_simpleperf.SIMPLEPERF_TEMP_DIR", scripts_dir):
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
    temp_dirs = self.make_temp_cache_dirs()
    _, cache_dir, torq_dir, _ = temp_dirs

    scripts_dir, args, error = self.download_scripts(
        mock_urlopen, {
            "script.py": TEST_SCRIPT_CONTENT,
            "bin/linux/x86_64/lib.so": TEST_NESTED_LIB_CONTENT,
        },
        temp_dirs=temp_dirs)

    self.assertEqual(error, None)
    self.assertEqual(args.simpleperf_scripts_dir, scripts_dir)
    self.assertEqual(mock_urlopen.call_args_list, [
        mock.call(SIMPLEPERF_URL % "script.py", timeout=60),
        mock.call(SIMPLEPERF_URL % "bin/linux/x86_64/lib.so", timeout=60),
    ])
    # ~/.cache (not group/other writable) keeps its permissions, while torq,
    # simpleperf, and nested subdirectories are private (0o700).
    self.assertEqual(
        [mode(cache_dir), mode(torq_dir),
         mode(scripts_dir)], [0o755, 0o700, 0o700])
    for rel_dir in ("bin", "bin/linux", "bin/linux/x86_64"):
      self.assertEqual(mode(os.path.join(scripts_dir, rel_dir)), 0o700)
    script_path = os.path.join(scripts_dir, "script.py")
    nested_path = os.path.join(scripts_dir, "bin/linux/x86_64/lib.so")
    with open(script_path, "rb") as f:
      self.assertEqual(f.read(), TEST_SCRIPT_CONTENT)
    with open(nested_path, "rb") as f:
      self.assertEqual(f.read(), TEST_NESTED_LIB_CONTENT)
    self.assertEqual([mode(script_path), mode(nested_path)], [0o600, 0o600])
    self.assertFalse(os.path.exists(script_path + ".tmp"))
    self.assertFalse(os.path.exists(nested_path + ".tmp"))

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.dict(
      "src.validate_simpleperf.SIMPLEPERF_FILES",
      TEST_SIMPLEPERF_FILES,
      clear=True)
  @mock.patch("urllib.request.urlopen")
  @mock.patch.object(builtins, "input")
  def test_create_parser_download_scripts_fixes_cache_dir_permissions(
      self, mock_input, mock_urlopen):
    mock_input.return_value = "y"

    for writable_by in (0o020, 0o002):
      temp_dirs = self.make_temp_cache_dirs(cache_mode=0o755 | writable_by)
      _, cache_dir, torq_dir, scripts_dir = temp_dirs
      os.makedirs(scripts_dir, exist_ok=True)
      os.chmod(torq_dir, 0o755)
      os.chmod(scripts_dir, 0o755)

      self.download_scripts(
          mock_urlopen, {
              "script.py": TEST_SCRIPT_CONTENT,
              "bin/linux/x86_64/lib.so": TEST_NESTED_LIB_CONTENT,
          },
          temp_dirs=temp_dirs)

      self.assertEqual(
          [mode(cache_dir), mode(torq_dir),
           mode(scripts_dir)], [0o700, 0o700, 0o700])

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
    temp_dirs = self.make_temp_cache_dirs()
    _, _, _, scripts_dir = temp_dirs

    with self.assertRaises(Exception) as e:
      self.download_scripts(
          mock_urlopen, {
              "script.py": b"import os; os.system('evil')",
              "bin/linux/x86_64/lib.so": TEST_NESTED_LIB_CONTENT,
          },
          temp_dirs=temp_dirs)

    self.assertEqual(
        str(e.exception), "The downloaded simpleperf file 'script.py' failed"
        " checksum verification.")
    self.assertEqual(os.listdir(scripts_dir), [])
    self.assertFalse(os.path.exists(os.path.join(scripts_dir, "script.py")))
    self.assertFalse(os.path.exists(os.path.join(scripts_dir, "script.py.tmp")))

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.dict(
      "src.validate_simpleperf.SIMPLEPERF_FILES",
      TEST_SIMPLEPERF_FILES,
      clear=True)
  @mock.patch("urllib.request.urlopen")
  @mock.patch.object(os, "replace", side_effect=OSError("replace failed"))
  @mock.patch.object(builtins, "input")
  def test_create_parser_download_script_replace_failure_cleans_up_tmp(
      self, mock_input, mock_replace, mock_urlopen):
    mock_input.return_value = "y"
    temp_dirs = self.make_temp_cache_dirs()
    _, _, _, scripts_dir = temp_dirs

    with self.assertRaises(OSError):
      self.download_scripts(
          mock_urlopen, {
              "script.py": TEST_SCRIPT_CONTENT,
              "bin/linux/x86_64/lib.so": TEST_NESTED_LIB_CONTENT,
          },
          temp_dirs=temp_dirs)

    self.assertEqual(os.listdir(scripts_dir), [])
    self.assertFalse(os.path.exists(os.path.join(scripts_dir, "script.py.tmp")))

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
        mock_urlopen, {
            "script.py": TEST_SCRIPT_CONTENT,
            "bin/linux/x86_64/lib.so": TEST_NESTED_LIB_CONTENT,
        },
        cached_files={
            "script.py": b"import os; os.system('evil')",
            "bin/linux/x86_64/lib.so": TEST_NESTED_LIB_CONTENT,
        })

    # A script that was changed after it was downloaded is not used. It is
    # downloaded again instead.
    self.assertEqual(error, None)
    self.assertEqual(mock_urlopen.call_count, 2)
    with open(os.path.join(scripts_dir, "script.py"), "rb") as f:
      self.assertEqual(f.read(), TEST_SCRIPT_CONTENT)
    with open(os.path.join(scripts_dir, "bin/linux/x86_64/lib.so"), "rb") as f:
      self.assertEqual(f.read(), TEST_NESTED_LIB_CONTENT)

  @mock.patch.dict(os.environ, {}, clear=True)
  @mock.patch.dict(
      "src.validate_simpleperf.SIMPLEPERF_FILES",
      TEST_SIMPLEPERF_FILES,
      clear=True)
  @mock.patch(
      "src.validate_simpleperf.temp_simpleperf_scripts_exist",
      return_value=False)
  @mock.patch("urllib.request.urlopen")
  @mock.patch.object(builtins, "input")
  def test_create_parser_failed_to_download_scripts(self, mock_input,
                                                    mock_urlopen,
                                                    mock_scripts_exist):
    mock_input.return_value = "y"

    with self.assertRaises(Exception) as e:
      self.download_scripts(
          mock_urlopen, {
              "script.py": TEST_SCRIPT_CONTENT,
              "bin/linux/x86_64/lib.so": TEST_NESTED_LIB_CONTENT,
          })

    self.assertEqual(
        str(e.exception), "Error while downloading simpleperf scripts. Try "
        "again or set $ANDROID_BUILD_TOP to your android root "
        "path and make sure you have $ANDROID_BUILD_TOP/system"
        "/extras/simpleperf/scripts downloaded.")

  @mock.patch.dict(
      os.environ, {"ANDROID_BUILD_TOP": ANDROID_BUILD_TOP}, clear=True)
  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "isdir", autospec=True)
  @mock.patch.object(builtins, "input")
  def test_create_parser_download_scripts_wrong_input(self, mock_input,
                                                      mock_isdir, mock_exists,
                                                      mock_isfile):
    mock_isdir.return_value = True
    mock_input.return_value = "bad-input"
    mock_exists.return_value = False
    mock_isfile.return_value = False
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
  @mock.patch.object(os.path, "isfile", autospec=True)
  @mock.patch.object(os.path, "exists", autospec=True)
  @mock.patch.object(os.path, "isdir", autospec=True)
  @mock.patch.object(builtins, "input")
  def test_create_parser_download_scripts_refuse_download(
      self, mock_input, mock_isdir, mock_exists, mock_isfile):
    mock_isdir.return_value = True
    mock_input.return_value = "n"
    mock_exists.return_value = False
    mock_isfile.return_value = False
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
