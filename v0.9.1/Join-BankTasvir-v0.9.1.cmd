@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "FILE=BankTasvir-v0.9.1-Windows-x64.zip"
if exist "%FILE%" goto exists
if not exist "%FILE%.001" goto missing
if not exist "%FILE%.002" goto missing
copy /b /-y "%FILE%.001"+"%FILE%.002" "%FILE%" <nul || goto failed
for %%I in ("%FILE%") do if not "%%~zI"=="124166839" goto failed
echo ZIP assembled. Before extracting, compare the SHA256 with the release page:
echo 01ad8472396686692b11a402842c4d9229d5df149ddc7fbfcb1906cf51a0fb1c
if exist "%SystemRoot%\System32\certutil.exe" "%SystemRoot%\System32\certutil.exe" -hashfile "%FILE%" SHA256
goto end
:missing
echo Please put both .001 and .002 files next to this script.
goto end
:exists
echo A ZIP with that name already exists. No files changed.
goto end
:failed
echo Incomplete ZIP. Do not extract it. Check the downloaded parts.
:end
popd
pause
