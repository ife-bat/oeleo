"""Try the reporters by hand (the tray reporter needs pystray and a desktop)."""

import time

from oeleo.reporters import LogAndTrayReporter, Reporter


def check_reporter():
    reporter = Reporter()
    reporter.report("test")
    reporter.report("test2")
    reporter.report("-> test2", same_line=True)
    reporter.report("test3", same_line=False)
    reporter.status("run")
    reporter.notify("oeleo started")
    reporter.report("check")
    with reporter.progress() as progress:
        task = progress.add_task("task", total=None)
        for _ in range(20):
            time.sleep(0.1)
        progress.remove_task(task)


def check_log_and_tray_reporter():
    reporter = LogAndTrayReporter()
    reporter.report("test")
    reporter.report("test2", same_line=True)
    reporter.report("test3", same_line=True)
    time.sleep(1)
    reporter.status("run")
    reporter.notify("oeleo started")
    time.sleep(1)
    reporter.status("check")
    time.sleep(2)
    reporter.status("run")
    time.sleep(2)
    reporter.status("none")

    while reporter.kill_me is False:
        print(".", end="")
        time.sleep(0.5)

    reporter.close(silent=False)


def main():
    check_reporter()
    # check_log_and_tray_reporter()


if __name__ == "__main__":
    main()
