@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "FILE=BankTasvir-v0.9.0-Windows-x64.zip"
set "BASE=https://github.com/davidkordmir-source/Bank_Tasvir/raw/refs/heads/downloads/v0.9.0"
set "EXPECTED=c51eb3b278964536991439bec6d41893581eea00608958173d89dfddf5783734"
if exist "%FILE%" goto exists
if exist "%FILE%.001" goto exists
if exist "%FILE%.002" goto exists
if exist "%FILE%.partial" goto exists
echo Download 118.41 MiB from GitHub into this folder and check the ZIP.
echo This download needs Internet access and 250 MiB free. No program will be installed or run.
"%SystemRoot%\System32\choice.exe" /c YN /m "Continue"
if not "%errorlevel%"=="1" goto end
for %%P in (001 002) do (
  "%SystemRoot%\System32\curl.exe" -fSL --retry 2 --proto "=https" "%BASE%/%FILE%.%%P" -o "%FILE%.%%P" || goto failed
)
copy /b /-y "%FILE%.001"+"%FILE%.002" "%FILE%.partial" <nul || goto failed
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "if ((Get-FileHash -LiteralPath ($env:FILE + '.partial') -Algorithm SHA256).Hash -ne $env:EXPECTED) { exit 1 }" || goto failed
ren "%FILE%.partial" "%FILE%" || goto failed
echo SHA256 verified. Extract the ZIP into a short path and open BankTasvir.exe.
goto end
:exists
echo A download with that name already exists. Use a fresh folder.
goto end
:failed
echo Download or checksum failed. Do not extract. Check the release page.
:end
popd
pause
