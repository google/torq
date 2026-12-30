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
import subprocess
import sys
import unittest
from unittest import mock
from src.base import (ANDROID_SDK_VERSION_S, ANDROID_SDK_VERSION_T,
                      PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)
from src.config_builder import (build_android_qnx_config, build_custom_config,
                                build_default_config, build_lightweight_config,
                                build_memory_config, build_qnx_config)
from src.profiler import DEFAULT_DUR_MS, ProfilerCommand
from tests.test_utils import (generate_mock_completed_process, parameterized,
                              run_cli)

TEST_FAILURE_MSG = "Test failure."
TEST_DUR_MS = 9000
TEST_DELIMITER = "TORQ_CONFIG_test"
# A custom config that would run commands if a shell interpreted it.
CUSTOM_CONFIG_WITH_SHELL_SYNTAX = ("duration_ms: 9000\n"
                                   "# $(echo command substitution ran >&2)\n"
                                   "# `echo backticks ran >&2`\n"
                                   "EOF\n"
                                   "echo here-document ended early >&2\n")
INVALID_DUR_MS = "invalid-dur-ms"
OLD_PERFETTO_VERSION = (53, 0)

COMMON_DEFAULT_SYS_EVENTS = f'''\
      stat_period_ms: 500
      stat_counters: STAT_CPU_TIMES
      stat_counters: STAT_FORK_COUNT
      meminfo_period_ms: 1000
      meminfo_counters: MEMINFO_ACTIVE_ANON
      meminfo_counters: MEMINFO_ACTIVE_FILE
      meminfo_counters: MEMINFO_INACTIVE_ANON
      meminfo_counters: MEMINFO_INACTIVE_FILE
      meminfo_counters: MEMINFO_KERNEL_STACK
      meminfo_counters: MEMINFO_MLOCKED
      meminfo_counters: MEMINFO_SHMEM
      meminfo_counters: MEMINFO_SLAB
      meminfo_counters: MEMINFO_SLAB_UNRECLAIMABLE
      meminfo_counters: MEMINFO_VMALLOC_USED
      meminfo_counters: MEMINFO_MEM_FREE
      meminfo_counters: MEMINFO_SWAP_FREE
      vmstat_period_ms: 1000
      vmstat_counters: VMSTAT_PGFAULT
      vmstat_counters: VMSTAT_PGMAJFAULT
      vmstat_counters: VMSTAT_PGFREE
      vmstat_counters: VMSTAT_PGPGIN
      vmstat_counters: VMSTAT_PGPGOUT
      vmstat_counters: VMSTAT_PSWPIN
      vmstat_counters: VMSTAT_PSWPOUT
      vmstat_counters: VMSTAT_PGSCAN_DIRECT
      vmstat_counters: VMSTAT_PGSTEAL_DIRECT
      vmstat_counters: VMSTAT_PGSCAN_KSWAPD
      vmstat_counters: VMSTAT_PGSTEAL_KSWAPD
      vmstat_counters: VMSTAT_WORKINGSET_REFAULT'''

COMMON_DEFAULT_FTRACE_EVENTS = f'''\
      ftrace_events: "dmabuf_heap/dma_heap_stat"
      ftrace_events: "ftrace/print"
      ftrace_events: "gpu_mem/gpu_mem_total"
      ftrace_events: "ion/ion_stat"
      ftrace_events: "kmem/ion_heap_grow"
      ftrace_events: "kmem/ion_heap_shrink"
      ftrace_events: "kmem/rss_stat"
      ftrace_events: "lowmemorykiller/lowmemory_kill"
      ftrace_events: "mm_event/mm_event_record"
      ftrace_events: "oom/mark_victim"
      ftrace_events: "oom/oom_score_adj_update"
      ftrace_events: "power/cpu_frequency"
      ftrace_events: "power/cpu_idle"
      ftrace_events: "power/gpu_frequency"
      ftrace_events: "power/suspend_resume"
      ftrace_events: "power/wakeup_source_activate"
      ftrace_events: "power/wakeup_source_deactivate"
      ftrace_events: "sched/sched_blocked_reason"
      ftrace_events: "sched/sched_process_exit"
      ftrace_events: "sched/sched_process_free"
      ftrace_events: "sched/sched_switch"
      ftrace_events: "sched/sched_wakeup"
      ftrace_events: "sched/sched_wakeup_new"
      ftrace_events: "sched/sched_waking"
      ftrace_events: "task/task_newtask"
      ftrace_events: "task/task_rename"
      ftrace_events: "vmscan/*"
      ftrace_events: "workqueue/*"'''

COMMON_DEFAULT_ATRACE_EVENTS = f'''\
      atrace_categories: "aidl"
      atrace_categories: "am"
      atrace_categories: "dalvik"
      atrace_categories: "binder_lock"
      atrace_categories: "binder_driver"
      atrace_categories: "bionic"
      atrace_categories: "camera"
      atrace_categories: "disk"
      atrace_categories: "freq"
      atrace_categories: "idle"
      atrace_categories: "gfx"
      atrace_categories: "hal"
      atrace_categories: "input"
      atrace_categories: "pm"
      atrace_categories: "power"
      atrace_categories: "res"
      atrace_categories: "rro"
      atrace_categories: "sched"
      atrace_categories: "sm"
      atrace_categories: "ss"
      atrace_categories: "thermal"
      atrace_categories: "video"
      atrace_categories: "view"
      atrace_categories: "wm"
      atrace_apps: "*"'''

