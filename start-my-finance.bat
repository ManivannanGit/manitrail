@echo off
REM My real finances: double-click to start. Data is kept outside this folder.
REM Only for the owner. Development and tests use dev.bat and pytest, which use throwaway folders.
set "RUPEETRAIL_DATA_DIR=%USERPROFILE%\FinanceData\app-data"
call "%~dp0start.bat" %*
