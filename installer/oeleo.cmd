@echo off
rem Command line oeleo from the installed bundle, e.g. "oeleo run" or "oeleo config show".
"%~dp0python\python.exe" -m oeleo.cli %*