COMMON_DEFAULT_CONFIG_BEGINNING_STRING = f'''\
<<EOF

buffers: {{
  size_kb: 4096
  fill_policy: RING_BUFFER
}}
buffers {{
  size_kb: 4096
  fill_policy: RING_BUFFER
}}
buffers: {{
  size_kb: 260096
  fill_policy: RING_BUFFER
}}
data_sources: {{
  config {{
    name: "linux.process_stats"
    process_stats_config {{
      scan_all_processes_on_start: true
    }}
  }}
}}
data_sources: {{
  config {{
    name: "android.log"
    android_log_config {{'''

COMMON_DEFAULT_CONFIG_SYS_STATS_BEGINNING = f'''\
    }}
  }}
}}
data_sources {{
  config {{
    name: "android.packages_list"
  }}
}}
data_sources: {{
  config {{
    name: "linux.sys_stats"
    target_buffer: 1
    sys_stats_config {{'''

CPUFREQ_STRING_NEW_ANDROID = f'      cpufreq_period_ms: 500'

COMMON_DEFAULT_CONFIG_FTRACE_BEGINNING = f'''\
    }}
  }}
}}
data_sources: {{
  config {{
    name: "android.surfaceflinger.frametimeline"
    target_buffer: 2
  }}
}}
data_sources: {{
  config {{
    name: "linux.ftrace"
    target_buffer: 2
    ftrace_config {{'''

COMMON_DEFAULT_CONFIG_MIDDLE_STRING = f'''\
      buffer_size_kb: 16384
      drain_period_ms: 150
      symbolize_ksyms: true
    }}
  }}
}}

data_sources {{
  config {{
    name: "perfetto.metatrace"
    target_buffer: 2
  }}
  producer_name_filter: "perfetto.traced_probes"
}}'''

COMMON_CONFIG_ENDING_STRING = f'''\
write_into_file: true
file_write_period_ms: 5000
max_file_size_bytes: 100000000000
flush_period_ms: 5000
trace_all_machines: true
incremental_state_config {{
  clear_period_ms: 5000
}}

'''

CONFIG_ENDING_STRING_OLD_PERFETTO_VERSION = f'''\
write_into_file: true
file_write_period_ms: 5000
max_file_size_bytes: 100000000000
flush_period_ms: 5000
incremental_state_config {{
  clear_period_ms: 5000
}}

'''

DEFAULT_CONFIG_9000_DUR_MS = f'''\
{COMMON_DEFAULT_CONFIG_BEGINNING_STRING}
      min_prio: PRIO_VERBOSE
{COMMON_DEFAULT_CONFIG_SYS_STATS_BEGINNING}
{COMMON_DEFAULT_SYS_EVENTS}
{CPUFREQ_STRING_NEW_ANDROID}
{COMMON_DEFAULT_CONFIG_FTRACE_BEGINNING}
{COMMON_DEFAULT_FTRACE_EVENTS}
{COMMON_DEFAULT_ATRACE_EVENTS}
{COMMON_DEFAULT_CONFIG_MIDDLE_STRING}
duration_ms: {TEST_DUR_MS}
{COMMON_CONFIG_ENDING_STRING}
EOF'''

DEFAULT_CONFIG_9000_DUR_MS_OLD_PERFETTO_VERSION = f'''\
{COMMON_DEFAULT_CONFIG_BEGINNING_STRING}
      min_prio: PRIO_VERBOSE
{COMMON_DEFAULT_CONFIG_SYS_STATS_BEGINNING}
{COMMON_DEFAULT_SYS_EVENTS}
{CPUFREQ_STRING_NEW_ANDROID}
{COMMON_DEFAULT_CONFIG_FTRACE_BEGINNING}
{COMMON_DEFAULT_FTRACE_EVENTS}
{COMMON_DEFAULT_ATRACE_EVENTS}
{COMMON_DEFAULT_CONFIG_MIDDLE_STRING}
duration_ms: {TEST_DUR_MS}
{CONFIG_ENDING_STRING_OLD_PERFETTO_VERSION}
EOF'''

LIGHTWEIGHT_CONFIG_9000_DUR_MS = f'''\
{COMMON_DEFAULT_CONFIG_BEGINNING_STRING}
      min_prio: PRIO_ERROR
{COMMON_DEFAULT_CONFIG_SYS_STATS_BEGINNING}
      stat_period_ms: 500
      stat_counters: STAT_CPU_TIMES
      meminfo_period_ms: 1000
      meminfo_counters: MEMINFO_MEM_FREE
{CPUFREQ_STRING_NEW_ANDROID}
    }}
  }}
}}

data_sources: {{
  config {{
    name: "linux.ftrace"
    target_buffer: 2
    ftrace_config {{
      ftrace_events: "power/cpu_idle"
      ftrace_events: "sched/sched_blocked_reason"
      ftrace_events: "sched/sched_switch"
      ftrace_events: "sched/sched_wakeup"
      ftrace_events: "sched/sched_wakeup_new"
      ftrace_events: "sched/sched_waking"
      atrace_categories: "aidl"
      atrace_categories: "am"
      atrace_categories: "binder_lock"
      atrace_categories: "binder_driver"
      atrace_categories: "dalvik"
      atrace_categories: "disk"
      atrace_categories: "freq"
      atrace_categories: "idle"
      atrace_categories: "gfx"
      atrace_categories: "hal"
      atrace_categories: "input"
      atrace_categories: "pm"
      atrace_categories: "power"
      atrace_categories: "res"
      atrace_categories: "rro"
      atrace_categories: "sched"
      atrace_categories: "sm"
      atrace_categories: "ss"
      atrace_categories: "view"
      atrace_categories: "wm"
      atrace_apps: "lmkd"
      atrace_apps: "system_server"
      atrace_apps: "com.android.car"
      atrace_apps: "com.android.systemui"
      atrace_apps: "com.google.android.gms"
      atrace_apps: "com.google.android.gms.persistent"
      atrace_apps: "android:ui"
{COMMON_DEFAULT_CONFIG_MIDDLE_STRING}
duration_ms: {TEST_DUR_MS}
{COMMON_CONFIG_ENDING_STRING}
EOF'''

