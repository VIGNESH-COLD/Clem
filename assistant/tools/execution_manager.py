"""Bounded Windows process lifetime management using a Job Object.

Job Objects constrain process lifetime and memory, not filesystem permissions.
"""
import subprocess
from concurrent.futures import CancelledError
from time import monotonic


def run_bounded(argv, *, cwd, env, timeout=30, cancelled=None):
    import psutil
    import win32api
    import win32con
    import win32job

    if cancelled and cancelled():
        raise CancelledError()
    job = win32job.CreateJobObject(None, "")
    process = None
    try:
        limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        limits["BasicLimitInformation"]["LimitFlags"] = (
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | win32job.JOB_OBJECT_LIMIT_JOB_MEMORY)
        limits["JobMemoryLimit"] = 1024 * 1024 * 1024
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
        process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, errors="replace", creationflags=0x00000004)
        handle = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE,
                                      False, process.pid)
        try:
            win32job.AssignProcessToJobObject(job, handle)
        finally:
            handle.Close()
        psutil.Process(process.pid).resume()
        try:
            deadline = monotonic() + timeout
            while True:
                if cancelled and cancelled():
                    raise CancelledError()
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout)
                try:
                    stdout, stderr = process.communicate(timeout=min(remaining, 0.2) if cancelled else remaining)
                    break
                except subprocess.TimeoutExpired:
                    if monotonic() >= deadline:
                        raise
        except (subprocess.TimeoutExpired, CancelledError):
            win32job.TerminateJobObject(job, 1)
            process.communicate()
            raise
        return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
        job.Close()
