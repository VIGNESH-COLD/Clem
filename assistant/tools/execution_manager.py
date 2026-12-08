"""Bounded Windows process lifetime management using a Job Object.

Job Objects constrain process lifetime and memory, not filesystem permissions.
"""
import subprocess


def run_bounded(argv, *, cwd, env, timeout=30):
    import psutil
    import win32api
    import win32con
    import win32job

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
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            win32job.TerminateJobObject(job, 1)
            process.communicate()
            raise
        return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
        job.Close()
