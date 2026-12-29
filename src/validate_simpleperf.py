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
import hashlib
import os
import sys
import urllib.request
from .base import ValidationError
from .handle_input import HandleInput
from .utils import (TORQ_TEMP_DIR, path_exists, dir_exists, is_bazel,
                    setup_cache_dir, verify_checksum)

# simpleperf's host scripts and native library are downloaded from a pinned
# commit. Each file is checked against its SHA-256 before it is saved, and
# again on every run before it is used. To update, set the new commit and
# replace each SHA-256 with the output of
#   curl -s "<SIMPLEPERF_URL % file>" | base64 --decode | sha256sum
SIMPLEPERF_COMMIT = "fc2494a2abd7ab21774d03deb09c1362bbb0bba8"
SIMPLEPERF_URL = ("https://android.googlesource.com/platform/system/extras/+/"
                  f"{SIMPLEPERF_COMMIT}/simpleperf/scripts/%s?format=TEXT")
SIMPLEPERF_FILES = {
    "binary_cache_builder.py":
        "81ae285c008442dafce668b94312ad3f266777607413ae2005beebd91449a703",
    "gecko_profile_generator.py":
        "d552c14370f2b9d514abfd463fc1d6e44a8a698cd059d37d679c3d893f67babe",
    "simpleperf_report_lib.py":
        "b14d3d8a497e8ea410db660f1b2dabc2be24fbef28fc4890784c267c1faf3241",
    "simpleperf_utils.py":
        "3e4f859c08441c577f8c7a1175b738f9480f4af7848f249ed755021792d14239",
    "etm_types.py":
        "c014cf4876d8f665e06e0b475a2a8748be618ff9e574bc8d3b6a7265e59f3122",
}
if sys.platform == "darwin":
  SIMPLEPERF_FILES["bin/darwin/x86_64/libsimpleperf_report.dylib"] = (
      "091cbbfc8d983ee4f08bbd4fcb1daf2f7d822be57b1f5464db4fc156507c4f42")
else:
  SIMPLEPERF_FILES["bin/linux/x86_64/libsimpleperf_report.so"] = (
      "b27416a7d235a03f70bf04200f30abb1819ce10bbfbbce0bd00abef979bd9653")
# A per-user directory: unlike a shared /tmp directory, other users cannot
# place files in it for torq to run.
SIMPLEPERF_TEMP_DIR = os.path.join(TORQ_TEMP_DIR,
                                   "simpleperf-" + SIMPLEPERF_COMMIT[:12])
SIMPLEPERF_SCRIPTS_DIR = "/system/extras/simpleperf/scripts"
BUILDER_SCRIPT = SIMPLEPERF_SCRIPTS_DIR + "/binary_cache_builder.py"


def verify_simpleperf_args(args):
  args.simpleperf_scripts_dir = SIMPLEPERF_TEMP_DIR
  if not is_bazel() and ("ANDROID_BUILD_TOP" in os.environ and
                         path_exists(os.environ["ANDROID_BUILD_TOP"] +
                                     BUILDER_SCRIPT)):
    args.simpleperf_scripts_dir = (
        os.environ["ANDROID_BUILD_TOP"] + SIMPLEPERF_SCRIPTS_DIR)

  if args.symbols is None or not dir_exists(args.symbols):
    if args.symbols is not None:
      return None, ValidationError(
          ("%s is not a valid path." % args.symbols),
          "Set --symbols to a valid symbols lib path or set "
          "$ANDROID_PRODUCT_OUT to your android product out directory "
          "(<ANDROID_BUILD_TOP>/out/target/product/<TARGET>).")
    if "ANDROID_PRODUCT_OUT" not in os.environ:
      return None, ValidationError(
          "ANDROID_PRODUCT_OUT is not set.",
          "Set --symbols to a valid symbols lib path or set "
          "$ANDROID_PRODUCT_OUT to your android product out directory "
          "(<ANDROID_BUILD_TOP>/out/target/product/<TARGET>).")
    if not dir_exists(os.environ["ANDROID_PRODUCT_OUT"]):
      return None, ValidationError(
          ("%s is not a valid $ANDROID_PRODUCT_OUT." %
           (os.environ["ANDROID_PRODUCT_OUT"])),
          "Set --symbols to a valid symbols lib path or set "
          "$ANDROID_PRODUCT_OUT to your android product out directory "
          "(<ANDROID_BUILD_TOP>/out/target/product/<TARGET>).")
    args.symbols = os.environ["ANDROID_PRODUCT_OUT"]

  if args.simpleperf_scripts_dir != SIMPLEPERF_TEMP_DIR or temp_simpleperf_scripts_exist(
  ):
    return args, None

  error = download_simpleperf_scripts()

  if error is not None:
    return None, error

  return args, None


def download_simpleperf_scripts():
  fail_suggestion = ("Set $ANDROID_BUILD_TOP to your android root "
                     "path and make sure you have $ANDROID_BUILD_TOP"
                     "/system/extras/simpleperf/scripts "
                     "downloaded.")

  def download_accepted_callback():
    torq_dir = os.path.dirname(SIMPLEPERF_TEMP_DIR)
    simpleperf_subdir = os.path.basename(SIMPLEPERF_TEMP_DIR)
    setup_cache_dir(torq_dir, simpleperf_subdir)
    for name, sha256 in SIMPLEPERF_FILES.items():
      with urllib.request.urlopen(
          SIMPLEPERF_URL % name, timeout=60) as response:
        content = base64.b64decode(response.read())
      if hashlib.sha256(content).hexdigest() != sha256:
        raise Exception("The downloaded simpleperf file '%s' failed checksum"
                        " verification." % name)
      path = os.path.join(SIMPLEPERF_TEMP_DIR, name)
      rel_dir = os.path.dirname(name)
      if rel_dir:
        setup_cache_dir(torq_dir, simpleperf_subdir, rel_dir)
      tmp_path = path + ".tmp"
      try:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as file:
          file.write(content)
        os.replace(tmp_path, path)
      except BaseException:
        if os.path.exists(tmp_path):
          os.remove(tmp_path)
        raise

    if not temp_simpleperf_scripts_exist():
      raise Exception("Error while downloading simpleperf scripts. Try again "
                      "or set $ANDROID_BUILD_TOP to your android root path and "
                      "make sure you have $ANDROID_BUILD_TOP/system/extras/"
                      "simpleperf/scripts downloaded.")
    return None

  def rejected_callback():
    return ValidationError("Did not download simpleperf scripts.",
                           fail_suggestion)

  return (HandleInput(("You do not have an Android Root configured "
                       "with the simpleperf directory. To use "
                       "simpleperf, torq will download simpleperf "
                       "scripts to '%s'. Are you ok with this download?"
                       " [Y/n]: " % SIMPLEPERF_TEMP_DIR),
                      fail_suggestion, {
                          "y": download_accepted_callback,
                          "n": rejected_callback
                      },
                      default_choice="y").handle_input())


def temp_simpleperf_scripts_exist():
  return all(
      verify_checksum(os.path.join(SIMPLEPERF_TEMP_DIR, name), sha256)
      for name, sha256 in SIMPLEPERF_FILES.items())