MEMORY_CONFIG_9000_DUR_MS = f'''\
{COMMON_DEFAULT_CONFIG_BEGINNING_STRING}
      min_prio: PRIO_ERROR
{COMMON_DEFAULT_CONFIG_SYS_STATS_BEGINNING}
      stat_period_ms: 500
      stat_counters: STAT_CPU_TIMES
      stat_counters: STAT_FORK_COUNT
      meminfo_period_ms: 1000
      meminfo_counters: MEMINFO_ACTIVE_ANON
      meminfo_counters: MEMINFO_ACTIVE_FILE
      meminfo_counters: MEMINFO_INACTIVE_ANON
      meminfo_counters: MEMINFO_INACTIVE_FILE
      meminfo_counters: MEMINFO_KERNEL_STACK
      meminfo_counters: MEMINFO_MLOCKED
      meminfo_counters: MEMINFO_SHMEM
      meminfo_counters: MEMINFO_SLAB
      meminfo_counters: MEMINFO_SLAB_UNRECLAIMABLE
      meminfo_counters: MEMINFO_VMALLOC_USED
      meminfo_counters: MEMINFO_MEM_FREE
      meminfo_counters: MEMINFO_SWAP_FREE
      meminfo_counters: MEMINFO_MEM_AVAILABLE
      meminfo_counters: MEMINFO_MEM_TOTAL
      vmstat_period_ms: 1000
      vmstat_counters: VMSTAT_NR_FREE_PAGES
      vmstat_counters: VMSTAT_NR_ALLOC_BATCH
      vmstat_counters: VMSTAT_NR_INACTIVE_ANON
      vmstat_counters: VMSTAT_NR_ACTIVE_ANON
      vmstat_counters: VMSTAT_PGFAULT
      vmstat_counters: VMSTAT_PGMAJFAULT
      vmstat_counters: VMSTAT_PGFREE
      vmstat_counters: VMSTAT_PGPGIN
      vmstat_counters: VMSTAT_PGPGOUT
      vmstat_counters: VMSTAT_PSWPIN
      vmstat_counters: VMSTAT_PSWPOUT
      vmstat_counters: VMSTAT_PGSCAN_DIRECT
      vmstat_counters: VMSTAT_PGSTEAL_DIRECT
      vmstat_counters: VMSTAT_PGSCAN_KSWAPD
      vmstat_counters: VMSTAT_PGSTEAL_KSWAPD
      vmstat_counters: VMSTAT_WORKINGSET_REFAULT
{CPUFREQ_STRING_NEW_ANDROID}
    }}
  }}
}}

data_sources: {{
  config {{
    name: "linux.ftrace"
    target_buffer: 2
    ftrace_config {{
      ftrace_events: "dmabuf_heap/dma_heap_stat"
      ftrace_events: "ftrace/print"
      ftrace_events: "gpu_mem/gpu_mem_total"
      ftrace_events: "ion/ion_stat"
      ftrace_events: "kmem/ion_heap_grow"
      ftrace_events: "kmem/ion_heap_shrink"
      ftrace_events: "kmem/rss_stat"
      ftrace_events: "lowmemorykiller/lowmemory_kill"
      ftrace_events: "mm_event/mm_event_record"
      ftrace_events: "oom/mark_victim"
      ftrace_events: "oom/oom_score_adj_update"
      ftrace_events: "sched/sched_blocked_reason"
      ftrace_events: "sched/sched_switch"
      ftrace_events: "sched/sched_wakeup"
      ftrace_events: "sched/sched_wakeup_new"
      ftrace_events: "sched/sched_waking"
      atrace_categories: "aidl"
      atrace_categories: "am"
      atrace_categories: "binder_lock"
      atrace_categories: "binder_driver"
      atrace_categories: "dalvik"
      atrace_categories: "disk"
      atrace_categories: "freq"
      atrace_categories: "idle"
      atrace_categories: "gfx"
      atrace_categories: "hal"
      atrace_categories: "input"
      atrace_categories: "pm"
      atrace_categories: "power"
      atrace_categories: "res"
      atrace_categories: "rro"
      atrace_categories: "sched"
      atrace_categories: "sm"
      atrace_categories: "ss"
      atrace_categories: "view"
      atrace_categories: "wm"
      atrace_apps: "*"
      buffer_size_kb: 16384
      drain_period_ms: 150
      symbolize_ksyms: true
    }}
  }}
}}
data_sources {{
  config {{
    name: "android.java_hprof"
    target_buffer: 2
    java_hprof_config {{
      process_cmdline: "system_server"
    }}
  }}
}}
data_sources {{
  config {{
    name: "perfetto.metatrace"
    target_buffer: 2
  }}
  producer_name_filter: "perfetto.traced_probes"
}}
duration_ms: {TEST_DUR_MS}
{COMMON_CONFIG_ENDING_STRING}
EOF'''

