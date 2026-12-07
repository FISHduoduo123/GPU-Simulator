@echo off
rem Drag-and-drop assembler: drop one or more .asm files onto this script,
rem or run: compile.bat a.asm b.asm ...
rem Each input X.asm produces X.hex next to it.
setlocal
if "%~1"=="" (
  echo Usage: drag one or more .asm files onto compile.bat, or: compile.bat ^<a.asm^> [b.asm ...]
  pause
  exit /b 1
)
cd /d "%~dp0.."
set "BIN=target\release\assembler.exe"
set "RUSTUP_TOOLCHAIN=stable-x86_64-pc-windows-gnu"
set "CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER=gcc"
if not exist "%BIN%" (
  echo Building release binary with GNU toolchain, please wait ...
  cargo build --release
  if errorlevel 1 goto :buildfail
)
set "FAILED=0"
:loop
if "%~1"=="" goto :done
set "IN=%~f1"
set "OUT=%~dpn1.hex"
echo --- %IN%
"%BIN%" "%IN%" "%OUT%"
if errorlevel 1 (
  echo FAILED: %IN%
  set "FAILED=1"
) else (
  echo OK -^> %OUT%
)
shift
goto :loop
:done
echo.
if "%FAILED%"=="1" (
  echo Some files FAILED.
) else (
  echo All files compiled OK.
)
pause
exit /b %FAILED%
:buildfail
echo cargo build failed.
pause
exit /b 1
