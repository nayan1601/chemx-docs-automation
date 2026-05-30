@echo off
REM ChemX - Run the unit test suite. Use after an upgrade or to confirm the
REM install is healthy. Does NOT touch the production DB (tests use temp dirs).
setlocal
cd /d "%~dp0..\..\..\"

echo.
echo ============================================================
echo  ChemX - UNIT TESTS
echo ============================================================
echo.
echo  Installing dev-only test dependencies (aiosmtpd, etc.)...
echo  (These are not needed to RUN the app, only to test it.)
call .venv\Scripts\python.exe -m pip install -q -r requirements-dev.txt
echo.

call .venv\Scripts\python.exe -m unittest discover tests -v

echo.
echo  If you see "OK", all tests passed.
echo  If aiosmtpd could not be installed (no internet), the 3 email
echo  tests will show as "skipped" -- that is expected and harmless.
echo.
pause
endlocal