DEFAULT_CONFIG_EXCLUDED_FTRACE_EVENTS = f'''\
{COMMON_DEFAULT_CONFIG_BEGINNING_STRING}
      min_prio: PRIO_VERBOSE
{COMMON_DEFAULT_CONFIG_SYS_STATS_BEGINNING}
{COMMON_DEFAULT_SYS_EVENTS}
{CPUFREQ_STRING_NEW_ANDROID}
{COMMON_DEFAULT_CONFIG_FTRACE_BEGINNING}
      ftrace_events: "dmabuf_heap/dma_heap_stat"
      ftrace_events: "ftrace/print"
      ftrace_events: "gpu_mem/gpu_mem_total"
      ftrace_events: "ion/ion_stat"
      ftrace_events: "kmem/ion_heap_grow"
      ftrace_events: "kmem/ion_heap_shrink"
      ftrace_events: "kmem/rss_stat"
      ftrace_events: "lowmemorykiller/lowmemory_kill"
      ftrace_events: "oom/mark_victim"
      ftrace_events: "oom/oom_score_adj_update"
      ftrace_events: "power/cpu_frequency"
      ftrace_events: "power/cpu_idle"
      ftrace_events: "power/gpu_frequency"
      ftrace_events: "power/wakeup_source_activate"
      ftrace_events: "power/wakeup_source_deactivate"
      ftrace_events: "sched/sched_blocked_reason"
      ftrace_events: "sched/sched_process_exit"
      ftrace_events: "sched/sched_process_free"
      ftrace_events: "sched/sched_switch"
      ftrace_events: "sched/sched_wakeup"
      ftrace_events: "sched/sched_wakeup_new"
      ftrace_events: "sched/sched_waking"
      ftrace_events: "task/task_newtask"
      ftrace_events: "task/task_rename"
      ftrace_events: "vmscan/*"
      ftrace_events: "workqueue/*"
{COMMON_DEFAULT_ATRACE_EVENTS}
{COMMON_DEFAULT_CONFIG_MIDDLE_STRING}
duration_ms: {DEFAULT_DUR_MS}
{COMMON_CONFIG_ENDING_STRING}
EOF'''

DEFAULT_CONFIG_INCLUDED_FTRACE_EVENTS = f'''\
{COMMON_DEFAULT_CONFIG_BEGINNING_STRING}
      min_prio: PRIO_VERBOSE
{COMMON_DEFAULT_CONFIG_SYS_STATS_BEGINNING}
{COMMON_DEFAULT_SYS_EVENTS}
{CPUFREQ_STRING_NEW_ANDROID}
{COMMON_DEFAULT_CONFIG_FTRACE_BEGINNING}
      ftrace_events: "dmabuf_heap/dma_heap_stat"
      ftrace_events: "ftrace/print"
      ftrace_events: "gpu_mem/gpu_mem_total"
      ftrace_events: "ion/ion_stat"
      ftrace_events: "kmem/ion_heap_grow"
      ftrace_events: "kmem/ion_heap_shrink"
      ftrace_events: "kmem/rss_stat"
      ftrace_events: "lowmemorykiller/lowmemory_kill"
      ftrace_events: "mm_event/mm_event_record"
      ftrace_events: "oom/mark_victim"
      ftrace_events: "oom/oom_score_adj_update"
      ftrace_events: "power/cpu_frequency"
      ftrace_events: "power/cpu_idle"
      ftrace_events: "power/gpu_frequency"
      ftrace_events: "power/suspend_resume"
      ftrace_events: "power/wakeup_source_activate"
      ftrace_events: "power/wakeup_source_deactivate"
      ftrace_events: "sched/sched_blocked_reason"
      ftrace_events: "sched/sched_process_exit"
      ftrace_events: "sched/sched_process_free"
      ftrace_events: "sched/sched_switch"
      ftrace_events: "sched/sched_wakeup"
      ftrace_events: "sched/sched_wakeup_new"
      ftrace_events: "sched/sched_waking"
      ftrace_events: "task/task_newtask"
      ftrace_events: "task/task_rename"
      ftrace_events: "vmscan/*"
      ftrace_events: "workqueue/*"
      ftrace_events: "mock_ftrace_event1"
      ftrace_events: "mock_ftrace_event2"
{COMMON_DEFAULT_ATRACE_EVENTS}
{COMMON_DEFAULT_CONFIG_MIDDLE_STRING}
duration_ms: {DEFAULT_DUR_MS}
{COMMON_CONFIG_ENDING_STRING}
EOF'''

