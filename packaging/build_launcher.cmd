@echo off
setlocal
for /f "usebackq delims=" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSROOT=%%i"
if not defined VSROOT exit /b 1
call "%VSROOT%\VC\Auxiliary\Build\vcvars32.bat" || exit /b 1
cd /d "%~dp0" || exit /b 1
rc /nologo /fo "%~1\launcher.res" launcher.rc || exit /b 1
cl /nologo /utf-8 /O1 /MT /W3 /Fo"%~1\launcher.obj" launcher.c "%~1\launcher.res" user32.lib /link /OUT:"%~1\MiniAgent.exe" /SUBSYSTEM:WINDOWS,6.01 /MACHINE:X86
exit /b %errorlevel%