DEFAULT_CONFIG_OLD_ANDROID = f'''\
{COMMON_DEFAULT_CONFIG_BEGINNING_STRING}
      min_prio: PRIO_VERBOSE
{COMMON_DEFAULT_CONFIG_SYS_STATS_BEGINNING}
{COMMON_DEFAULT_SYS_EVENTS}

{COMMON_DEFAULT_CONFIG_FTRACE_BEGINNING}
{COMMON_DEFAULT_FTRACE_EVENTS}
{COMMON_DEFAULT_ATRACE_EVENTS}
{COMMON_DEFAULT_CONFIG_MIDDLE_STRING}
duration_ms: {DEFAULT_DUR_MS}
{COMMON_CONFIG_ENDING_STRING}
EOF'''

COMMON_CUSTOM_CONFIG_BEGINNING_STRING = f'''\

buffers: {{
  size_kb: 4096
  fill_policy: RING_BUFFER
}}

data_sources: {{
  config {{
    name: "linux.ftrace"
    target_buffer: 2
    ftrace_config {{
      ftrace_events: "dmabuf_heap/dma_heap_stat"
      atrace_categories: "aidl"
      atrace_apps: "lmkd"
      buffer_size_kb: 16384
      drain_period_ms: 150
      symbolize_ksyms: true
    }}
  }}
}}'''

CUSTOM_CONFIG_9000_DUR_MS = f'''\
{COMMON_CUSTOM_CONFIG_BEGINNING_STRING}
duration_ms: {TEST_DUR_MS}
{COMMON_CONFIG_ENDING_STRING}'''

CUSTOM_CONFIG_9000_DUR_MS_WITH_WHITE_SPACE = f'''\
{COMMON_CUSTOM_CONFIG_BEGINNING_STRING}
duration_ms:                                               {TEST_DUR_MS}
{COMMON_CONFIG_ENDING_STRING}'''

CUSTOM_CONFIG_INVALID_DUR_MS = f'''\
{COMMON_CUSTOM_CONFIG_BEGINNING_STRING}
duration_ms: {INVALID_DUR_MS}
{COMMON_CONFIG_ENDING_STRING}'''

CUSTOM_CONFIG_ZERO_DUR_MS = f'''\
{COMMON_CUSTOM_CONFIG_BEGINNING_STRING}
duration_ms: 0
{COMMON_CONFIG_ENDING_STRING}'''

CUSTOM_CONFIG_COMMENTED_DUR_MS = f'''\
{COMMON_CUSTOM_CONFIG_BEGINNING_STRING}
# duration_ms: 0
{COMMON_CONFIG_ENDING_STRING}'''

CUSTOM_CONFIG_NO_DUR_MS = f'''\
{COMMON_CUSTOM_CONFIG_BEGINNING_STRING}

{COMMON_CONFIG_ENDING_STRING}'''

DEFAULT_CONFIG_NO_DUR_MS = f'''\
{COMMON_DEFAULT_CONFIG_BEGINNING_STRING}
      min_prio: PRIO_VERBOSE
{COMMON_DEFAULT_CONFIG_SYS_STATS_BEGINNING}
{COMMON_DEFAULT_SYS_EVENTS}
{CPUFREQ_STRING_NEW_ANDROID}
{COMMON_DEFAULT_CONFIG_FTRACE_BEGINNING}
{COMMON_DEFAULT_FTRACE_EVENTS}
{COMMON_DEFAULT_ATRACE_EVENTS}
{COMMON_DEFAULT_CONFIG_MIDDLE_STRING}

{COMMON_CONFIG_ENDING_STRING}
EOF'''

DEFAULT_TRIGGER_CONFIG_TERMINAL_OUTPUT = f'''\
buffers: {{
  size_kb: 4096
  fill_policy: RING_BUFFER
}}
buffers {{
  size_kb: 4096
  fill_policy: RING_BUFFER
}}
buffers: {{
  size_kb: 260096
  fill_policy: RING_BUFFER
}}
data_sources: {{
  config {{
    name: "linux.process_stats"
    process_stats_config {{
      scan_all_processes_on_start: true
    }}
  }}
}}
data_sources: {{
  config {{
    name: "android.log"
    android_log_config {{
      min_prio: PRIO_VERBOSE
{COMMON_DEFAULT_CONFIG_SYS_STATS_BEGINNING}
{COMMON_DEFAULT_SYS_EVENTS}
{CPUFREQ_STRING_NEW_ANDROID}
{COMMON_DEFAULT_CONFIG_FTRACE_BEGINNING}
{COMMON_DEFAULT_FTRACE_EVENTS}
{COMMON_DEFAULT_ATRACE_EVENTS}
{COMMON_DEFAULT_CONFIG_MIDDLE_STRING}

write_into_file: false
file_write_period_ms: 5000
max_file_size_bytes: 100000000000
flush_period_ms: 5000
trace_all_machines: true
incremental_state_config {{
  clear_period_ms: 5000
}}
trigger_config: {{
  trigger_mode: STOP_TRACING

  trigger_timeout_ms: 604800000

  use_clone_snapshot_if_available: true
  triggers {{
      name: "trigger1"

      stop_delay_ms: 1000
  }}
  triggers {{
      name: "trigger2"

      stop_delay_ms: 2000
  }}
}}
'''

DEFAULT_TRIGGER_CONFIG = f'''<<EOF

{DEFAULT_TRIGGER_CONFIG_TERMINAL_OUTPUT}
EOF'''


class ConfigBuilderUnitTest(unittest.TestCase):

  def setUp(self):
    self.maxDiff = None
    self.command = ProfilerCommand(None, "custom", None, None, DEFAULT_DUR_MS,
                                   None, None, "test-path", None, None, None,
                                   None, None, None, None, None, None, None,
                                   None, None, None, "trace")

  def test_build_default_config_setting_valid_dur_ms(self):
    self.command.dur_ms = TEST_DUR_MS

    config, error = build_default_config(
        self.command, ANDROID_SDK_VERSION_T,
        PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)

    self.assertEqual(error, None)
    self.assertEqual(config, DEFAULT_CONFIG_9000_DUR_MS)

  def test_build_default_config_setting_valid_dur_ms_old_perfetto_version(self):
    self.command.dur_ms = TEST_DUR_MS

    config, error = build_default_config(self.command, ANDROID_SDK_VERSION_T,
                                         OLD_PERFETTO_VERSION)

    self.assertEqual(error, None)
    self.assertEqual(config, DEFAULT_CONFIG_9000_DUR_MS_OLD_PERFETTO_VERSION)

  def test_build_lightweight_config_setting_valid_dur_ms(self):
    self.command.dur_ms = TEST_DUR_MS

    config, error = build_lightweight_config(
        self.command, ANDROID_SDK_VERSION_T,
        PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)

    self.assertEqual(error, None)
    self.assertEqual(config, LIGHTWEIGHT_CONFIG_9000_DUR_MS)

  def test_build_memory_config_setting_valid_dur_ms(self):
    self.command.dur_ms = TEST_DUR_MS

    config, error = build_memory_config(self.command, ANDROID_SDK_VERSION_T,
                                        PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)

    self.assertEqual(error, None)
    self.assertEqual(config, MEMORY_CONFIG_9000_DUR_MS)

  def test_build_qnx_config_perfetto_version(self):
    config_new, error_new = build_qnx_config(
        self.command, ANDROID_SDK_VERSION_T,
        PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)
    config_old, error_old = build_qnx_config(self.command,
                                             ANDROID_SDK_VERSION_T,
                                             OLD_PERFETTO_VERSION)

    self.assertEqual(error_new, None)
    self.assertEqual(error_old, None)
    self.assertEqual(config_new.count("trace_all_machines: true"), 1)
    self.assertEqual(config_old.count("trace_all_machines: true"), 0)

  def test_build_android_qnx_config_perfetto_version(self):
    config_new, error_new = build_android_qnx_config(
        self.command, ANDROID_SDK_VERSION_T,
        PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)
    config_old, error_old = build_android_qnx_config(self.command,
                                                     ANDROID_SDK_VERSION_T,
                                                     OLD_PERFETTO_VERSION)

    self.assertEqual(error_new, None)
    self.assertEqual(error_old, None)
    self.assertEqual(config_new.count("trace_all_machines: true"), 1)
    self.assertEqual(config_old.count("trace_all_machines: true"), 0)

  def test_build_default_config_on_old_android_version(self):
    config, error = build_default_config(
        self.command, ANDROID_SDK_VERSION_S,
        PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)

    self.assertEqual(error, None)
    self.assertEqual(config, DEFAULT_CONFIG_OLD_ANDROID)

  def test_build_default_config_setting_no_dur_ms(self):
    self.command.dur_ms = None

    config, error = build_default_config(
        self.command, ANDROID_SDK_VERSION_T,
        PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)

    self.assertEqual(error, None)
    self.assertEqual(config, DEFAULT_CONFIG_NO_DUR_MS)

  def test_build_default_config_removing_valid_excluded_ftrace_events(self):
    self.command.excluded_ftrace_events = [
        "power/suspend_resume", "mm_event/mm_event_record"
    ]

    config, error = build_default_config(
        self.command, ANDROID_SDK_VERSION_T,
        PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)

    self.assertEqual(error, None)
    self.assertEqual(config, DEFAULT_CONFIG_EXCLUDED_FTRACE_EVENTS)

  def test_build_default_config_removing_invalid_excluded_ftrace_events(self):
    self.command.excluded_ftrace_events = ["invalid_ftrace_event"]

    config, error = build_default_config(
        self.command, ANDROID_SDK_VERSION_T,
        PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)

    self.assertEqual(config, None)
    self.assertNotEqual(error, None)
    self.assertEqual(
        error.message,
        ("Cannot remove ftrace event %s from config"
         " because it is not one of the config's"
         " ftrace events." % self.command.excluded_ftrace_events[0]))
    self.assertEqual(error.suggestion, ("Please specify one of the following"
                                        " possible ftrace events:\n\t"
                                        " dmabuf_heap/dma_heap_stat\n\t"
                                        " ftrace/print\n\t"
                                        " gpu_mem/gpu_mem_total\n\t"
                                        " ion/ion_stat\n\t"
                                        " kmem/ion_heap_grow\n\t"
                                        " kmem/ion_heap_shrink\n\t"
                                        " kmem/rss_stat\n\t"
                                        " lowmemorykiller/lowmemory_kill\n\t"
                                        " mm_event/mm_event_record\n\t"
                                        " oom/mark_victim\n\t"
                                        " oom/oom_score_adj_update\n\t"
                                        " power/cpu_frequency\n\t"
                                        " power/cpu_idle\n\t"
                                        " power/gpu_frequency\n\t"
                                        " power/suspend_resume\n\t"
                                        " power/wakeup_source_activate\n\t"
                                        " power/wakeup_source_deactivate\n\t"
                                        " sched/sched_blocked_reason\n\t"
                                        " sched/sched_process_exit\n\t"
                                        " sched/sched_process_free\n\t"
                                        " sched/sched_switch\n\t"
                                        " sched/sched_wakeup\n\t"
                                        " sched/sched_wakeup_new\n\t"
                                        " sched/sched_waking\n\t"
                                        " task/task_newtask\n\t"
                                        " task/task_rename\n\t"
                                        " vmscan/*\n\t"
                                        " workqueue/*"))

  def test_build_default_config_adding_valid_included_ftrace_events(self):
    self.command.included_ftrace_events = [
        "mock_ftrace_event1", "mock_ftrace_event2"
    ]

    config, error = build_default_config(
        self.command, ANDROID_SDK_VERSION_T,
        PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)

    self.assertEqual(error, None)
    self.assertEqual(config, DEFAULT_CONFIG_INCLUDED_FTRACE_EVENTS)

  def test_build_default_config_adding_invalid_included_ftrace_events(self):
    self.command.included_ftrace_events = ["power/suspend_resume"]

    config, error = build_default_config(
        self.command, ANDROID_SDK_VERSION_T,
        PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)

    self.assertEqual(config, None)
    self.assertNotEqual(error, None)
    self.assertEqual(
        error.message,
        ("Cannot add ftrace event %s to config"
         " because it is already one of the"
         " config's ftrace events." % self.command.included_ftrace_events[0]))
    self.assertEqual(error.suggestion, ("Please do not specify any of the"
                                        " following ftrace events that are"
                                        " already included:\n\t"
                                        " dmabuf_heap/dma_heap_stat\n\t"
                                        " ftrace/print\n\t"
                                        " gpu_mem/gpu_mem_total\n\t"
                                        " ion/ion_stat\n\t"
                                        " kmem/ion_heap_grow\n\t"
                                        " kmem/ion_heap_shrink\n\t"
                                        " kmem/rss_stat\n\t"
                                        " lowmemorykiller/lowmemory_kill\n\t"
                                        " mm_event/mm_event_record\n\t"
                                        " oom/mark_victim\n\t"
                                        " oom/oom_score_adj_update\n\t"
                                        " power/cpu_frequency\n\t"
                                        " power/cpu_idle\n\t"
                                        " power/gpu_frequency\n\t"
                                        " power/suspend_resume\n\t"
                                        " power/wakeup_source_activate\n\t"
                                        " power/wakeup_source_deactivate\n\t"
                                        " sched/sched_blocked_reason\n\t"
                                        " sched/sched_process_exit\n\t"
                                        " sched/sched_process_free\n\t"
                                        " sched/sched_switch\n\t"
                                        " sched/sched_wakeup\n\t"
                                        " sched/sched_wakeup_new\n\t"
                                        " sched/sched_waking\n\t"
                                        " task/task_newtask\n\t"
                                        " task/task_rename\n\t"
                                        " vmscan/*\n\t"
                                        " workqueue/*"))

  def test_build_default_trigger_config(self):
    self.command.dur_ms = None
    self.command.trigger_names = ["trigger1", "trigger2"]
    self.command.trigger_stop_delay_ms = [1000, 2000]
    self.command.trigger_mode = "CLONE_SNAPSHOT"
    self.command.trigger_timeout_ms = 604800000

    config, error = build_default_config(
        self.command, ANDROID_SDK_VERSION_T,
        PERFETTO_VERSION_WITH_MULTI_VM_SUPPORT)

    self.assertEqual(error, None)
    self.assertEqual(config, DEFAULT_TRIGGER_CONFIG)

  @mock.patch("secrets.token_hex", return_value="test")
  @mock.patch("builtins.open",
              mock.mock_open(read_data=CUSTOM_CONFIG_9000_DUR_MS))
  def test_build_custom_config_extracting_valid_dur_ms(self, mock_token_hex):
    self.command.dur_ms = None

    config, error = build_custom_config(self.command)

    self.assertEqual(error, None)
    self.assertEqual(
        config, f"<<'{TEST_DELIMITER}'\n\n{CUSTOM_CONFIG_9000_DUR_MS}\n\n\n"
        f"{TEST_DELIMITER}")
    self.assertEqual(self.command.dur_ms, TEST_DUR_MS)

  @mock.patch("secrets.token_hex", return_value="test")
  @mock.patch(
      "builtins.open",
      mock.mock_open(read_data=CUSTOM_CONFIG_9000_DUR_MS_WITH_WHITE_SPACE))
  def test_build_custom_config_extracting_valid_dur_ms_with_white_space(
      self, mock_token_hex):
    self.command.dur_ms = None

    config, error = build_custom_config(self.command)

    self.assertEqual(error, None)
    self.assertEqual(config,
                     (f"<<'{TEST_DELIMITER}'\n\n"
                      f"{CUSTOM_CONFIG_9000_DUR_MS_WITH_WHITE_SPACE}\n\n\n"
                      f"{TEST_DELIMITER}"))
    self.assertEqual(self.command.dur_ms, TEST_DUR_MS)

  @mock.patch("builtins.open",
              mock.mock_open(read_data=CUSTOM_CONFIG_INVALID_DUR_MS))
  def test_build_custom_config_extracting_invalid_dur_ms_error(self):
    self.command.dur_ms = None

    config, error = build_custom_config(self.command)

    self.assertNotEqual(error, None)
    self.assertEqual(config, None)
    self.assertEqual(error.message,
                     ("Failed to parse custom perfetto-config on local file"
                      " path: %s. Invalid duration_ms field in config." %
                      self.command.perfetto_config))
    self.assertEqual(error.suggestion,
                     ("Make sure the perfetto config passed via arguments has a"
                      " valid duration_ms value."))

  @parameterized([CUSTOM_CONFIG_9000_DUR_MS, CUSTOM_CONFIG_ZERO_DUR_MS])
  def test_build_custom_config_dur_ms_conflict_error(self, custom_config):
    with mock.patch("builtins.open", mock.mock_open(read_data=custom_config)):
      config, error = build_custom_config(self.command)

    self.assertEqual(config, None)
    self.assertNotEqual(error, None)
    self.assertEqual(
        error.message,
        ("Command is invalid because --dur-ms cannot be passed when custom"
         " perfetto-config %s already specifies a duration_ms field." %
         self.command.perfetto_config))
    self.assertEqual(
        error.suggestion,
        ("Remove --dur-ms from the command or remove the duration_ms field"
         " from %s." % self.command.perfetto_config))

  @mock.patch("secrets.token_hex", return_value="test")
  @mock.patch("builtins.open",
              mock.mock_open(read_data=CUSTOM_CONFIG_NO_DUR_MS))
  def test_build_custom_config_injecting_dur_ms(self, mock_token_hex):
    duration_string = "duration_ms: " + str(self.command.dur_ms)

    config, error = build_custom_config(self.command)

    self.assertEqual(error, None)
    self.assertEqual(config,
                     (f"<<'{TEST_DELIMITER}'\n\n{CUSTOM_CONFIG_NO_DUR_MS}"
                      f"\n{duration_string}\n\n{TEST_DELIMITER}"))

  @mock.patch("secrets.token_hex", return_value="test")
  @mock.patch("builtins.open",
              mock.mock_open(read_data=CUSTOM_CONFIG_COMMENTED_DUR_MS))
  def test_build_custom_config_commented_dur_ms_injecting_cli_dur_ms(
      self, mock_token_hex):
    duration_string = "duration_ms: " + str(self.command.dur_ms)

    config, error = build_custom_config(self.command)

    self.assertEqual(error, None)
    self.assertEqual(
        config, (f"<<'{TEST_DELIMITER}'\n\n{CUSTOM_CONFIG_COMMENTED_DUR_MS}"
                 f"\n{duration_string}\n\n{TEST_DELIMITER}"))

  @mock.patch("secrets.token_hex", return_value="test")
  @mock.patch("builtins.open",
              mock.mock_open(read_data=CUSTOM_CONFIG_NO_DUR_MS))
  def test_build_custom_config_no_dur_ms_indefinite(self, mock_token_hex):
    self.command.dur_ms = None

    config, error = build_custom_config(self.command)

    self.assertEqual(error, None)
    self.assertEqual(self.command.dur_ms, None)
    self.assertEqual(
        config, f"<<'{TEST_DELIMITER}'\n\n{CUSTOM_CONFIG_NO_DUR_MS}\n\n\n"
        f"{TEST_DELIMITER}")

  def test_build_custom_config_is_not_interpreted_by_the_shell(self):
    self.command.dur_ms = None
    with mock.patch("builtins.open",
                    mock.mock_open(read_data=CUSTOM_CONFIG_WITH_SHELL_SYNTAX)):
      config, error = build_custom_config(self.command)

    # Feed the config to a real shell the way torq does: the shell must not
    # run anything in it or end it early.
    output = subprocess.run(["sh", "-c", "cat " + config],
                            capture_output=True,
                            text=True,
                            check=True)
    self.assertEqual(error, None)
    self.assertIn(CUSTOM_CONFIG_WITH_SHELL_SYNTAX, output.stdout)
    self.assertEqual(output.stderr, "")

  @mock.patch.object(builtins, "open")
  def test_build_custom_config_parsing_error(self, mock_open_file):
    self.command.dur_ms = None
    mock_open_file.side_effect = Exception(TEST_FAILURE_MSG)

    config, error = build_custom_config(self.command)

    self.assertNotEqual(error, None)
    self.assertEqual(config, None)
    self.assertEqual(error.message,
                     ("Failed to parse custom perfetto-config on"
                      " local file path: %s. %s" %
                      (self.command.perfetto_config, TEST_FAILURE_MSG)))
    self.assertEqual(error.suggestion, None)

  @mock.patch.object(subprocess, "run", autospec=True)
  def test_config_show_trigger_config(self, mock_subprocess_run):
    mock_subprocess_run.return_value = generate_mock_completed_process()
    terminal_output = io.StringIO()
    sys.stdout = terminal_output

    run_cli("torq config show default --trigger-names trigger1 trigger2"
            " --trigger-stop-delay-ms 1000 2000 --trigger-mode clone")

    self.assertEqual(terminal_output.getvalue(),
                     DEFAULT_TRIGGER_CONFIG_TERMINAL_OUTPUT)


if __name__ == '__main__':
  unittest.main()
